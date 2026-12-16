from hashlib import sha256

import discord
from discord import ui
from discord.ext import tasks
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from leonof.activity_log import log_activity
from leonof.collectible_media import COLLECTIBLE_UPLOAD_BUDGET, load_battle_preview, load_collectible_image
from leonof.collectibles import collectible_id
from leonof.messages import message_view
from leonof.util import logger


DEFAULT_SETTINGS = {"enabled": False, "channel_id": None, "minimum_votes": 1, "reveal_voters": False}
NO_MENTIONS = discord.AllowedMentions.none()
ITEM_FIELDS = (
    "item_id", "title", "description", "image", "collection_name", "series_number", "collectible_number",
    "crop_artwork", "horizontal_alignment", "vertical_alignment",
    "gloss", "tilt_x", "tilt_y", "drop_shadow", "rotation",
)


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


def battle_entries(battle):
    return (
        (battle["first_member_id"], battle["first_item"]),
        (battle["second_member_id"], battle["second_item"]),
    )


def battle_nonce(battle, purpose):
    return sha256(f"battle/{battle['guild_id']}/{battle['battle_id']}/{purpose}".encode()).hexdigest()[:25]


class BattleVoteButton(
    ui.DynamicItem[ui.Button], template=r"leonof:battle:(?P<battle>[0-9]{1,20}):(?P<choice>[12])",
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


def battle_view(battle, artwork=None):
    entries = battle_entries(battle)
    names = [discord.utils.escape_markdown(item["title"]) for _, item in entries]
    closed = battle["closed_at"] is not None
    text = (
        "## Test collectible battle\n"
        f"**{names[0]}** (<@{entries[0][0]}>)\n"
        f"**{names[1]}** (<@{entries[1][0]}>)"
    )
    if closed:
        first, second = battle["first_votes"], battle["second_votes"]
        if first + second < battle["minimum_votes"]:
            outcome = f"Fewer than {battle['minimum_votes']:,} members voted."
        elif first == second:
            outcome = "The battle ended in a tie."
        else:
            winner = 0 if first > second else 1
            outcome = f"**{names[winner]}** won the test battle."
        text += f"\n\n{outcome}\n**Final score:** {first:,}–{second:,}"
    else:
        deadline = discord.utils.format_dt(battle["ends_at"], "R")
        votes_notice = "Voter names will be posted in the thread." if battle["reveal_voters"] else "Votes are private."
        text += f"\n\nVoting closes {deadline}. {votes_notice}"
    text += "\nTest battles award no currency."
    view = message_view(text)
    if artwork is not None:
        view.children[0].add_item(ui.MediaGallery(discord.MediaGalleryItem(artwork, description="Collectible matchup")))
    view.children[0].add_item(ui.ActionRow(*(
        BattleVoteButton(battle["battle_id"], choice, label=f"Vote for {item['title']}"[:80], disabled=closed)
        for choice, (_, item) in enumerate(entries, start=1)
    )))
    return view


class Battles:
    def __init__(self, bot, guild_locks):
        self.bot = bot
        self.db = bot.db
        self.guild_locks = guild_locks

    async def settings(self, guild_id):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute("SELECT * FROM battles_settings WHERE guild_id = %s", (guild_id,))
            return await cur.fetchone() or DEFAULT_SETTINGS.copy()

    async def start_test(self, guild, members, items, seconds):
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

        snapshots = [Jsonb({key: item[key] for key in ITEM_FIELDS}) for item in items]
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """INSERT INTO battles (guild_id, channel_id, first_member_id, second_member_id,
                                         first_item, second_item,
                                         minimum_votes, reveal_voters, ends_at)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, clock_timestamp() + %s * interval '1 second')
                   ON CONFLICT (guild_id) WHERE closed_at IS NULL DO NOTHING RETURNING *""",
                (guild.id, channel.id, members[0].id, members[1].id, *snapshots,
                 settings["minimum_votes"], settings["reveal_voters"], seconds),
            )
            battle = await cur.fetchone()
        if battle is None:
            raise ValueError("A battle is already open in this server.")
        await self.sync(guild, battle)
        if battle["message_id"] is None:
            return "The test battle reached its deadline before it could be posted."
        jump = f"https://discord.com/channels/{guild.id}/{channel.id}/{battle['message_id']}"
        await log_activity(self.bot, guild, "battles", f"Started test battle {battle['battle_id']}. [Battle]({jump})")
        return f"Test battle started in {channel.mention}. [Open battle]({jump})"

    async def vote(self, guild_id, battle_id, message_id, voter_id, choice):
        cur = await self.db.execute("SELECT record_battle_vote(%s, %s, %s, %s, %s::smallint)",
                                    (guild_id, battle_id, message_id, voter_id, choice))
        (status,) = await cur.fetchone()
        return {
            "accepted": "Vote recorded. You can change your vote until voting closes.",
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
            image = await load_collectible_image(
                self.bot.media_dir, battle["guild_id"], item,
                budget=min(thread.guild.filesize_limit, COLLECTIBLE_UPLOAD_BUDGET),
            )
        try:
            await thread.send(view=message_view(text, image=image), files=[image] if image else [],
                              allowed_mentions=NO_MENTIONS,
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
            text = f"## {discord.utils.escape_markdown(item['title'])}\n**Collector:** <@{member}>"
            if label := collectible_id(item):
                text += f"\n**Collectible ID:** {discord.utils.escape_markdown(label)}"
            if item["description"].strip():
                text += f"\n\n{item['description']}"
            await self.thread_post(thread, battle, f"collectible-{choice}", text, item=item)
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
            heading = f"**Votes for {discord.utils.escape_markdown(item['title'])}** (<@{member}>)"
            mentions = votes[choice]
            for start in range(0, max(1, len(mentions)), 80):
                names = ", ".join(mentions[start:start + 80]) or "None"
                await self.thread_post(thread, battle, f"voters-{choice}-{start}", f"{heading}\n{names}")

    async def publish_result(self, guild, battle, message):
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
            edits = {"attachments": attachments} if attachments else {}
            await message.edit(view=battle_view(battle, artwork), allowed_mentions=NO_MENTIONS, **edits)
        finally:
            if preview is not None:
                preview.close()

    async def sync(self, guild, battle):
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
                channel = battle_channel(guild, channel.id)
                items = [item for _, item in battle_entries(battle)]
                artwork = await load_battle_preview(self.bot.media_dir, guild, items)
                try:
                    message = await channel.send(view=battle_view(battle, artwork), files=[artwork] if artwork else [],
                                                 allowed_mentions=NO_MENTIONS, nonce=battle_nonce(battle, "post"))
                finally:
                    if artwork:
                        artwork.close()
            if message is not None:
                await self.save(battle, message_id=message.id)
        elif channel is not None:
            try:
                message = await channel.fetch_message(battle["message_id"])
            except discord.NotFound:
                pass

        if battle["closed_at"] is None and battle["ends_at"] <= discord.utils.utcnow():
            async with self.db.cursor(row_factory=dict_row) as cur:
                await cur.execute("SELECT * FROM close_battle(%s, %s)", (guild.id, battle["battle_id"]))
                battle = await cur.fetchone()
        closed = battle["closed_at"] is not None
        if message is not None:
            if closed:
                await self.publish_result(guild, battle, message)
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
            await log_activity(self.bot, guild, "battles", f"Closed test battle {battle['battle_id']}.")

    @tasks.loop(seconds=15)
    async def dispatch(self):
        try:
            async with self.db.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    """SELECT * FROM battles WHERE NOT results_posted
                       AND (message_id IS NULL OR NOT entries_posted OR ends_at <= clock_timestamp())
                       ORDER BY ends_at""",
                )
                rounds = await cur.fetchall()
        except Exception:
            logger.exception("Could not check collectible battles")
            return
        for battle in rounds:
            guild = self.bot.get_guild(battle["guild_id"])
            if guild is None or guild.unavailable:
                continue
            async with self.guild_locks[guild.id]:
                try:
                    # The admin panel may have updated the battle while the lock was held.
                    async with self.db.cursor(row_factory=dict_row) as cur:
                        await cur.execute("SELECT * FROM battles WHERE guild_id = %s AND battle_id = %s",
                                          (guild.id, battle["battle_id"]))
                        current = await cur.fetchone()
                    if current and not current["results_posted"]:
                        await self.sync(guild, current)
                except Exception:
                    logger.exception(f"Could not update battle {battle['battle_id']} in guild {guild.id}")

    @dispatch.before_loop
    async def wait_for_discord(self):
        await self.bot.wait_until_ready()
