from calendar import day_name
from datetime import UTC, datetime, time, timedelta
from hashlib import sha256
from math import ceil
from zoneinfo import ZoneInfo

import discord
from discord.ext import tasks
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from leonof.activity_log import log_activity
from leonof.cogs.currency import amount_label
from leonof.db import DbParticipation
from leonof.emojis import unicode_reaction_key
from leonof.messages import embed_media_urls, media_urls, message_view
from leonof.scheduled_messages import delivery_channel
from leonof.util import logger


DEFAULT_SETTINGS = {
    "enabled": False, "source_channels": [], "destination_id": None, "emoji_id": None, "emoji_text": None,
    "minimum_votes": 3, "award": 0, "round_days": 7, "round_weekday": 0, "close_time": time(0), "time_zone": "UTC",
    "starts_at": None, "ends_at": None, "winner_per_channel": False, "announce_in_source": False,
    "currency_award": 0, "reminders": {},
}
MAX_REMINDER_HOURS = 3650 * 24


def reaction_key(emoji):
    return getattr(emoji, "id", None) or unicode_reaction_key(str(emoji))


def voting_emoji_key(settings):
    return settings["emoji_id"] or (reaction_key(settings["emoji_text"]) if settings["emoji_text"] else None)


def is_entry(message):
    return (message.webhook_id is None and not message.author.bot and not message.author.system
            and not message.is_system() and bool(media_urls(message)))


def eligible_author(message, restrictions):
    paused, resumed_at = restrictions.get(message.author.id, (False, None))
    return not paused and (resumed_at is None or message.created_at >= resumed_at)


def showcase_schedule_label(settings):
    days, weekday = settings["round_days"], settings["round_weekday"]
    schedule = "Daily" if days == 1 else "Weekly" if days == 7 else f"Every {days} days"
    if weekday is not None and days % 7 == 0:
        schedule += f" on {day_name[weekday]}"
    zone = discord.utils.escape_markdown(settings["time_zone"])
    return f"{schedule} at {settings['close_time']:%H:%M} {zone}"


def showcase_rewards(award, currency_bonus):
    bonuses = []
    if award:
        unit = "point" if award == 1 else "points"
        bonuses.append(f"{award:,} bonus reputation {unit}")
    if currency_bonus:
        bonuses.append(currency_bonus)
    return " and ".join(bonuses)


def showcase_rules_view(guild, settings, *, channel_id, currency_bonus=None):
    emoji = guild.get_emoji(settings["emoji_id"]) if settings["emoji_id"] else settings["emoji_text"]
    if not (settings["source_channels"] and emoji):
        raise ValueError("Choose source channels and a voting emoji before publishing the showcase rules.")

    def source_sort_key(source_id):
        channel = guild.get_channel(source_id)
        return (channel is None, channel.name.casefold() if channel is not None else "")

    source_ids = sorted(settings["source_channels"], key=source_sort_key)
    sources = ", ".join(f"<#{source_id}>" for source_id in source_ids)
    winners = "One per eligible channel" if settings["winner_per_channel"] else "One overall"
    text = (
        "## ⭐ Showcase rules\n"
        "Post an image or video in an eligible channel during the round. "
        "Attachments and links with Discord previews can qualify.\n\n"
        f"Vote on someone else’s post with the {emoji} reaction that Leonof adds. You get one vote per post. "
        "The post with the most votes wins, with ties going to the earlier post.\n\n"
        f"**Eligible channels:** {sources}\n"
        f"**Round closes:** {showcase_schedule_label(settings)}\n"
        f"**Minimum votes to win:** {settings['minimum_votes']:,}\n"
        f"**Winners per round:** {winners}"
    )
    closing = []
    if settings["announce_in_source"]:
        closing.append("Results will be posted in each winning post’s channel.")
    elif (destination := settings["destination_id"]) and destination != channel_id:
        closing.append(f"Results will be posted in <#{destination}>.")
    if rewards := showcase_rewards(settings["award"], currency_bonus):
        closing.append(f"Members receive {rewards} for each of their winning posts.")
    if closing:
        text += "\n\n" + " ".join(closing)
    return message_view(text)


def winner_heading(source_id, per_channel):
    return f"Showcase winner in <#{source_id}>" if per_channel else "Showcase winner"


def winner_message_line(link):
    return f"**Message**: <{link}>"


def winner_view(message, settings, urls, *, votes, award, per_channel, currency_bonus=None):
    emoji = message.guild.get_emoji(settings["emoji_id"]) if settings["emoji_id"] else settings["emoji_text"]
    prefix = f"{emoji} " if emoji else ""
    heading = winner_heading(message.channel.id, per_channel)
    text = (
        f"Congratulations, {message.author.mention}! You won the showcase in <#{message.channel.id}>.\n\n"
        f"**Votes:** {votes:,}"
    )
    if award:
        text += f"\n**Bonus reputation points:** {award:,}"
    if currency_bonus:
        text += f"\n**Bonus currency:** {currency_bonus}"
    view = message_view(f"## {prefix}{heading}!\n{text}\n{winner_message_line(message.jump_url)}")
    spoilers = {attachment.url for attachment in message.attachments if attachment.is_spoiler()}
    view.children[0].add_item(discord.ui.MediaGallery(*(
        discord.MediaGalleryItem(url, spoiler=url in spoilers) for url in urls[:10]
    )))
    return view


def round_bounds(settings, now, previous_end=None):
    zone = ZoneInfo(settings["time_zone"])
    boundary = previous_end or now
    local_date = boundary.astimezone(zone).date()
    days = timedelta(days=settings["round_days"])
    weekday = settings["round_weekday"]
    if weekday is not None and days.days % 7 == 0:
        date = local_date + timedelta(days=(weekday - local_date.weekday()) % 7)
        start = datetime.combine(date, settings["close_time"], tzinfo=zone)
        if start.astimezone(UTC) < boundary:
            start += timedelta(days=7)
        end = start + days
        while end.astimezone(UTC) <= now:
            start, end = end, end + days
        return start.astimezone(UTC), end.astimezone(UTC)

    close = datetime.combine(local_date, settings["close_time"], tzinfo=zone)
    start = boundary
    if previous_end is None:
        if close.astimezone(UTC) <= now:
            close += timedelta(days=1)
        close += days - timedelta(days=1)
    else:
        close += days
        while close.astimezone(UTC) <= now:
            start = close.astimezone(UTC)
            close += days
    return start, close.astimezone(UTC)


def showcase_channel(guild, channel_id, *, action=None):
    channel = guild.get_channel(channel_id)
    if not isinstance(channel, discord.TextChannel) or guild.me is None:
        raise ValueError("Choose a text or announcement channel in this server.")
    permissions = channel.permissions_for(guild.me)
    if not (permissions.view_channel and permissions.read_message_history):
        raise ValueError(f"Leonof needs to view <#{channel.id}> and read its history.")
    if action is not None and not getattr(permissions, action):
        raise ValueError(f"Leonof needs to {action.replace('_', ' ')} in <#{channel.id}>.")
    return channel


def showcase_reminder_channels(settings, scope, *, all_eligible=False):
    if scope == "overall":
        if all_eligible:
            if not settings["source_channels"]:
                raise ValueError("Choose eligible showcase channels first.")
            return list(dict.fromkeys(settings["source_channels"]))
        if settings["destination_id"] is None:
            raise ValueError("Choose a showcase results channel first.")
        return [settings["destination_id"]]
    channel_id = int(scope)
    if channel_id not in settings["source_channels"]:
        raise ValueError(f"Reminder channel {channel_id} must be an eligible showcase channel.")
    return [channel_id]


class Showcase:
    def __init__(self, bot, guild_locks):
        self.bot = bot
        self.db = bot.db
        self.guild_locks = guild_locks

    async def settings(self, guild_id):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute("SELECT * FROM showcase_settings WHERE guild_id = %s", (guild_id,))
            return await cur.fetchone() or DEFAULT_SETTINGS.copy()

    async def set_reminder(self, guild, scope, hours, role_id=None, *, all_eligible=False):
        settings = await self.settings(guild.id)
        if (scope == "overall") == settings["winner_per_channel"]:
            raise ValueError("The showcase winner mode changed. Reopen its reminder settings.")
        reminders = settings["reminders"].copy()
        if hours is None:
            reminders.pop(scope, None)
        else:
            channel_ids = showcase_reminder_channels(settings, scope, all_eligible=all_eligible)
            for channel_id in channel_ids:
                try:
                    delivery_channel(guild, channel_id, [role_id] if role_id is not None else [])
                except ValueError as error:
                    raise ValueError(f"<#{channel_id}>: {error}") from None
            reminders[scope] = {"hours": hours, "role_id": str(role_id) if role_id is not None else None}
            if scope == "overall" and all_eligible:
                reminders[scope]["all_eligible"] = True
        await self.db.execute("UPDATE showcase_settings SET reminders = %s WHERE guild_id = %s",
                              (Jsonb(reminders), guild.id))

    async def due_reminders(self):
        cur = await self.db.execute(
            "SELECT guild_id, scope FROM showcase_reminders_due ORDER BY ends_at, guild_id, scope",
        )
        return await cur.fetchall()

    async def claim_reminder(self, guild_id, scope):
        # Claim before delivery so restarting Leonof cannot repeat a ping for this round.
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """UPDATE showcase_settings AS showcase
                   SET reminder_rounds = jsonb_set(showcase.reminder_rounds, ARRAY[due.scope], to_jsonb(due.ends_at))
                   FROM showcase_reminders_due AS due
                   LEFT JOIN currency_settings AS currency USING (guild_id)
                   WHERE (showcase.guild_id, due.scope) = (%s, %s) AND due.guild_id = showcase.guild_id
                     AND showcase.ends_at = due.ends_at
                     AND (showcase.reminder_rounds ->> due.scope)::timestamptz IS DISTINCT FROM due.ends_at
                   RETURNING due.channel_id, due.role_id, due.ends_at,
                             due.emoji_id, due.emoji_text, due.source_channels,
                             (showcase.reminders -> due.scope ->> 'all_eligible')::boolean AS all_eligible,
                             showcase.award,
                             CASE WHEN currency.enabled THEN showcase.currency_award ELSE 0 END
                                 AS currency_award""",
                (guild_id, scope),
            )
            return await cur.fetchone()

    def reminder_text(self, guild, scope, reminder):
        hours = ceil((reminder["ends_at"] - discord.utils.utcnow()).total_seconds() / 3600)
        if hours <= 0:
            return None
        if scope == "overall":
            contest = "the server’s showcase winner"
            channels = ", ".join(f"<#{source}>" for source in dict.fromkeys(reminder["source_channels"]))
            location = f"in {channels}"
        else:
            contest = f"the showcase winner in <#{reminder['channel_id']}>"
            location = "here"
        time_left = f"{hours:,} {'hour' if hours == 1 else 'hours'}"
        text = (
            f"## ⭐ Showcase reminder\nVoting closes in **{time_left}** to pick {contest}! "
            f"Any image or video shared {location} since this round opened is eligible."
        )
        currency = reminder["currency_award"]
        currency_bonus = self.currency_label(guild.id, currency) if currency else None
        if rewards := showcase_rewards(reminder["award"], currency_bonus):
            text += f" The winner will receive {rewards}."
        emoji_id = reminder["emoji_id"]
        emoji = guild.get_emoji(emoji_id) if emoji_id else reminder["emoji_text"]
        reaction = f"by reacting with {emoji}" if emoji else "using the reaction that Leonof adds"
        return f"{text}\n\nVote for your favorites {reaction}."

    def currency_label(self, guild_id, amount):
        extension = self.bot.guild_settings.get(guild_id, {}).get("currency")
        settings = extension.settings if extension and extension.settings else {"symbol": "$$"}
        return amount_label(amount, settings)

    async def earliest_start(self, guild_id, settings, ends_at):
        local_end = ends_at.astimezone(ZoneInfo(settings["time_zone"]))
        scheduled_start = (local_end - timedelta(days=settings["round_days"])).astimezone(UTC)
        cur = await self.db.execute(
            "SELECT max(round_end) FROM showcase_winners WHERE guild_id = %s AND round_end < %s",
            (guild_id, ends_at),
        )
        (previous_end,) = await cur.fetchone()
        return max(scheduled_start, previous_end) if previous_end else scheduled_start

    async def save(self, guild, changes, *, start_now=False):
        old = await self.settings(guild.id)
        changes = await self.resolve_settings_changes(guild, old, changes, start_now=start_now)
        await self.db.execute(
            "INSERT INTO showcase_settings (guild_id) VALUES (%s) ON CONFLICT DO NOTHING", (guild.id,),
        )
        columns = sql.SQL(", ").join(sql.SQL("{} = %s").format(sql.Identifier(key)) for key in changes)
        await self.db.execute(
            sql.SQL("UPDATE showcase_settings SET {} WHERE guild_id = %s").format(columns),
            (*(Jsonb(value) if key == "reminders" else value for key, value in changes.items()), guild.id),
        )

    async def resolve_settings_changes(self, guild, old, changes, *, start_now=False):
        changes = changes.copy()
        if changes.get("winner_per_channel", old["winner_per_channel"]):
            if changes.get("announce_in_source"):
                # A settings import may upsert only the changed fields.
                changes["winner_per_channel"] = True
        elif changes.get("announce_in_source"):
            raise ValueError("Choose one winner per channel to announce in each winning channel.")
        elif old["announce_in_source"]:
            changes["announce_in_source"] = False
        if "source_channels" in changes and "reminders" not in changes:
            scopes = {"overall", *(str(channel_id) for channel_id in changes["source_channels"])}
            reminders = old["reminders"]
            if reminders.keys() - scopes:
                changes["reminders"] = {scope: reminder for scope, reminder in reminders.items() if scope in scopes}
        new = old | changes
        vote_key = voting_emoji_key(new)
        if new["enabled"]:
            if new["emoji_id"]:
                emoji = guild.get_emoji(new["emoji_id"])
                if emoji is None or not emoji.is_usable():
                    raise ValueError("Choose a custom emoji from this server that Leonof can use.")
            for channel_id in new["source_channels"]:
                showcase_channel(guild, channel_id, action="add_reactions")
                if new["announce_in_source"]:
                    showcase_channel(guild, channel_id, action="send_messages")
            if new["destination_id"] and not new["announce_in_source"]:
                showcase_channel(guild, new["destination_id"], action="send_messages")

        ready = (
            new["enabled"] and new["source_channels"] and vote_key
            and (new["announce_in_source"] or new["destination_id"])
        )
        now = discord.utils.utcnow()
        starts_at = old["starts_at"]
        if start_now:
            if not ready or starts_at is None or old["ends_at"] <= now:
                raise ValueError("There is no showcase round to update.")
            waiting = starts_at > now
            ends_at = starts_at if waiting else old["ends_at"]
            start = await self.earliest_start(guild.id, new, ends_at)
            if not waiting and start >= starts_at:
                raise ValueError("This round already includes posts as far back as the schedule allows.")
            changes |= {"starts_at": min(start, now), "ends_at": ends_at}
        elif ready:
            schedule_changed = any(new[key] != old[key] for key in ("round_days", "round_weekday", "close_time", "time_zone"))
            reset = vote_key != voting_emoji_key(old) and starts_at is not None and starts_at <= now
            open_now = starts_at is None or (reset and old["ends_at"] <= now)
            if open_now or (schedule_changed and starts_at > now):
                start, end = round_bounds(new, now)
                if open_now and start > now:
                    start, end = now, start
                changes |= {"starts_at": start, "ends_at": end}
            elif reset:
                changes |= {"starts_at": now}
        else:
            changes |= {"starts_at": None, "ends_at": None}

        return changes

    async def seed(self, message, *, delayed=False):
        if message.guild is None or not is_entry(message) or (delayed and not any(embed_media_urls(message))):
            return
        settings = await self.settings(message.guild.id)
        start, end = settings["starts_at"], settings["ends_at"]
        if not settings["enabled"] or start is None or message.channel.id not in settings["source_channels"]:
            return
        if message.created_at >= end:
            start, _ = round_bounds(settings, message.created_at, end)
        if message.created_at >= start:
            moderation = self.bot.get_cog("Moderation")
            if moderation is not None and await moderation.blocks_message(message, check_content=delayed):
                return
            preferences = await DbParticipation(self.db, message.guild.id).get(message.author.id)
            resumed_at = preferences["showcase_resumed_at"]
            if preferences["showcase_paused"] or (resumed_at is not None and message.created_at < resumed_at):
                return
            await self.add_voting_reaction(message, settings)

    async def add_voting_reaction(self, message, settings):
        emoji = message.guild.get_emoji(settings["emoji_id"]) if settings["emoji_id"] else settings["emoji_text"]
        vote_key = voting_emoji_key(settings)
        if emoji and not any(reaction.me and reaction_key(reaction.emoji) == vote_key for reaction in message.reactions):
            await message.add_reaction(emoji)
            await log_activity(self.bot, message.guild, "showcase",
                               f"Opened voting in {message.channel.mention}. [Message]({message.jump_url})")

    @tasks.loop(seconds=30)
    async def dispatch(self):
        try:
            await self.process_due()
        except Exception:
            logger.exception("Could not process showcase rounds")
        if self.dispatch.current_loop == 0:
            try:
                await self.backfill_current_rounds()
            except Exception:
                logger.exception("Could not add showcase reactions to earlier posts")

    @dispatch.before_loop
    async def wait_until_ready(self):
        await self.bot.wait_until_ready()

    async def backfill_current_rounds(self):
        cur = await self.db.execute(
            "SELECT guild_id FROM showcase_settings WHERE enabled AND starts_at <= now() AND ends_at > now()",
        )
        for (guild_id,) in await cur.fetchall():
            guild = self.bot.get_guild(guild_id)
            if guild is None or guild.unavailable:
                continue
            async with self.guild_locks[guild_id]:
                await self.backfill_round(guild, await self.settings(guild_id))

    async def backfill_round(self, guild, settings):
        start, end = settings["starts_at"], settings["ends_at"]
        now = discord.utils.utcnow()
        if not settings["enabled"] or start is None or not start <= now < end:
            return
        restrictions = await DbParticipation(self.db, guild.id).showcase_restrictions(start)
        moderation = self.bot.get_cog("Moderation")
        for channel_id in settings["source_channels"]:
            try:
                channel = showcase_channel(guild, channel_id, action="add_reactions")
                async for message in channel.history(limit=None, after=start, before=now, oldest_first=False):
                    if discord.utils.utcnow() >= end:
                        return
                    if not eligible_author(message, restrictions) or not is_entry(message):
                        continue
                    if moderation is not None and await moderation.blocks_message(message, check_content=True):
                        continue
                    try:
                        await self.add_voting_reaction(message, settings)
                    except discord.NotFound:
                        continue
            except (ValueError, discord.HTTPException) as error:
                logger.warning(f"Could not add showcase reactions in guild {guild.id}, channel {channel_id}: {error}")

    async def process_due(self):
        cur = await self.db.execute(
            """SELECT guild_id FROM showcase_settings WHERE enabled AND ends_at <= now()
               UNION SELECT guild_id FROM showcase_winners WHERE NOT finished""",
        )
        for (guild_id,) in await cur.fetchall():
            guild = self.bot.get_guild(guild_id)
            if guild is None or guild.unavailable:
                continue
            async with self.guild_locks[guild_id]:
                try:
                    settings = await self.settings(guild_id)
                    if settings["enabled"] and settings["ends_at"] is not None and settings["ends_at"] <= discord.utils.utcnow():
                        await self.close_round(guild, settings)
                except Exception:
                    logger.exception(f"Could not close the showcase round in guild {guild_id}")
                await self.publish_pending(guild)

    async def channel_winner(self, channel, settings, vote_key, moderation, restrictions):
        minimum = settings["minimum_votes"]
        winner, votes = None, 0
        async for message in channel.history(limit=None, after=settings["starts_at"], before=settings["ends_at"]):
            reactions = [reaction for reaction in message.reactions if reaction_key(reaction.emoji) == vote_key]
            if (sum(reaction.count for reaction in reactions) < minimum
                    or not eligible_author(message, restrictions) or not is_entry(message)):
                continue
            if moderation is not None and await moderation.blocks_message(message):
                continue
            voters = set()
            try:
                for reaction in reactions:
                    for kind, count in ((discord.ReactionType.normal, reaction.normal_count),
                                        (discord.ReactionType.burst, reaction.burst_count)):
                        if count:
                            voters.update({user.id async for user in reaction.users(limit=None, type=kind)
                                           if not user.bot and not user.system and user.id != message.author.id
                                           and (moderation is None or not moderation.reaction_rejected(
                                               message.guild.id, message.id, user.id, reaction.emoji, kind))})
            except discord.NotFound as error:
                if error.code == 10008:  # The message was deleted while counting its votes.
                    continue
                raise
            tally = len(voters)
            if tally >= minimum and (winner is None or (tally, -message.id) > (votes, -winner.id)):
                if moderation is not None and await moderation.blocks_message(message, check_content=True):
                    continue
                winner, votes = message, tally
        return winner, votes

    async def close_round(self, guild, settings):
        per_channel = settings["winner_per_channel"]
        vote_key = voting_emoji_key(settings)
        moderation = self.bot.get_cog("Moderation")
        restrictions = await DbParticipation(self.db, guild.id).showcase_restrictions(settings["starts_at"])
        winners = []
        for channel_id in settings["source_channels"]:
            try:
                channel = showcase_channel(guild, channel_id)
                winner, votes = await self.channel_winner(channel, settings, vote_key, moderation, restrictions)
            except (ValueError, discord.Forbidden, discord.NotFound) as error:
                logger.warning(f"Skipping showcase source {channel_id} in guild {guild.id}: {error}")
                continue
            if winner is not None:
                winners.append((winner, votes))
        if winners and not per_channel:
            winners = [max(winners, key=lambda entry: (entry[1], -entry[0].id))]

        start, end = round_bounds(settings, discord.utils.utcnow(), settings["ends_at"])
        selected = [
            {"source_id": message.channel.id, "message_id": message.id, "author_id": message.author.id, "votes": votes}
            for message, votes in winners
        ]
        await self.db.execute(
            """WITH closed AS (
                   UPDATE showcase_settings SET starts_at = %s, ends_at = %s
                   WHERE guild_id = %s AND enabled AND starts_at = %s AND ends_at = %s AND winner_per_channel = %s
                     AND (announce_in_source OR destination_id IS NOT NULL)
                   RETURNING guild_id, destination_id, announce_in_source, currency_award
               )
               INSERT INTO showcase_winners (guild_id, round_end, destination_id, source_id, message_id, author_id,
                                             votes, award, winner_per_channel, announce_in_source, currency_award)
               SELECT closed.guild_id, %s,
                      CASE WHEN closed.announce_in_source THEN source_id ELSE closed.destination_id END,
                      source_id, message_id, author_id, votes, %s, %s, closed.announce_in_source,
                      CASE WHEN currency.enabled THEN closed.currency_award ELSE 0 END
               FROM closed LEFT JOIN currency_settings AS currency USING (guild_id)
               CROSS JOIN jsonb_to_recordset(%s)
                   AS winner(source_id bigint, message_id bigint, author_id bigint, votes int)""",
            (start, end, guild.id, settings["starts_at"], settings["ends_at"], per_channel,
             settings["ends_at"], settings["award"], per_channel, Jsonb(selected)),
        )

    async def publish_pending(self, guild):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute("SELECT * FROM showcase_winners WHERE guild_id = %s AND NOT finished ORDER BY round_end, source_id",
                              (guild.id,))
            winners = await cur.fetchall()
        for winner in winners:
            try:
                await self.publish(guild, winner)
            except Exception:
                logger.exception(f"Could not publish showcase winner {winner['message_id']} in guild {guild.id}")

    async def publish(self, guild, winner):
        settings = await self.settings(guild.id)
        link = f"https://discord.com/channels/{guild.id}/{winner['source_id']}/{winner['message_id']}"
        author = f"<@{winner['author_id']}>"
        source_mention = f"<#{winner['source_id']}>"
        award, currency_award = winner["award"], winner["currency_award"]
        if winner["attempted_at"] and await self.announcement_exists(guild, winner, link):
            await self.finish(guild, winner, award=award, currency_award=currency_award)
            return

        preferences = await DbParticipation(self.db, guild.id).get(winner["author_id"])
        if preferences["showcase_paused"]:
            await self.finish(guild, winner, award=0, currency_award=0)
            return
        resumed_at = preferences["showcase_resumed_at"]
        source = guild.get_channel(winner["source_id"])
        try:
            message = await source.fetch_message(winner["message_id"]) if source else None
        except discord.NotFound:
            message = None
        moderation = self.bot.get_cog("Moderation")
        if (
            message is None
            or (resumed_at is not None and message.created_at < resumed_at) or not (urls := media_urls(message))
            or (moderation is not None and await moderation.blocks_message(message, check_content=True))
        ):
            await self.finish(guild, winner, award=0, currency_award=0)
            return

        destination_id = (winner["source_id"] if winner["announce_in_source"]
                          else settings["destination_id"] or winner["destination_id"])
        destination = showcase_channel(guild, destination_id, action="send_messages")
        resumed_at = preferences["currency_resumed_at"]
        if preferences["currency_paused"] or (resumed_at is not None and resumed_at > winner["round_end"]):
            currency_award = 0
        currency_bonus = self.currency_label(guild.id, currency_award) if currency_award else None
        view = winner_view(message, settings, urls, votes=winner["votes"], award=award,
                           per_channel=winner["winner_per_channel"], currency_bonus=currency_bonus)
        await self.db.execute(
            """UPDATE showcase_winners
               SET destination_id = %s,
                   attempted_at = CASE WHEN destination_id <> %s THEN now() ELSE COALESCE(attempted_at, now()) END
               WHERE guild_id = %s AND round_end = %s AND source_id = %s""",
            (destination.id, destination.id, guild.id, winner["round_end"], winner["source_id"]),
        )
        nonce = sha256(f"showcase/{guild.id}/{winner['message_id']}".encode()).hexdigest()[:25]
        post = await destination.send(view=view, allowed_mentions=discord.AllowedMentions.none(), nonce=nonce)
        await log_activity(self.bot, guild, "showcase",
                           f"Published {author}’s win from {source_mention} in {destination.mention} "
                           f"({winner['votes']:,} votes). [Announcement]({post.jump_url})")
        await self.finish(guild, winner, award=award, currency_award=currency_award)

    async def announcement_exists(self, guild, winner, link):
        heading = winner_heading(winner["source_id"], winner["winner_per_channel"])
        after = winner["attempted_at"] - timedelta(minutes=1)
        try:
            destination = showcase_channel(guild, winner["destination_id"])
            async for post in destination.history(limit=None, after=after):
                if post.author.id == self.bot.user.id and any(
                    isinstance(child, discord.TextDisplay)
                    and child.content.startswith("## ")
                    and child.content.partition("\n")[0].endswith((heading, f"{heading}!"))
                    and child.content.rsplit("\n", 1)[-1] in (link, winner_message_line(link))
                    for component in post.components if isinstance(component, discord.Container)
                    for child in component.children
                ):
                    return True
        except (ValueError, discord.Forbidden, discord.NotFound):
            # The old channel may have been deleted. A configured replacement can receive the announcement.
            pass
        return False

    async def finish(self, guild, winner, *, award, currency_award):
        key = (guild.id, winner["round_end"], winner["source_id"])
        if currency_award:
            # Ensure a row exists to serialize the payout with preference changes.
            await self.db.execute(
                "INSERT INTO guild_members (guild_id, member_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                (guild.id, winner["author_id"]),
            )
        reputation = self.bot.get_cog("Reputation")
        settings = reputation.settings_for(guild.id) if reputation else {}
        member = guild.get_member(winner["author_id"])
        if award and member and settings.get("enabled"):
            user = reputation.points_user(settings, member)
            async with user.lock:
                await user.async_init()
                currency_paid = await self.finish_once(*key, award, currency_award)
                if currency_paid is not None:
                    await log_activity(self.bot, guild, "showcase",
                                       f"Awarded {award:,} reputation points to {member.mention} for winning the showcase.")
                    await user.refresh_progress()
        else:
            currency_paid = await self.finish_once(*key, award, currency_award)

        if currency_paid:
            amount = self.currency_label(guild.id, currency_award)
            await log_activity(self.bot, guild, "showcase",
                               f"Awarded {amount} to <@{winner['author_id']}> for winning the showcase.")

    async def finish_once(self, guild_id, round_end, source_id, award, currency_award):
        cur = await self.db.execute(
            """WITH finished AS (
                   UPDATE showcase_winners SET finished = true
                   WHERE guild_id = %(guild_id)s AND round_end = %(round_end)s
                     AND source_id = %(source_id)s AND NOT finished
                   RETURNING guild_id, author_id
               ), member AS (
                   INSERT INTO guild_members (guild_id, member_id)
                   SELECT guild_id, author_id FROM finished WHERE %(award)s > 0 OR %(currency_award)s > 0
                   ON CONFLICT DO NOTHING
               ), credited AS (
                   INSERT INTO reputation_points (guild_id, member_id, points_received)
                   SELECT guild_id, author_id, %(award)s FROM finished WHERE %(award)s > 0
                   ON CONFLICT (member_id, guild_id) DO UPDATE
                   SET points_received = COALESCE(reputation_points.points_received, 0) + excluded.points_received
               ), currency AS (
                   INSERT INTO currency_balances AS wallet (guild_id, member_id, balance)
                   SELECT guild_id, author_id, %(currency_award)s FROM finished WHERE %(currency_award)s > 0
                     AND member_accepts_currency(guild_id, author_id, %(round_end)s)
                   ON CONFLICT (guild_id, member_id) DO UPDATE SET balance = wallet.balance + excluded.balance
                   RETURNING guild_id, member_id
               ), logged AS (
                   INSERT INTO currency_transactions (guild_id, member_id, amount, kind)
                   SELECT guild_id, member_id, %(currency_award)s, 'showcase' FROM currency
               )
               SELECT EXISTS (SELECT 1 FROM currency) FROM finished""",
            {"guild_id": guild_id, "round_end": round_end, "source_id": source_id,
             "award": award, "currency_award": currency_award},
        )
        row = await cur.fetchone()
        return row[0] if row is not None else None
