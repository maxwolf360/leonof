import random

from collections import Counter, defaultdict
from datetime import UTC, datetime, time, timedelta
from hashlib import sha256
from itertools import combinations, product

import discord
from discord import ui
from discord.ext import tasks
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from leonof.activity_log import log_activity
from leonof.cogs.currency import amount_label
from leonof.collectible_media import (
    COLLECTIBLE_UPLOAD_BUDGET, collectible_owner, load_battle_collectible, load_battle_preview,
)
from leonof.collectible_views import collectible_post_view, collectible_text
from leonof.collectibles import DEFAULT_UNIQUE_BADGE_EMOJI, collectible_id
from leonof.currency_db import DbCurrency
from leonof.db import DbParticipation
from leonof.messages import ROLE_MENTION, message_view, role_ping_mentions, role_ping_text
from leonof.scheduled_messages import delivery_channel
from leonof.util import logger


DEFAULT_SETTINGS = {
    "enabled": False, "channel_id": None, "minimum_votes": 1, "reveal_voters": False,
    "ping_role_id": None,
    "scheduled": False, "round_days": 1, "start_time": time(0), "start_days": list(range(1, 8)),
    "collection_keys": [],
    "next_battle_at": None, "scheduled_at": None,
    "winner_prize": 0, "member_prize_limit": 0, "member_prize_days": 7,
}
MAX_BATTLE_DAYS = 3650
BATTLE_COLLECTIONS_LIMIT = 3500
SKIP_NOTICE = "⏭️ Couldn't find a valid match-up. Battle skipped."
NO_MENTIONS = discord.AllowedMentions.none()
PRIZE_DENIALS = {
    "daily_limit": "The server has already paid a battle prize today (UTC).",
    "member_limit": "The winner reached their battle prize limit.",
    "currency_disabled": "Currency is disabled in this server.",
    "balance_limit": "The prize would exceed the winner’s wallet limit.",
    "member_paused": "No currency was awarded for this battle.",
}
ITEM_FIELDS = (
    "item_id", "title", "description", "image", "collection_name", "collection_key", "series_number",
    "collectible_number",
    "crop_artwork", "horizontal_alignment", "vertical_alignment", "unique_series",
    "gloss", "tilt_x", "tilt_y", "drop_shadow", "rotation",
)


def battle_schedule_changes(settings, changes, now):
    updated = settings | changes
    if updated["enabled"] and updated["scheduled"] and (
        not (settings["enabled"] and settings["scheduled"])
        or settings["next_battle_at"] is None
        or any(updated[field] != settings[field] for field in ("start_time", "start_days"))
    ):
        return changes | {"next_battle_at": max(settings["next_battle_at"] or now, now)}
    return changes


def next_battle_start(now, scheduled_at, round_days, start_time):
    if scheduled_at > now:
        return scheduled_at
    interval = timedelta(days=round_days)
    date = scheduled_at.astimezone(UTC).date()
    next_start = datetime.combine(date + interval, start_time, UTC)
    if next_start <= now:
        # After downtime, advance to the next slot on the same schedule.
        next_start += interval * ((now - next_start) // interval + 1)
    return next_start


def battle_channel(guild, channel_id):
    channel = guild.get_channel(channel_id)
    if not isinstance(channel, discord.TextChannel) or channel.type != discord.ChannelType.text or guild.me is None:
        raise ValueError("Choose a text channel in this server for collectible battles.")
    permissions = channel.permissions_for(guild.me)
    if not (permissions.view_channel and permissions.send_messages and permissions.read_message_history
            and permissions.create_public_threads and permissions.send_messages_in_threads
            and permissions.attach_files):
        raise ValueError("Leonof needs to read and send messages, attach files, "
                         "and create and post in public threads.")
    return channel


def battle_item(items, query):
    query = query.strip().casefold()
    for item in items:
        if query in (str(item["item_id"]), (collectible_id(item) or "").casefold()) and query:
            return item
    matches = [item for item in items if query == item["title"].strip().casefold()]
    if len(matches) == 1:
        return matches[0]
    if matches:
        ids = ", ".join(collectible_id(item) or str(item["item_id"]) for item in matches[:5])
        raise ValueError(f"More than one collectible has that title. Try one of these IDs: {ids}.")
    raise ValueError("Enter the ID or exact title of a collectible in this server.")


def member_matchups(eligible, recent, last_battle):
    appearances = Counter(member for pair in recent for member in pair)
    priority = {member: (appearances[member], last_battle.get(member) or 0) for member in eligible}
    best, matchups = None, []
    for first, second in combinations(eligible, 2):
        if len(eligible[first]) == 1 and eligible[first] == eligible[second]:
            continue
        score = sorted((priority[first], priority[second]))
        if best is None or score < best:
            best, matchups = score, [(first, second)]
        elif score == best:
            matchups.append((first, second))
    return matchups


async def battle_collections(db, guild_id):
    cur = await db.execute(
        """SELECT lower(replace(collection_name, ' ', '')) AS key, min(collection_name)
           FROM shop_items WHERE guild_id = %s AND collection_name IS NOT NULL GROUP BY key ORDER BY key""",
        (guild_id,),
    )
    return dict(await cur.fetchall())


def battle_collection_keys(names, collections):
    by_name = {name.casefold().replace(" ", ""): key for key, name in collections.items()}
    keys = set()
    for name in names:
        name = name.strip()
        if not name:
            continue
        key = name if name in collections else by_name.get(name.casefold().replace(" ", ""))
        if key is None:
            raise ValueError(f"Collection {name!r} does not exist in this server.")
        keys.add(key)
    selection = "\n".join(collections[key] for key in keys)
    if len(selection.encode("utf-16-le")) > 2 * BATTLE_COLLECTIONS_LIMIT:
        raise ValueError("The collection names are too long for the battle settings form.")
    return sorted(keys)


def battle_entries(battle):
    return (
        (battle["first_member_id"], battle["first_item"]),
        (battle["second_member_id"], battle["second_item"]),
    )


def battle_collectible_label(member_id, item, *, is_test):
    title = discord.utils.escape_markdown(item["title"])
    if is_test and not item.get("owner"):
        return f"**{title}** representing <@{member_id}>"
    return f"**{title}** from <@{member_id}>'s collection"


def battle_nonce(battle, purpose):
    return sha256(f"battle/{battle['guild_id']}/{battle['battle_id']}/{purpose}".encode()).hexdigest()[:25]


class BattleVoteButton(
    ui.DynamicItem[ui.Button], template=r"leonof:battle:(?P<battle>[0-9]{1,20}):(?P<choice>[012])",
):
    def __init__(self, battle_id, choice, *, label, disabled=False):
        self.battle_id = battle_id
        self.choice = choice
        super().__init__(ui.Button(label=label, disabled=disabled, custom_id=f"leonof:battle:{battle_id}:{choice}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match, /):
        return cls(int(match["battle"]), int(match["choice"]), label=item.label)

    async def callback(self, interaction):
        panel = interaction.client.get_cog("Panel")
        status = "This battle is unavailable."
        if (panel and interaction.guild_id and interaction.message
                and not interaction.user.bot and not interaction.user.system):
            status = await panel.battles.vote(interaction.guild_id, self.battle_id, interaction.message.id,
                                             interaction.user.id, self.choice)
        await interaction.response.send_message(view=message_view(status), ephemeral=True, allowed_mentions=NO_MENTIONS)


def battle_view(battle, artwork=None, *, currency_symbol="$$", vote_count=0, role_ids=()):
    entries = battle_entries(battle)
    closed = battle["closed_at"] is not None
    is_test = battle.get("is_test", True)
    prize = battle.get("winner_prize", 0)
    titles = [discord.utils.escape_markdown(item["title"]) for _, item in entries]
    heading = f"🥊 {titles[0]} vs. {titles[1]}"
    text = "\n".join(battle_collectible_label(member, item, is_test=is_test) for member, item in entries)
    if closed:
        first, second = battle["first_votes"], battle["second_votes"]
        text += f"\n\n**Final score:** {first:,}–{second:,}"
        if first + second < battle["minimum_votes"]:
            heading = "🥊 Battle Ended"
            text += f"\nFewer than {battle['minimum_votes']:,} members voted."
        elif first == second:
            heading = "🥊 Battle Tied"
        else:
            winner = 0 if first > second else 1
            heading = f"🥊 {titles[winner]} from <@{entries[winner][0]}> wins!"
        if not is_test and first != second and first + second >= battle["minimum_votes"]:
            status = battle.get("prize_status")
            if status == "paid":
                text += f"\n**Prize awarded:** {amount_label(prize, {'symbol': currency_symbol})}"
            elif status in PRIZE_DENIALS:
                text += f"\n**Prize:** {PRIZE_DENIALS[status]}"
            elif not prize:
                text += "\n**Prize:** None configured for this battle."
        if is_test:
            text += "\nTest battles award no currency."
    else:
        if is_test:
            text += "\nParticipants can vote in test battles."
        prize_label = "None"
        if prize and not is_test:
            prize_label = amount_label(prize, {"symbol": currency_symbol})
            if limit := battle["member_prize_limit"]:
                days = battle["member_prize_days"]
                payouts = "payout" if limit == 1 else "payouts"
                period = "day" if days == 1 else "days"
                prize_label += f" (limit of {limit:,} {payouts} per member in {days:,} {period})"
            else:
                prize_label += " (limit of 1 payout per server per UTC day)"
        deadline = discord.utils.format_dt(battle["ends_at"], "R")
        text += f"\n\n**Prize:** {prize_label}\n**Votes submitted:** {vote_count:,}\n\nVoting closes {deadline}."
        if battle["reveal_voters"]:
            text += " Voter names will be posted in the thread at that time."
        text = role_ping_text(text, role_ids)
    view = message_view(f"## {heading}\n{text}")
    if artwork is not None:
        view.children[0].add_item(ui.MediaGallery(discord.MediaGalleryItem(artwork, description="Collectible matchup")))
    buttons = [
        BattleVoteButton(battle["battle_id"], choice, label=f"Vote for {item['title']}"[:80], disabled=closed)
        for choice, (_, item) in enumerate(entries, start=1)
    ]
    buttons.append(BattleVoteButton(battle["battle_id"], 0, label="Remove vote", disabled=closed))
    view.children[0].add_item(ui.ActionRow(*buttons))
    return view


def battle_post_role_ids(message):
    # Older posts put the role in a separate top-level text display.
    for part in message.components:
        if isinstance(part, discord.Container) and part.children:
            part = part.children[0]
        if isinstance(part, discord.TextDisplay):
            if match := ROLE_MENTION.fullmatch(part.content.rpartition(" ")[2]):
                return [int(match[1])]
    return []


class Battles:
    def __init__(self, bot, guild_locks):
        self.bot = bot
        self.db = bot.db
        self.guild_locks = guild_locks
        # Refresh vote controls on battles that were already open when the cog started.
        self.refresh_open_posts = True
        self.post_updates = set()

    async def settings(self, guild_id):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """SELECT *, battle_start_at(COALESCE(next_battle_at, statement_timestamp()), start_time,
                                             start_days, statement_timestamp()) AS scheduled_at
                   FROM battles_settings WHERE guild_id = %s""",
                (guild_id,),
            )
            return await cur.fetchone() or DEFAULT_SETTINGS.copy()

    async def open_round(self, guild_id):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """SELECT battle_id, ends_at FROM battles
                   WHERE guild_id = %s AND closed_at IS NULL AND ends_at > clock_timestamp()""",
                (guild_id,),
            )
            return await cur.fetchone()

    async def edit_deadline(self, guild_id, battle_id, ends_at):
        if ends_at <= discord.utils.utcnow():
            raise ValueError("Choose a voting deadline in the future.")
        settings = await self.settings(guild_id)
        if settings["enabled"] and settings["scheduled"] and ends_at > settings["scheduled_at"]:
            next_draw = discord.utils.format_dt(settings["scheduled_at"], "F")
            raise ValueError(f"Voting must close by the next scheduled battle at {next_draw}.")
        cur = await self.db.execute(
            """UPDATE battles SET ends_at = %s
               WHERE guild_id = %s AND battle_id = %s AND closed_at IS NULL
                 AND ends_at > clock_timestamp() AND %s > clock_timestamp()""",
            (ends_at, guild_id, battle_id, ends_at),
        )
        if not cur.rowcount:
            raise ValueError("Voting has closed or the new deadline has passed.")
        self.post_updates.add(battle_id)

    def currency_settings(self, guild_id):
        extension = self.bot.guild_settings.get(guild_id, {}).get("currency")
        return extension.settings if extension and extension.settings else {}

    async def rankings(self, guild_id, *, by_member, member_id=None, limit, offset):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """WITH ranked AS (
                       SELECT CASE WHEN %(by_member)s THEN entry.member_id
                                   ELSE (entry.item->>'item_id')::bigint END AS id,
                              (array_agg(entry.item->>'title' ORDER BY battle.battle_id DESC))[1] AS title,
                              count(*) AS battles,
                              count(*) FILTER (
                                  WHERE entry.votes > entry.opponent_votes
                                    AND entry.votes + entry.opponent_votes >= battle.minimum_votes
                              ) AS wins
                       FROM battles AS battle
                       CROSS JOIN LATERAL (VALUES
                           (battle.first_member_id, battle.first_item, battle.first_votes, battle.second_votes),
                           (battle.second_member_id, battle.second_item, battle.second_votes, battle.first_votes)
                       ) AS entry(member_id, item, votes, opponent_votes)
                       WHERE battle.guild_id = %(guild)s AND NOT battle.is_test
                         AND battle.closed_at IS NOT NULL AND battle.message_id IS NOT NULL
                         AND (%(member)s::bigint IS NULL OR entry.member_id = %(member)s)
                       GROUP BY id ORDER BY wins DESC, id
                       LIMIT %(limit)s OFFSET %(offset)s
                   )
                   SELECT ranked.id, COALESCE(item.title, ranked.title) AS title, ranked.battles, ranked.wins
                   FROM ranked LEFT JOIN shop_items AS item
                     ON NOT %(by_member)s AND (item.guild_id, item.item_id) = (%(guild)s, ranked.id)
                   ORDER BY ranked.wins DESC, ranked.id""",
                {"guild": guild_id, "by_member": by_member, "member": member_id, "limit": limit, "offset": offset},
            )
            return await cur.fetchall()

    async def opted_in(self, guild_id, member_id):
        cur = await self.db.execute(
            "SELECT 1 FROM battle_opt_ins WHERE (guild_id, member_id) = (%s, %s) AND opted_in",
            (guild_id, member_id),
        )
        return await cur.fetchone() is not None

    async def set_opt_in(self, member, enabled, *, require_enabled=True):
        if not isinstance(member, discord.Member) or member.bot or member.system:
            raise ValueError("Collectible battles are available to server members.")
        cur = await self.db.execute(
            """INSERT INTO battle_opt_ins (guild_id, member_id, opted_in)
               SELECT %(guild)s, %(member)s, %(enabled)s
               WHERE NOT %(enabled)s OR EXISTS (
                   SELECT 1 FROM currency_settings AS currency LEFT JOIN battles_settings AS settings USING (guild_id)
                   WHERE currency.guild_id = %(guild)s AND currency.enabled
                     AND (NOT %(require_enabled)s OR settings.enabled)
               )
               ON CONFLICT (guild_id, member_id) DO UPDATE SET opted_in = EXCLUDED.opted_in""",
            {"guild": member.guild.id, "member": member.id, "enabled": enabled, "require_enabled": require_enabled},
        )
        if not cur.rowcount:
            raise ValueError("Collectible battles are disabled in this server.")
        return "You joined collectible battles." if enabled else "You left collectible battles."

    async def create_round(self, settings, channel, member_ids, items, duration, *,
                           is_test, next_start=None, start_now=False, ends_by=None):
        emoji = self.currency_settings(channel.guild.id).get("unique_badge_emoji", DEFAULT_UNIQUE_BADGE_EMOJI)
        # Save the badge details and effects used when posting or rebuilding this matchup.
        snapshots = [
            Jsonb({key: item[key] for key in ITEM_FIELDS} | {
                "owner": item.get("owner"), "unique_emoji": emoji,
                "role_id": item["purchased_role_id"] if item["owned"] else item["role_id"],
            })
            for item in items
        ]
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """WITH eligible AS MATERIALIZED (
                       SELECT settings.guild_id FROM battles_settings AS settings
                       JOIN currency_settings AS currency USING (guild_id)
                       WHERE NOT %(is_test)s AND settings.guild_id = %(guild)s AND settings.channel_id = %(channel)s
                         AND settings.enabled AND currency.enabled
                         AND (NOT %(scheduled)s OR (
                             settings.scheduled AND settings.next_battle_at IS NOT DISTINCT FROM %(due_at)s
                             AND (%(start_now)s
                                  OR battle_start_at(settings.next_battle_at, settings.start_time,
                                                     settings.start_days, statement_timestamp()) <= clock_timestamp())
                             AND settings.collection_keys = %(collections)s AND settings.round_days = %(days)s
                             AND settings.start_days = %(start_days)s::integer[]
                             AND settings.start_time = %(start_time)s AND %(next_start)s > clock_timestamp()
                         ))
                         AND settings.winner_prize = %(prize)s AND settings.member_prize_limit = %(member_limit)s
                         AND settings.member_prize_days = %(member_days)s
                         AND (settings.winner_prize = 0 OR (
                             member_accepts_currency(settings.guild_id, %(first)s)
                             AND member_accepts_currency(settings.guild_id, %(second)s)
                         ))
                         AND (
                             SELECT count(*) FROM battle_opt_ins AS opt_in
                             JOIN shop_purchases AS owned USING (guild_id, member_id)
                             JOIN shop_items AS item USING (guild_id, item_id)
                             WHERE opt_in.guild_id = settings.guild_id AND opt_in.opted_in
                               AND owned.battle_eligible AND NOT item.draft
                               AND (NOT %(scheduled)s OR cardinality(settings.collection_keys) = 0
                                    OR lower(replace(item.collection_name, ' ', '')) = ANY(settings.collection_keys))
                               AND (owned.member_id, owned.item_id) IN ((%(first)s, %(first_id)s),
                                                                        (%(second)s, %(second_id)s))
                         ) = 2
                       FOR UPDATE OF settings
                   ), added AS (
                       INSERT INTO battles (guild_id, channel_id, first_member_id, second_member_id,
                                            first_item, second_item, minimum_votes, reveal_voters, ends_at, is_test,
                                            winner_prize, member_prize_limit, member_prize_days)
                       SELECT %(guild)s, %(channel)s, %(first)s, %(second)s, %(first_item)s, %(second_item)s,
                              %(votes)s, %(reveal)s,
                              LEAST(clock_timestamp() + %(duration_seconds)s * interval '1 second',
                                    %(ends_by)s::timestamptz),
                              %(is_test)s,
                              %(prize)s, %(member_limit)s, %(member_days)s
                       WHERE %(is_test)s OR EXISTS (SELECT 1 FROM eligible)
                       ON CONFLICT (guild_id) WHERE closed_at IS NULL DO NOTHING RETURNING *
                   ), advanced AS (
                       UPDATE battles_settings AS settings SET next_battle_at = %(next_start)s
                       FROM added WHERE settings.guild_id = added.guild_id AND %(scheduled)s
                   ) SELECT * FROM added""",
                {"guild": channel.guild.id, "channel": channel.id, "first": member_ids[0], "second": member_ids[1],
                 "first_item": snapshots[0], "second_item": snapshots[1], "first_id": items[0]["item_id"],
                 "second_id": items[1]["item_id"], "votes": settings["minimum_votes"],
                 "reveal": settings["reveal_voters"],
                 "duration_seconds": duration.total_seconds(), "ends_by": ends_by, "is_test": is_test,
                 "scheduled": next_start is not None, "start_days": settings["start_days"],
                 "due_at": settings["next_battle_at"], "next_start": next_start, "start_time": settings["start_time"],
                 "start_now": start_now,
                 "collections": settings["collection_keys"], "days": settings["round_days"],
                 "prize": 0 if is_test else settings["winner_prize"], "member_limit": settings["member_prize_limit"],
                 "member_days": settings["member_prize_days"]},
            )
            return await cur.fetchone()

    async def start_manual(self, guild, members, items, seconds, *, is_test):
        settings = await self.settings(guild.id)
        if not settings["enabled"]:
            raise ValueError("Enable collectible battles first.")
        channel = battle_channel(guild, settings["channel_id"])
        if (len(members) != 2 or any(not isinstance(member, discord.Member) or member.guild.id != guild.id
                                     or member.bot or member.system for member in members)
                or members[0].id == members[1].id):
            raise ValueError("Choose two different members of this server.")
        if items[0]["item_id"] == items[1]["item_id"]:
            raise ValueError("Choose two different collectibles.")

        if not is_test and not settings["winner_prize"]:
            raise ValueError("Configure a winner’s prize before starting a paid battle.")
        db = DbCurrency(self.db, guild.id)
        entries = []
        for member, item in zip(members, items):
            if not is_test and not await self.opted_in(guild.id, member.id):
                raise ValueError(f"{member.mention} must opt in to collectible battles first.")
            if not is_test and (await DbParticipation(self.db, guild.id).get(member.id))["currency_paused"]:
                raise ValueError(f"{member.mention} is unavailable for paid battles.")
            owned = await db.items(member.id, owned_only=True, item_id=item["item_id"], standalone_effects=True)
            if not is_test:
                if not owned or owned[0]["draft"]:
                    raise ValueError(f"Choose a published collectible owned by {member.mention}.")
                if not owned[0]["battle_eligible"]:
                    raise ValueError(f"{member.mention} has excluded that collectible from battles.")
            entries.append(owned[0] | {"owner": collectible_owner(member)} if owned else item)

        battle = await self.create_round(
            settings, channel, tuple(member.id for member in members), entries, timedelta(seconds=seconds),
            is_test=is_test,
        )
        if battle is None:
            raise ValueError("A battle is already open, or the battle settings or collectible eligibility changed.")
        await self.sync(guild, battle)
        label = "test battle" if is_test else "paid battle"
        if battle["message_id"] is None:
            return f"The {label} reached its deadline before it could be posted."
        jump = f"https://discord.com/channels/{guild.id}/{channel.id}/{battle['message_id']}"
        await log_activity(self.bot, guild, "battles", f"Started {label} {battle['battle_id']}. [Battle]({jump})")
        return f"{label.capitalize()} started in {channel.mention}. [Open battle]({jump})"

    async def due_schedules(self, guild_id=None, *, start_now=False):
        # The server-wide poll assigns a starting date to any existing schedule without one.
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """WITH initialized AS (
                       UPDATE battles_settings SET next_battle_at = statement_timestamp()
                       WHERE %(guild)s::bigint IS NULL AND enabled AND scheduled AND next_battle_at IS NULL
                   )
                   SELECT settings.*, schedule.scheduled_at
                   FROM battles_settings AS settings
                   JOIN currency_settings AS currency USING (guild_id)
                   CROSS JOIN LATERAL (
                       SELECT battle_start_at(COALESCE(settings.next_battle_at, statement_timestamp()),
                                              settings.start_time, settings.start_days, statement_timestamp())
                              AS scheduled_at
                   ) AS schedule
                   WHERE (%(guild)s::bigint IS NULL OR settings.guild_id = %(guild)s)
                     AND settings.enabled AND settings.scheduled AND currency.enabled
                     AND settings.channel_id IS NOT NULL
                     AND (%(start_now)s
                          OR (settings.next_battle_at IS NOT NULL AND schedule.scheduled_at <= statement_timestamp()))
                     AND NOT EXISTS (SELECT 1 FROM battles WHERE guild_id = settings.guild_id AND closed_at IS NULL)""",
                {"guild": guild_id, "start_now": start_now},
            )
            return await cur.fetchall()

    async def eligible_items(self, guild, collections, *, paid=False):
        cur = await self.db.execute(
            """SELECT owned.member_id, owned.item_id FROM shop_purchases AS owned
               JOIN battle_opt_ins AS opt_in USING (guild_id, member_id)
               JOIN guild_members AS member USING (guild_id, member_id)
               JOIN shop_items AS item USING (guild_id, item_id)
               WHERE owned.guild_id = %s AND opt_in.opted_in AND owned.battle_eligible AND NOT item.draft
                 AND (NOT %s OR NOT member.currency_paused) AND (
                   cardinality(%s::text[]) = 0 OR lower(replace(item.collection_name, ' ', '')) = ANY(%s)
               )""",
            (guild.id, paid, collections, collections),
        )
        eligible = defaultdict(set)
        for member_id, item_id in await cur.fetchall():
            eligible[member_id].add(item_id)
        for member_id in tuple(eligible):
            member = guild.get_member(member_id)
            if member is None and not guild.chunked:
                try:
                    member = await guild.fetch_member(member_id)
                except discord.NotFound:
                    pass
            if member is None or member.bot or member.system:
                del eligible[member_id]
        return eligible

    async def draw_members(self, guild_id, eligible):
        if len(eligible) < 2:
            return None
        cur = await self.db.execute(
            """SELECT first_member_id, second_member_id FROM battles
               WHERE guild_id = %s AND NOT is_test AND message_id IS NOT NULL ORDER BY battle_id DESC LIMIT %s""",
            (guild_id, max(10, len(eligible))),
        )
        recent = await cur.fetchall()
        cur = await self.db.execute(
            """SELECT member_id, greatest(
                   (SELECT battle_id FROM battles WHERE guild_id = %(guild)s AND first_member_id = member_id
                    AND NOT is_test AND message_id IS NOT NULL ORDER BY battle_id DESC LIMIT 1),
                   (SELECT battle_id FROM battles WHERE guild_id = %(guild)s AND second_member_id = member_id
                    AND NOT is_test AND message_id IS NOT NULL ORDER BY battle_id DESC LIMIT 1)
               ) FROM unnest(%(members)s::bigint[]) AS members(member_id)""",
            {"guild": guild_id, "members": list(eligible)},
        )
        last_battle = dict(await cur.fetchall())
        matchups = member_matchups(eligible, recent, last_battle)
        if not matchups:
            return None
        if len(matchups) == 1 or any(last_battle[member] is None for member in matchups[0]):
            return random.choice(matchups)
        # When both members have played, only ties in their individual priority need this lookup.
        first, second = zip(*matchups)
        cur = await self.db.execute(
            """SELECT a, b FROM unnest(%(first)s::bigint[], %(second)s::bigint[]) AS choices(a, b)
               ORDER BY (SELECT battle_id FROM battles
                         WHERE guild_id = %(guild)s AND NOT is_test AND message_id IS NOT NULL
                           AND least(first_member_id, second_member_id) = least(a, b)
                           AND greatest(first_member_id, second_member_id) = greatest(a, b)
                         ORDER BY battle_id DESC LIMIT 1) NULLS FIRST, random()
               LIMIT 1""",
            {"guild": guild_id, "first": list(first), "second": list(second)},
        )
        return await cur.fetchone()

    async def draw_collectibles(self, guild_id, first, second):
        cur = await self.db.execute(
            """SELECT item_id FROM unnest(%(items)s::bigint[]) AS candidates(item_id)
               WHERE coalesce(
                   (SELECT true FROM battles WHERE guild_id = %(guild)s AND NOT is_test
                    AND message_id IS NOT NULL AND (first_item->>'item_id')::bigint = item_id LIMIT 1),
                   (SELECT true FROM battles WHERE guild_id = %(guild)s AND NOT is_test
                    AND message_id IS NOT NULL AND (second_item->>'item_id')::bigint = item_id LIMIT 1),
                   false
               )""",
            {"guild": guild_id, "items": list(first | second)},
        )
        seen = {item_id for (item_id,) in await cur.fetchall()}
        if (first | second) - seen:
            # Any combination with a first-time collectible is itself new.
            return min((pair for pair in product(first, second) if pair[0] != pair[1]),
                       key=lambda pair: (sum(item in seen for item in pair), random.random()))

        cur = await self.db.execute(
            """SELECT a, b FROM unnest(%(first)s::bigint[]) AS first(a)
               CROSS JOIN unnest(%(second)s::bigint[]) AS second(b) WHERE a <> b
               ORDER BY coalesce(
                   (SELECT true FROM battles WHERE guild_id = %(guild)s AND NOT is_test AND message_id IS NOT NULL
                    AND (first_item->>'item_id')::bigint = a AND (second_item->>'item_id')::bigint = b LIMIT 1),
                   (SELECT true FROM battles WHERE guild_id = %(guild)s AND NOT is_test AND message_id IS NOT NULL
                    AND (first_item->>'item_id')::bigint = b AND (second_item->>'item_id')::bigint = a LIMIT 1),
                   false
               ), random() LIMIT 1""",
            {"guild": guild_id, "first": list(first), "second": list(second)},
        )
        return await cur.fetchone()

    async def start_scheduled(self, guild, *, start_now=False):
        schedules = await self.due_schedules(guild.id, start_now=start_now)
        if not schedules:
            if start_now:
                raise ValueError("Enable automatic battles and wait for any open battle to finish before starting one.")
            return
        settings = schedules[0]
        channel = battle_channel(guild, settings["channel_id"])
        eligible = await self.eligible_items(guild, settings["collection_keys"], paid=settings["winner_prize"] > 0)
        members = await self.draw_members(guild.id, eligible)
        now = discord.utils.utcnow()
        scheduled_at = settings["scheduled_at"]
        interval = timedelta(days=settings["round_days"])
        next_start = next_battle_start(now, scheduled_at, settings["round_days"], settings["start_time"])
        ends_by = scheduled_at if start_now and scheduled_at > now else None
        if members is None:
            if start_now:
                raise ValueError("Couldn’t find a valid matchup for this battle. The next scheduled draw is unchanged.")
            # Keep the same nonce if Discord accepted the notice but saving the next date failed.
            nonce = sha256(f"battle/skip/{guild.id}/{settings['next_battle_at']}".encode()).hexdigest()[:25]
            await channel.send(view=message_view(SKIP_NOTICE), allowed_mentions=NO_MENTIONS, nonce=nonce)
            await self.db.execute(
                """UPDATE battles_settings SET next_battle_at = %s
                   WHERE guild_id = %s AND next_battle_at IS NOT DISTINCT FROM %s
                     AND enabled AND scheduled AND round_days = %s AND start_time = %s
                     AND start_days = %s::integer[]""",
                (next_start, guild.id, settings["next_battle_at"], settings["round_days"], settings["start_time"],
                 settings["start_days"]),
            )
            return

        members = random.choice((members, members[::-1]))
        item_ids = await self.draw_collectibles(guild.id, *(eligible[member] for member in members))
        db = DbCurrency(self.db, guild.id)
        items = []
        for member_id, item_id in zip(members, item_ids):
            owned = await db.items(member_id, item_id=item_id, owned_only=True, standalone_effects=True)
            member = guild.get_member(member_id)
            if member is None:
                try:
                    member = await guild.fetch_member(member_id)
                except discord.NotFound:
                    pass
            if not owned or member is None:
                break
            items.append(owned[0] | {"owner": collectible_owner(member)})
        if len(items) != len(members):
            if start_now:
                raise ValueError("The matchup changed during the draw. Try again.")
            return
        battle = await self.create_round(
            settings, channel, members, items, interval, is_test=False, next_start=next_start,
            start_now=start_now, ends_by=ends_by,
        )
        if battle is None:
            if start_now:
                raise ValueError("A battle is already open, or the battle settings or collectible eligibility changed.")
            return
        await self.sync(guild, battle)
        if battle["message_id"] is None:
            return "The battle reached its deadline before it could be posted."
        await log_activity(self.bot, guild, "battles", f"Started collectible battle {battle['battle_id']}.")
        jump = f"https://discord.com/channels/{guild.id}/{channel.id}/{battle['message_id']}"
        return f"Battle started in {channel.mention}. [Open battle]({jump})"

    async def vote(self, guild_id, battle_id, message_id, voter_id, choice):
        cur = await self.db.execute(
            """SELECT record_battle_vote(guild_id, battle_id, %(message)s, %(voter)s, %(choice)s::smallint),
                      CASE %(choice)s WHEN 1 THEN first_item->>'title' WHEN 2 THEN second_item->>'title' END
               FROM battles WHERE (guild_id, battle_id) = (%(guild)s, %(battle)s)""",
            {"message": message_id, "voter": voter_id, "choice": choice, "guild": guild_id, "battle": battle_id},
        )
        row = await cur.fetchone()
        if row is None:
            return "This battle is unavailable."
        status, title = row
        if status in ("recorded", "removed"):
            self.post_updates.add(battle_id)
        if status in ("recorded", "changed", "already_voted"):
            name = f"**{discord.utils.escape_markdown(title)}**"
            if status == "already_voted":
                return f"✔️ You already voted for {name}. Use the button to remove your vote."
            deadline = "You may change your vote until voting closes."
            if status == "recorded":
                return f"🗳️ Vote for {name} recorded. {deadline}"
            return f"🔁 Vote changed to {name}. {deadline}"
        return {
            "removed": "❌ Vote removed. You may vote again before voting closes.",
            "no_vote": "You haven’t voted in this battle yet.",
            "unavailable": "This battle is unavailable.",
            "closed": "Voting has closed for this battle.",
            "entrant": "Participants in the battle do not get a vote.",
        }[status]

    async def save(self, battle, **changes):
        assignments = sql.SQL(", ").join(sql.SQL("{} = %s").format(sql.Identifier(key)) for key in changes)
        await self.db.execute(
            sql.SQL("UPDATE battles SET {} WHERE guild_id = %s AND battle_id = %s").format(assignments),
            (*changes.values(), battle["guild_id"], battle["battle_id"]),
        )
        battle.update(changes)

    async def find_post(self, channel, battle, matches):
        async for message in channel.history(after=battle["created_at"], limit=None):
            if message.author.id == self.bot.user.id and any(
                matches(child) for container in message.components if isinstance(container, discord.Container)
                for child in container.children
            ):
                return message

    async def thread_post(self, thread, battle, purpose, text, *, item=None):
        if await self.find_post(thread, battle, lambda child: isinstance(child, discord.TextDisplay)
                                and child.content == text):
            return
        image = None
        if item is not None:
            image = await load_battle_collectible(
                self.bot.media_dir, battle["guild_id"], item,
                budget=min(thread.guild.filesize_limit, COLLECTIBLE_UPLOAD_BUDGET),
            )
        try:
            view = (collectible_post_view(battle["guild_id"], item, text, image)
                    if item is not None else message_view(text))
            await thread.send(view=view, files=[image] if image else [], allowed_mentions=NO_MENTIONS,
                              nonce=battle_nonce(battle, purpose))
        finally:
            if image is not None:
                image.close()

    async def discussion(self, guild, battle, message):
        if battle["thread_id"] is not None:
            return guild.get_thread(battle["thread_id"]) or await guild.fetch_channel(battle["thread_id"])
        # A thread started from a message shares the message's ID.
        thread = guild.get_thread(message.id)
        if thread is None:
            try:
                thread = await guild.fetch_channel(message.id)
            except discord.NotFound:
                first, second = (item["title"][:45] for _, item in battle_entries(battle))
                thread = await message.create_thread(name=f"{first} vs. {second}")
        if not isinstance(thread, discord.Thread):
            raise ValueError("The battle discussion is unavailable.")
        await self.save(battle, thread_id=thread.id)
        return thread

    async def post_entries(self, thread, battle):
        for choice, (member, item) in enumerate(battle_entries(battle), start=1):
            intro = (f"Battle entry for <@{member}>." if battle["is_test"] and not item.get("owner")
                     else f"From <@{member}>’s collection.")
            details = collectible_text(item, unique_emoji=item.get("unique_emoji", DEFAULT_UNIQUE_BADGE_EMOJI),
                                       role_id=item.get("role_id"))
            await self.thread_post(thread, battle, f"collectible-{choice}", f"{intro}\n{details}", item=item)
        await self.save(battle, entries_posted=True)

    async def post_voters(self, thread, battle):
        cur = await self.db.execute(
            """SELECT choice, voter_id FROM battle_votes WHERE guild_id = %s AND battle_id = %s
               ORDER BY choice, voter_id""",
            (battle["guild_id"], battle["battle_id"]),
        )
        votes = {1: [], 2: []}
        for choice, voter in await cur.fetchall():
            votes[choice].append(f"<@{voter}>")
        for choice, (member, item) in enumerate(battle_entries(battle), start=1):
            heading = f"Votes for {battle_collectible_label(member, item, is_test=battle['is_test'])}"
            mentions = votes[choice]
            for start in range(0, max(1, len(mentions)), 80):
                names = ", ".join(mentions[start:start + 80]) or "None"
                await self.thread_post(thread, battle, f"voters-{choice}-{start}", f"{heading}\n{names}")

    def view(self, battle, artwork, *, vote_count=0, role_ids=()):
        symbol = "$$"
        if battle.get("winner_prize"):
            symbol = self.currency_settings(battle["guild_id"]).get("symbol", "$$")
        return battle_view(battle, artwork, currency_symbol=symbol, vote_count=vote_count, role_ids=role_ids)

    async def post(self, guild, battle, channel):
        channel = battle_channel(guild, channel.id)
        role_id = None if battle["is_test"] else (await self.settings(guild.id))["ping_role_id"]
        if role_id is not None:
            try:
                delivery_channel(guild, channel.id, [role_id])
            except ValueError as error:
                logger.warning(f"Could not ping the battle role in guild {guild.id}: {error}")
                role_id = None

        role_ids = [role_id] if role_id is not None else []
        items = [item for _, item in battle_entries(battle)]
        artwork = await load_battle_preview(self.bot.media_dir, guild, items)
        try:
            view = self.view(battle, artwork, role_ids=role_ids)
            return await channel.send(view=view, files=[artwork] if artwork else [],
                                      allowed_mentions=role_ping_mentions(role_ids), nonce=battle_nonce(battle, "post"))
        finally:
            if artwork:
                artwork.close()

    async def edit_post(self, guild, battle, message):
        closed = battle["closed_at"] is not None
        vote_count = 0
        if not closed:
            cur = await self.db.execute(
                "SELECT count(*) FROM battle_votes WHERE (guild_id, battle_id) = (%s, %s)",
                (battle["guild_id"], battle["battle_id"]),
            )
            (vote_count,) = await cur.fetchone()
        attachments = message.attachments
        preview = None
        if attachments:
            artwork = f"attachment://{attachments[0].filename}"
        else:
            items = [item for _, item in battle_entries(battle)]
            preview = await load_battle_preview(self.bot.media_dir, guild, items)
            artwork = preview
            if preview is not None:
                attachments = [preview]
            else:
                artwork = next(
                    (item.media.url for container in message.components if isinstance(container, discord.Container)
                     for child in container.children if isinstance(child, discord.MediaGalleryComponent)
                     for item in child.items),
                    None,
                )
        try:
            role_ids = [] if closed else battle_post_role_ids(message)
            view = self.view(battle, artwork, vote_count=vote_count, role_ids=role_ids)
            edits = {"attachments": attachments} if attachments else {}
            await message.edit(view=view, allowed_mentions=NO_MENTIONS, **edits)
        finally:
            if preview is not None:
                preview.close()

    async def sync(self, guild, battle, *, refresh_post=False):
        if battle["closed_at"] is None and battle["ends_at"] <= discord.utils.utcnow():
            async with self.db.cursor(row_factory=dict_row) as cur:
                await cur.execute("SELECT * FROM close_battle(%s, %s)", (guild.id, battle["battle_id"]))
                battle.update(await cur.fetchone())
        closed = battle["closed_at"] is not None
        if closed and battle["winner_prize"] and battle["prize_status"] is None:
            cur = await self.db.execute(
                "SELECT settle_battle_prize(%s, %s)", (guild.id, battle["battle_id"]),
            )
            battle["prize_status"] = (await cur.fetchone())[0]

        channel = guild.get_channel(battle["channel_id"])
        if channel is None:
            try:
                channel = await guild.fetch_channel(battle["channel_id"])
            except discord.NotFound:
                channel = None
        message = None
        if channel is not None and battle["message_id"] is None:
            target = f"leonof:battle:{battle['battle_id']}:1"
            message = await self.find_post(channel, battle, lambda child: isinstance(child, discord.ActionRow)
                                           and any(getattr(button, "custom_id", None) == target
                                                   for button in child.children))
            if message is None and battle["ends_at"] > discord.utils.utcnow():
                message = await self.post(guild, battle, channel)
            if message is not None:
                await self.save(battle, message_id=message.id)
        elif channel is not None:
            try:
                message = await channel.fetch_message(battle["message_id"])
            except discord.NotFound:
                pass

        if message is not None:
            if closed or refresh_post:
                await self.edit_post(guild, battle, message)
            if not battle["entries_posted"] or (closed and battle["reveal_voters"]):
                try:
                    thread = await self.discussion(guild, battle, message)
                    if not battle["entries_posted"]:
                        await self.post_entries(thread, battle)
                    if closed and battle["reveal_voters"]:
                        await self.post_voters(thread, battle)
                except discord.NotFound:
                    logger.warning(f"Discussion for battle {battle['battle_id']} is gone in guild {guild.id}.")
                    await self.save(battle, entries_posted=True)
        if closed:
            await self.save(battle, results_posted=True)
            label = "test battle" if battle["is_test"] else "collectible battle"
            await log_activity(self.bot, guild, "battles", f"Closed {label} {battle['battle_id']}.")

    @tasks.loop(seconds=15)
    async def dispatch(self):
        refresh_posts = self.refresh_open_posts
        # Batch updates while collecting new changes during Discord edits.
        post_updates, self.post_updates = self.post_updates, set()
        try:
            async with self.db.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    """SELECT * FROM battles WHERE NOT results_posted
                       AND (%s OR battle_id = ANY(%s::bigint[]) OR message_id IS NULL
                            OR NOT entries_posted OR ends_at <= clock_timestamp())
                       ORDER BY ends_at""",
                    (refresh_posts, list(post_updates)),
                )
                rounds = await cur.fetchall()
            self.refresh_open_posts = False
        except Exception:
            self.post_updates.update(post_updates)
            logger.exception("Could not check collectible battles")
            return
        for battle in rounds:
            guild = self.bot.get_guild(battle["guild_id"])
            if guild is None:
                continue
            battle_id = battle["battle_id"]
            refresh_post = refresh_posts or battle_id in post_updates
            if guild.unavailable:
                if refresh_post:
                    self.post_updates.add(battle_id)
                continue
            async with self.guild_locks[guild.id]:
                try:
                    # Reload under the guild lock in case the admin panel updated this battle.
                    async with self.db.cursor(row_factory=dict_row) as cur:
                        await cur.execute("SELECT * FROM battles WHERE guild_id = %s AND battle_id = %s",
                                          (guild.id, battle["battle_id"]))
                        current = await cur.fetchone()
                    if current and not current["results_posted"]:
                        await self.sync(guild, current, refresh_post=refresh_post and current["message_id"] is not None)
                except Exception:
                    if refresh_post:
                        self.post_updates.add(battle_id)
                    logger.exception(f"Could not update battle {battle['battle_id']} in guild {guild.id}")
        try:
            due = await self.due_schedules()
        except Exception:
            logger.exception("Could not check collectible battle schedules")
            return
        for settings in due:
            guild = self.bot.get_guild(settings["guild_id"])
            if guild is None or guild.unavailable:
                continue
            async with self.guild_locks[guild.id]:
                try:
                    await self.start_scheduled(guild)
                except (ValueError, discord.Forbidden, discord.NotFound) as error:
                    logger.warning(f"Could not start a collectible battle in guild {guild.id}. {error}")
                except Exception:
                    logger.exception(f"Could not start a collectible battle in guild {guild.id}")

    @dispatch.before_loop
    async def wait_for_discord(self):
        await self.bot.wait_until_ready()
