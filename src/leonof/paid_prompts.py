from datetime import UTC, datetime, time, timedelta
from hashlib import sha256
from random import randrange
from zoneinfo import ZoneInfo

import discord
from aiohttp import ClientError
from discord.ext import tasks
from psycopg import Error
from psycopg.rows import dict_row

from leonof.activity_log import log_activity
from leonof.cogs.currency import amount_label
from leonof.messages import LINK, media_urls, message_view
from leonof.scheduled_messages import delivery_channel
from leonof.util import logger


PROMPT_REQUIREMENTS = {
    "any": "Any reply",
    "text": "Text",
    "media": "Image or video",
    "text_and_media": "Text plus an image or video",
}
PROMPT_TITLE_LIMIT = 100
DEFAULT_PROMPT_SETTINGS = {
    "enabled": False, "channel_id": None, "cadence_weeks": 1, "posting_days": [1, 2, 3],
    "window_start": time(12), "window_end": time(20), "time_zone": "UTC", "reply_hours": 24, "next_at": None,
}
NO_MENTIONS = discord.AllowedMentions.none()
DISCORD_ERRORS = (ValueError, discord.HTTPException, discord.InvalidData, ClientError, TimeoutError)


def posting_slot(settings, now, *, previous=None):
    zone = ZoneInfo(settings["time_zone"])
    today = now.astimezone(zone).date()
    week = today - timedelta(days=today.weekday())
    cadence = timedelta(weeks=settings["cadence_weeks"])
    if previous is not None:
        posted = previous.astimezone(zone).date()
        week = posted - timedelta(days=posted.weekday()) + cadence
        if week < today - timedelta(days=today.weekday()):
            week += ((today - week) // cadence) * cadence
    minute = timedelta(minutes=1)
    earliest = now.replace(second=0, microsecond=0) + minute
    while True:
        slots = []
        for day in sorted(set(settings["posting_days"])):
            date = week + timedelta(days=day)
            local = datetime.combine(date, settings["window_start"], zone)
            end = datetime.combine(date, settings["window_end"], zone)
            while local < end:
                slot = local.astimezone(UTC)
                if slot >= earliest and slot.astimezone(zone) == local:
                    slots.append(slot)
                local += minute
        if slots:
            return slots[randrange(len(slots))]
        week += cadence


def prompt_channel(guild, channel_id):
    channel = delivery_channel(guild, channel_id, ())
    perms = channel.permissions_for(guild.me)
    if not (perms.create_public_threads and perms.send_messages_in_threads and perms.read_message_history):
        raise ValueError("Leonof needs to create public threads, send replies, and read history in the prompt channel.")
    return channel


def qualifies_for_prompt(message, requirement):
    if message.author.bot or message.webhook_id is not None or message.is_system():
        return False
    if requirement == "any":
        return bool(message.content.strip() or message.attachments or message.embeds or message.stickers)
    if requirement == "media":
        return bool(media_urls(message))
    written_text = LINK.sub("", message.content).strip(" <>\t\r\n")
    return bool(written_text and (requirement == "text" or media_urls(message)))


def prompt_details(prompt, settings):
    lines = [
        prompt["body"],
        f'**Reply requirement:** {PROMPT_REQUIREMENTS[prompt["requirement"]]}',
    ]
    if amount := prompt["participation_currency"]:
        lines.append(f"**Participation payout:** {amount_label(amount, settings)} per member")
    rewards = []
    if amount := prompt["winner_currency"]:
        rewards.append(amount_label(amount, settings))
    if prompt["collectible_draw"]:
        rewards.append("a random collectible you don’t own")
    if rewards:
        lines.append(f"**Winner prize:** {' and '.join(rewards)}")
    return f"{lines[0]}\n\n" + "\n".join(lines[1:])


def prompt_post(prompt, settings):
    title = discord.utils.escape_markdown(prompt["title"]) if prompt["title"] else "Paid prompt"
    details = prompt_details(prompt, settings)
    ends = prompt["ends_at"]
    if prompt["state"] != "closed":
        return f"## {title}\n{details}\n\nReply in the thread before {discord.utils.format_dt(ends, 'F')}."

    results = [f"**Qualifying participants:** {prompt['participants']:,}"]
    if prompt["participation_currency"]:
        results.append(f"**Participation payouts:** {prompt['paid_members']:,}")
    if prompt["winner_currency"] or prompt["collectible_draw"]:
        prizes = []
        if amount := prompt["winner_currency_paid"]:
            prizes.append(amount_label(amount, settings))
        if prize_title := prompt["prize_title"]:
            prizes.append(f"**{discord.utils.escape_markdown(prize_title)}**")
        if prizes:
            results.append(f"**Draw winner:** <@{prompt['winner_id']}> received {' and '.join(prizes)}.")
        else:
            results.append("**Draw:** No prize awarded.")
        if prompt["collectible_draw"] and not prompt["prize_title"] and prizes:
            results.append("No collectible could be awarded.")
    heading = f"{title} (closed)" if prompt["title"] else "Paid prompt closed"
    return f"## {heading}\n{details}\n\n" + "\n".join(results)


class PaidPrompts:
    def __init__(self, bot, guild_locks):
        self.bot = bot
        self.db = bot.db
        self.guild_locks = guild_locks

    async def settings(self, guild_id):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute("SELECT * FROM paid_prompts_settings WHERE guild_id = %s", (guild_id,))
            return await cur.fetchone() or DEFAULT_PROMPT_SETTINGS.copy()

    async def manageable(self, guild_id):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """SELECT * FROM paid_prompts WHERE guild_id = %s
                   AND (state = 'queued' OR (state = 'cancelled' AND message_id IS NOT NULL))
                   ORDER BY (state = 'queued') DESC, queue_priority DESC, prompt_id""", (guild_id,),
            )
            return await cur.fetchall()

    async def current(self, guild_id, *, member_view=False):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """SELECT * FROM paid_prompts WHERE guild_id = %s
                   AND (CASE WHEN %s THEN state = 'open' AND ends_at > now()
                             ELSE state IN ('posting', 'open') END)
                   LIMIT 1""", (guild_id, member_view),
            )
            return await cur.fetchone()

    async def pending_result(self, guild_id, *, failed=False):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """SELECT * FROM paid_prompts WHERE guild_id = %s AND state = 'closed' AND NOT result_published
                   AND (last_error IS NOT NULL) = %s ORDER BY ends_at LIMIT 1""", (guild_id, failed),
            )
            return await cur.fetchone()

    async def save_prompt(self, guild_id, prompt_id, body, requirement, participation, prize, collectible):
        if not body or requirement not in PROMPT_REQUIREMENTS or not (participation or prize or collectible):
            raise ValueError("Enter a prompt, choose a reply requirement, and select at least one reward.")
        values = (body, requirement, participation, prize, collectible, guild_id)
        if prompt_id is None:
            await self.db.execute(
                """INSERT INTO paid_prompts
                   (body, requirement, participation_currency, winner_currency, collectible_draw, guild_id)
                   VALUES (%s, %s, %s, %s, %s, %s)""", values,
            )
        else:
            cur = await self.db.execute(
                """UPDATE paid_prompts SET body = %s, requirement = %s, participation_currency = %s,
                   winner_currency = %s, collectible_draw = %s WHERE guild_id = %s AND prompt_id = %s
                   AND state = 'queued'""", (*values, prompt_id),
            )
            if not cur.rowcount:
                raise ValueError("That prompt is no longer queued.")

    async def move_to_front(self, guild_id, prompt_id):
        cur = await self.db.execute(
            """UPDATE paid_prompts SET queue_priority = 1 + (
                   SELECT max(queue_priority) FROM paid_prompts WHERE guild_id = %s AND state = 'queued'
               ) WHERE guild_id = %s AND prompt_id = %s AND state = 'queued'""",
            (guild_id, guild_id, prompt_id),
        )
        if not cur.rowcount:
            raise ValueError("That prompt is no longer queued.")

    async def set_title(self, guild_id, prompt_id, title):
        title = title.strip()
        if len(title.splitlines()) > 1 or len(title) > PROMPT_TITLE_LIMIT:
            raise ValueError(f"Use one line of up to {PROMPT_TITLE_LIMIT} characters.")
        cur = await self.db.execute(
            "UPDATE paid_prompts SET title = %s WHERE guild_id = %s AND prompt_id = %s AND state = 'queued'",
            (title or None, guild_id, prompt_id),
        )
        if not cur.rowcount:
            raise ValueError("That prompt is no longer queued.")

    async def delete_queued(self, guild_id, prompt_id):
        cur = await self.db.execute(
            "DELETE FROM paid_prompts WHERE guild_id = %s AND prompt_id = %s AND state = 'queued'",
            (guild_id, prompt_id),
        )
        if not cur.rowcount:
            raise ValueError("That prompt is no longer queued.")

    async def stop(self, guild_id, prompt_id, *, delete=False):
        # Claim the cancellation before touching Discord so settlement cannot pay out during the request.
        cur = await self.db.execute(
            """UPDATE paid_prompts SET state = 'cancelled', last_error = NULL
               WHERE (guild_id, prompt_id) = (%s, %s) AND message_id IS NOT NULL
                 AND (state = 'open' OR (%s AND state = 'cancelled'))
               RETURNING channel_id, message_id""",
            (guild_id, prompt_id, delete),
        )
        row = await cur.fetchone()
        if row is None:
            raise ValueError("This prompt no longer needs that action.")
        updated = await self.update_stopped_post(guild_id, prompt_id, *row, delete=delete)
        if not updated and delete:
            await self.update_stopped_post(guild_id, prompt_id, *row)
        return updated

    async def update_stopped_post(self, guild_id, prompt_id, channel_id, message_id, *, delete=False):
        # Modifying our existing post does not require permission to send a new one.
        post = self.bot.get_partial_messageable(channel_id, guild_id=guild_id).get_partial_message(message_id)
        try:
            if delete:
                await post.delete()
            else:
                await post.edit(view=message_view("## Paid prompt stopped\nNo rewards will be paid."),
                                allowed_mentions=NO_MENTIONS)
                return True
        except discord.NotFound:
            pass  # The post or its channel was already removed.
        except DISCORD_ERRORS as error:
            action = "delete" if delete else "update"
            logger.warning(f"Could not {action} prompt {prompt_id} in guild {guild_id}: {error}")
            return False
        # Keep the posting timestamp for scheduling while clearing the reference to the deleted post.
        await self.db.execute(
            """UPDATE paid_prompts SET message_id = NULL WHERE (guild_id, prompt_id) = (%s, %s)
               AND state = 'cancelled' AND message_id = %s""", (guild_id, prompt_id, message_id),
        )
        return True

    async def resolve_delivery(self, guild, prompt_id, *, cancel=False):
        cur = await self.db.execute(
            """UPDATE paid_prompts SET last_error = NULL, state = CASE WHEN %s THEN 'cancelled' ELSE state END
               WHERE guild_id = %s AND prompt_id = %s AND last_error IS NOT NULL
               AND (CASE WHEN %s THEN state = 'posting'
                         ELSE message_id IS NOT NULL AND state IN ('posting', 'open', 'closed') END)
               RETURNING channel_id, message_id""",
            (cancel, guild.id, prompt_id, cancel),
        )
        row = await cur.fetchone()
        if row is None:
            raise ValueError("This prompt no longer needs that action.")
        channel_id, message_id = row
        if cancel and message_id:
            await self.update_stopped_post(guild.id, prompt_id, channel_id, message_id)

    def currency(self, guild_id):
        cog = self.bot.get_cog("Currency")
        return cog.settings(guild_id) if cog is not None else {}

    @tasks.loop(seconds=15)
    async def dispatch(self):
        try:
            cur = await self.db.execute(
                """SELECT settings.guild_id FROM paid_prompts_settings AS settings
                   WHERE settings.enabled AND settings.channel_id IS NOT NULL
                     AND EXISTS (SELECT 1 FROM paid_prompts AS prompt
                                 WHERE prompt.guild_id = settings.guild_id AND prompt.state = 'queued')
                   UNION SELECT guild_id FROM paid_prompts
                   WHERE state IN ('posting', 'open')
                      OR (state = 'closed' AND NOT result_published AND last_error IS NULL)""",
            )
            for (guild_id,) in await cur.fetchall():
                guild = self.bot.get_guild(guild_id)
                if guild is not None and not guild.unavailable:
                    async with self.guild_locks[guild_id]:
                        try:
                            await self.process(guild)
                        except Error:
                            logger.exception(f"Could not process paid prompts in guild {guild_id}")
        except Error:
            logger.exception("Could not check paid prompts")

    @dispatch.before_loop
    async def wait_until_ready(self):
        await self.bot.wait_until_ready()

    async def process(self, guild):
        currency = self.currency(guild.id)
        if not currency:
            return
        if result := await self.pending_result(guild.id):
            await self.publish_result(guild, result, currency)
        current = await self.current(guild.id)
        if current is not None:
            state = current["state"]
            if current["last_error"]:
                return
            if state == "posting" and current["message_id"]:
                await self.open_thread(guild, current)
            elif state == "open" and currency.get("enabled") and current["ends_at"] <= discord.utils.utcnow():
                if await self.settle(guild, current):
                    if result := await self.pending_result(guild.id):
                        await self.publish_result(guild, result, currency)
            return

        settings = await self.settings(guild.id)
        if not (settings["enabled"] and settings["channel_id"] and currency.get("enabled")):
            return
        now = discord.utils.utcnow()
        scheduled = settings["next_at"]
        if scheduled is None:
            cur = await self.db.execute("SELECT max(starts_at) FROM paid_prompts WHERE guild_id = %s", (guild.id,))
            previous = (await cur.fetchone())[0]
            await self.reschedule(guild.id, scheduled, posting_slot(settings, now, previous=previous))
            return
        if scheduled > now:
            return

        zone = ZoneInfo(settings["time_zone"])
        local_now = now.astimezone(zone)
        scheduled_day = scheduled.astimezone(zone).date()
        next_at = posting_slot(settings, now, previous=scheduled)
        if (local_now.date() != scheduled_day
                or not settings["window_start"] <= local_now.time() < settings["window_end"]):
            await self.reschedule(guild.id, scheduled, next_at)
            return

        prompt = await self.claim(guild.id, scheduled, next_at)
        if prompt is not None:
            await self.publish(guild, prompt, currency)

    async def reschedule(self, guild_id, old, new):
        await self.db.execute(
            """UPDATE paid_prompts_settings SET next_at = %s WHERE guild_id = %s AND enabled
               AND next_at IS NOT DISTINCT FROM %s::timestamptz""", (new, guild_id, old),
        )

    async def claim(self, guild_id, scheduled, next_at):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """WITH due AS (
                       UPDATE paid_prompts_settings AS settings SET next_at = %s
                       WHERE settings.guild_id = %s AND settings.next_at = %s AND settings.enabled
                         AND settings.channel_id IS NOT NULL
                         AND NOT EXISTS (SELECT 1 FROM paid_prompts WHERE guild_id = settings.guild_id
                                         AND state IN ('posting', 'open'))
                       RETURNING guild_id, channel_id, reply_hours
                   )
                   UPDATE paid_prompts AS prompt SET state = 'posting', channel_id = due.channel_id,
                       starts_at = now(), ends_at = now() + make_interval(hours => due.reply_hours),
                       last_error = 'Posting could not be confirmed. Check the channel before clearing this prompt.'
                   FROM due WHERE (prompt.guild_id, prompt.prompt_id) = (due.guild_id, (
                       SELECT prompt_id FROM paid_prompts WHERE guild_id = due.guild_id AND state = 'queued'
                       ORDER BY queue_priority DESC, prompt_id LIMIT 1
                   )) AND prompt.state = 'queued' RETURNING prompt.*""",
                (next_at, guild_id, scheduled),
            )
            return await cur.fetchone()

    async def publish(self, guild, prompt, currency):
        try:
            channel = prompt_channel(guild, prompt["channel_id"])
            nonce = sha256(f"paid-prompt/{guild.id}/{prompt['prompt_id']}".encode()).hexdigest()[:25]
            post = await channel.send(view=message_view(prompt_post(prompt, currency)),
                                      allowed_mentions=NO_MENTIONS, nonce=nonce)
        except DISCORD_ERRORS as error:
            await self.fail(guild, prompt, "Could not post the prompt", error)
            return

        await self.db.execute(
            """UPDATE paid_prompts SET message_id = %s, last_error = NULL
               WHERE (guild_id, prompt_id) = (%s, %s) AND state = 'posting'""",
            (post.id, guild.id, prompt["prompt_id"]),
        )
        await self.open_thread(guild, prompt | {"message_id": post.id}, post=post)

    async def open_thread(self, guild, prompt, *, post=None):
        try:
            channel = prompt_channel(guild, prompt["channel_id"])
            if post is None:
                post = await channel.fetch_message(prompt["message_id"])
            if not post.flags.has_thread:
                name = prompt["title"] or prompt["body"].splitlines()[0][:PROMPT_TITLE_LIMIT]
                await post.create_thread(name=name, auto_archive_duration=10080)
        except DISCORD_ERRORS as error:
            await self.fail(guild, prompt, "Could not open the reply thread", error)
            return

        await self.db.execute(
            """UPDATE paid_prompts SET state = 'open', last_error = NULL
               WHERE (guild_id, prompt_id) = (%s, %s) AND state = 'posting'""", (guild.id, prompt["prompt_id"]),
        )
        await log_activity(self.bot, guild, "paid_prompts", f"Opened [a paid prompt]({post.jump_url}).")

    async def settle(self, guild, prompt):
        moderation = self.bot.get_cog("Moderation")
        entries = {}
        try:
            thread = guild.get_thread(prompt["message_id"]) or await guild.fetch_channel(prompt["message_id"])
            if not isinstance(thread, discord.Thread):
                raise ValueError("The prompt thread was not found.")
            async for message in thread.history(limit=None, oldest_first=False,
                                                after=prompt["starts_at"], before=prompt["ends_at"]):
                if message.author.id in entries or not qualifies_for_prompt(message, prompt["requirement"]):
                    continue
                if moderation is None or not await moderation.blocks_message(message, check_content=True):
                    entries[message.author.id] = message.created_at
        except discord.NotFound:
            entries.clear()  # A deleted thread has no surviving replies.
        except DISCORD_ERRORS as error:
            await self.fail(guild, prompt, "Could not read replies for settlement", error)
            return False

        members = sorted(entries)
        cur = await self.db.execute(
            "SELECT settle_paid_prompt(%s, %s, %s::bigint[], %s::timestamptz[])",
            (guild.id, prompt["prompt_id"], members, [entries[member] for member in members]),
        )
        return (await cur.fetchone())[0]

    async def publish_result(self, guild, prompt, currency):
        try:
            channel = delivery_channel(guild, prompt["channel_id"], ())
            post = channel.get_partial_message(prompt["message_id"])
            await post.edit(view=message_view(prompt_post(prompt, currency)), allowed_mentions=NO_MENTIONS)
        except discord.NotFound:
            logger.warning(f"Paid prompt {prompt['prompt_id']} was deleted in guild {guild.id} before its result edit")
        except DISCORD_ERRORS as error:
            await self.fail(guild, prompt, "Could not publish the settled result", error)
            return

        await self.db.execute(
            """UPDATE paid_prompts SET result_published = true, last_error = NULL
               WHERE (guild_id, prompt_id) = (%s, %s) AND state = 'closed'""", (guild.id, prompt["prompt_id"]),
        )
        await log_activity(
            self.bot, guild, "paid_prompts",
            f"Settled prompt {prompt['prompt_id']} with {prompt['participants']:,} qualifying participants.",
        )

    async def fail(self, guild, prompt, summary, error):
        if isinstance(error, ValueError):
            summary += f". {error}"
        await self.db.execute(
            "UPDATE paid_prompts SET last_error = %s WHERE (guild_id, prompt_id) = (%s, %s)",
            (summary, guild.id, prompt["prompt_id"]),
        )
        logger.warning(f"{summary} for prompt {prompt['prompt_id']} in guild {guild.id}. {error}")
        await log_activity(self.bot, guild, "paid_prompts", f"{summary} for prompt {prompt['prompt_id']}.")
