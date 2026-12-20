import asyncio
import bisect
import discord

from aiohttp import ClientError
from datetime import datetime, timedelta, timezone
from discord.ext import commands
from leonof.activity_log import log_activity
from leonof.db import DbActivityHistory, DbReputationPoints, DbReputationReactionHistory
from leonof.emojis import matching_emoji
from leonof.messages import ACTIVITY_CHANNEL_TYPES, embed_media_urls, media_urls, message_view
from leonof.milestones import MilestoneButton, level_notice
from leonof.util import LeonofGuildMember, logger
from psycopg import Error
from weakref import WeakValueDictionary


class Reputation(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.name = "reputation"
        self.member_locks = WeakValueDictionary()
        self.reaction_locks = WeakValueDictionary()

    def settings_for(self, guild_id):
        extension = self.bot.guild_settings.get(guild_id, {}).get(self.name)
        return extension.settings if extension else {}

    def points_user(self, settings, member):
        key = (member.guild.id, member.id)
        # Serialize each member's awards, limits, and level role updates.
        lock = self.member_locks.setdefault(key, asyncio.Lock())
        return ReputationUser(self.bot, settings, member, lock)

    async def fetch_reacted_message(self, payload):
        try:
            channel = self.bot.get_channel(payload.channel_id)
            if channel is None:
                channel = await self.bot.fetch_channel(payload.channel_id)
            return await channel.fetch_message(payload.message_id)
        except (discord.NotFound, discord.Forbidden):
            return None

    async def fetch_member(self, guild, member_id):
        member = guild.get_member(member_id)
        if member is None:
            try:
                member = await guild.fetch_member(member_id)
            except discord.NotFound:
                return None
        return member

    def reputation_message_eligible(self, settings, message):
        age = datetime.now(timezone.utc) - message.created_at
        return (
            (message.attachments or message.embeds)
            and age <= timedelta(minutes=settings["max_message_age_minutes"])
        )

    @commands.Cog.listener()
    async def on_allowed_message(self, message):
        await self.award_post_activity(message)

    @commands.Cog.listener()
    async def on_allowed_message_embed(self, message):
        await self.award_post_activity(message, delayed=True)

    async def award_post_activity(self, message, *, delayed=False):
        if (
            message.guild is None or message.webhook_id is not None
            or message.author.bot or message.author.system or message.is_system()
            or message.channel.type not in ACTIVITY_CHANNEL_TYPES
        ):
            return
        settings = self.settings_for(message.guild.id)
        if not settings.get("enabled") or message.channel.id not in settings["activity_channels"]:
            return

        media_points = settings["activity_media_points"]
        if media_points and not any(embed_media_urls(message) if delayed else media_urls(message)):
            media_points = 0
        if delayed and not media_points:
            return

        points = settings["activity_message_points"] + media_points
        if points:
            moderation = self.bot.get_cog("Moderation")
            if moderation is not None and await moderation.blocks_message(message, check_content=delayed):
                return
            user = self.points_user(settings, message.author)
            await user.award_message_activity(message, points, media_points=media_points, delayed=delayed)

    @commands.Cog.listener()
    async def on_allowed_reaction_add(self, payload):
        await self.handle_reaction(payload, removed=False)

    @commands.Cog.listener()
    async def on_allowed_reaction_remove(self, payload):
        await self.handle_reaction(payload, removed=True)

    async def handle_reaction(self, payload, *, removed):
        bot_user = self.bot.user
        if bot_user is not None and payload.user_id == bot_user.id:
            return

        settings = self.settings_for(payload.guild_id)
        if not settings.get("enabled"):
            return

        reaction_key = str(payload.emoji.id or payload.emoji.name)
        award_key = matching_emoji(reaction_key, settings["reactions"]) if not removed else None
        member = payload.member
        reputation = removed or (
            payload.channel_id in settings["reaction_channels"] and award_key is not None
        )
        activity = (
            not removed and member is not None and not member.bot and not member.system
            and payload.channel_id in settings["activity_channels"]
            and settings["activity_reaction_points"] > 0
            and settings["activity_reaction_cap"] > 0
        )
        if not (reputation or activity):
            return

        # Keep rapid adds and removals in gateway order across message fetches.
        key = (payload.message_id, payload.user_id, reaction_key)
        lock = self.reaction_locks.setdefault(key, asyncio.Lock())
        async with lock:
            if removed and not await DbReputationReactionHistory(self.bot.db).has_reversible_award(
                payload.guild_id, payload.user_id, payload.message_id, reaction_key,
            ):
                return
            message = await self.fetch_reacted_message(payload)
            if (
                message is None or message.guild is None or message.author.bot or message.author.system
                or message.author.id == payload.user_id
            ):
                return
            moderation = self.bot.get_cog("Moderation")

            if reputation and (removed or self.reputation_message_eligible(settings, message)):
                author = await self.fetch_member(message.guild, message.author.id)
                if author:
                    if not removed and moderation is not None and await moderation.blocks_message(message):
                        return
                    user = self.points_user(settings, author)
                    label = str(payload.emoji)
                    if removed:
                        await user.lose_reaction(message, reaction_key, payload.user_id, label=label)
                    else:
                        await user.receive_reaction(
                            message, reaction_key, payload.user_id,
                            points=settings["reactions"][award_key], label=label,
                        )

            if activity and message.channel.type in ACTIVITY_CHANNEL_TYPES:
                if moderation is not None and await moderation.blocks_message(message):
                    return
                user = self.points_user(settings, member)
                await user.award_reaction_activity(message, reaction_key)

    async def revoke_post_awards(self, member, message_id):
        settings = self.settings_for(member.guild.id)
        user = self.points_user(settings, member)
        async with user.lock:
            removed = await user.db_points.revoke_post_awards(member.id, message_id)
            if removed and any(removed) and settings.get("enabled"):
                try:
                    await user.read_points()
                    await user.recalculate_roles(announce=False)
                except (discord.HTTPException, ClientError, TimeoutError, Error):
                    logger.exception(f"Could not update level roles for member {member.id} after post removal")
            return removed

    async def recalculate_guild_roles(self, guild):
        settings = self.settings_for(guild.id)
        db_points = DbReputationPoints(self.bot.db, guild.id)
        updated = failed = 0
        for member_id in await db_points.member_ids():
            member = await self.fetch_member(guild, member_id)
            if member is None:
                continue
            user = self.points_user(settings, member)
            async with user.lock:
                await user.read_points()
                try:
                    await user.recalculate_roles()
                except discord.HTTPException:
                    logger.exception(f"Could not update level roles for member {member_id} in guild {guild.id}")
                    failed += 1
                else:
                    updated += 1
        return updated, failed


async def setup(bot):
    await bot.add_cog(Reputation(bot))


def level_points(settings, row):
    reputation = row["points_received"] or 0
    activity = row["activity_points"]
    if settings["level_points"] == "reputation":
        return reputation
    if settings["level_points"] == "activity":
        return activity
    return reputation + activity


def earned_role_ids(settings, level):
    configured = settings["roles"]
    earned = [role_id for role_id, threshold in configured.items() if level >= threshold]
    if not settings["stack"] and len(earned) > 1:
        return [sorted(earned, key=configured.__getitem__)[-1]]
    return earned


class ReputationUser:
    def __init__(self, bot, settings: dict, member: discord.Member, lock: asyncio.Lock):
        self.bot = bot
        self.db = bot.db
        self.settings = settings
        self.member = member
        self.guild = member.guild
        self.lock = lock
        self.db_points = DbReputationPoints(self.db, self.guild.id)
        self.db_reaction_history = DbReputationReactionHistory(self.db)
        self.db_activity_history = DbActivityHistory(self.db, self.guild.id, member.id)

    async def async_init(self):
        await LeonofGuildMember(self.db, self.member, self.guild).async_init()
        await self.db_points.create(self.member.id)
        await self.read_points()

    async def read_points(self):
        row = await self.db_points.read(self.member.id)
        self.points_received = row["points_received"] or 0
        self.activity_points = row["activity_points"]
        self.level_points = level_points(self.settings, row)
        thresholds = self.settings["levels"]
        self.level = bisect.bisect(thresholds, self.level_points)
        self.points_for_next_level = (
            thresholds[self.level] - self.level_points if self.level < len(thresholds) else None
        )

    def next_level_text(self):
        if self.points_for_next_level is None:
            return ""
        sources = {"both": "reputation or activity", "reputation": "reputation", "activity": "activity"}
        source = sources[self.settings["level_points"]]
        return f"{self.points_for_next_level:,} {source} points until next level."

    async def refresh_progress(self, *, announce_level=True, announce_roles=True):
        old_level = self.level
        await self.read_points()
        if old_level != self.level:
            await log_activity(self.bot, self.guild, "leveling",
                               f"{self.member.mention} changed from level {old_level} to {self.level}.")
        try:
            await self.recalculate_roles(announce=announce_roles)
        except discord.HTTPException:
            logger.exception(f"Could not update level roles for member {self.member.id} in guild {self.guild.id}")
        if announce_level:
            await self.announce_level_change(old_level)

    async def announce_level_change(self, old_level):
        if self.level == old_level or not self.settings["announcements"]:
            return
        heading, body = level_notice(self.member.mention, self.level,
                                    previous_level=old_level, progress=self.next_level_text())
        text = f"## {heading}\n{body}"
        milestone = (MilestoneButton(self.guild.id, self.member.id, self.level)
                     if self.level > old_level else None)
        thumbnail = self.member.display_avatar if milestone else self.member.avatar
        await self.send_notice("announcements_channel_id", text, thumbnail=thumbnail, button=milestone)

    async def send_notice(self, setting, text, *, thumbnail=None, details=None, button=None):
        channel_id = self.settings[setting]
        if channel_id is None:
            return
        try:
            channel = self.guild.get_channel(channel_id)
            if channel is None:
                channel = await self.guild.fetch_channel(channel_id)
            view = message_view(text, thumbnail=thumbnail.url if thumbnail else None)
            if details is not None:
                view.children[0].add_item(discord.ui.Separator(visible=False))
                view.children[0].add_item(discord.ui.TextDisplay(details))
            if button is not None:
                view.children[0].add_item(discord.ui.ActionRow(button))
            await channel.send(
                view=view,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.HTTPException:
            logger.exception(f"Could not send points notification to channel {channel_id}")

    async def recalculate_roles(self, *, announce=True):
        configured = self.settings["roles"]
        if not configured:
            return

        current_roles = {str(role.id): role for role in self.member.roles}
        earned = earned_role_ids(self.settings, self.level)
        stacking = self.settings["stack"] or sum(self.level >= level for level in configured.values()) < 2
        announce = announce and self.settings["announcements"]

        for role_id in earned:
            if role_id in current_roles:
                continue
            role = self.guild.get_role(int(role_id))
            if role is None:
                continue
            await self.member.add_roles(role)
            await log_activity(self.bot, self.guild, "leveling",
                               f"Granted {role.mention} to {self.member.mention} at level {self.level}.")
            if announce:
                await self.send_notice(
                    "announcements_channel_id",
                    f"## 🏅 Role Earned\n{self.member.mention} earned {role.mention} at level {self.level}.",
                    thumbnail=self.member.avatar,
                )

        for role_id, role in current_roles.items():
            if role_id not in configured or role_id in earned:
                continue
            await self.member.remove_roles(role)
            await log_activity(self.bot, self.guild, "leveling",
                               f"Removed {role.mention} from {self.member.mention} at level {self.level}.")
            if announce and stacking:
                await self.send_notice(
                    "announcements_channel_id",
                    f"## ❌ Role Lost\n{self.member.mention} lost {role.mention} at level {self.level}.",
                    thumbnail=self.member.avatar,
                )

    async def set_points(
        self, points: int, *, activity: bool = False, actor: discord.Member, announce_reputation: bool = True,
    ):
        async with self.lock:
            await self.async_init()
            column = "activity_points" if activity else "points_received"
            await self.db_points.set(self.member.id, column, points)
            kind, previous = ("activity", self.activity_points) if activity else ("reputation", self.points_received)
            await log_activity(self.bot, self.guild, "points", f"{actor.mention} set {self.member.mention}’s {kind} points "
                               f"from {previous:,} to {points:,}.")
            await self.refresh_progress(announce_level=not activity, announce_roles=not activity)
            if announce_reputation and not activity and self.settings["verbose_messages"]:
                await self.send_notice(
                    "verbose_messages_channel_id",
                    f"💻 An admin set {self.member.mention}’s reputation points to {points}.",
                    thumbnail=self.member.avatar,
                )

    async def award_message_activity(self, message: discord.Message, points: int, *, media_points=0, delayed=False):
        async with self.lock:
            if delayed:
                await self.async_init()
                if await self.db_activity_history.award_late_media(message.id, media_points):
                    await self.log_award(message, "activity", media_points, "Media")
                    await self.refresh_progress(announce_roles=False)
                    return
            cooldown = timedelta(seconds=self.settings["activity_message_cooldown_seconds"])
            last_award = await self.db_activity_history.last_message_award()
            if last_award and message.created_at < last_award + cooldown:
                return

            if not delayed:
                await self.async_init()
            if await self.db_activity_history.award(message.id, "", points, message.created_at, media_awarded=bool(media_points)):
                source = "Message"
                if media_points:
                    source = "Media" if points == media_points else "Message and media"
                await self.log_award(message, "activity", points, source)
                await self.refresh_progress(announce_roles=False)

    async def award_reaction_activity(self, message: discord.Message, reaction: str):
        async with self.lock:
            already_awarded = await self.db_activity_history.reaction_points(message.id)
            remaining = self.settings["activity_reaction_cap"] - already_awarded
            points = min(self.settings["activity_reaction_points"], remaining)
            if points <= 0:
                return

            await self.async_init()
            if await self.db_activity_history.award(message.id, reaction, points, datetime.now(timezone.utc)):
                await self.log_award(message, "activity", points, "Added a reaction")
                await self.refresh_progress(announce_roles=False)

    async def receive_reaction(
        self, message: discord.Message, reaction_key: str, reacter_id: int, *, points: int, label: str,
    ):
        async with self.lock:
            await self.async_init()
            deadline = message.created_at + timedelta(minutes=self.settings["max_message_age_minutes"])
            awarded = await self.db_reaction_history.award(
                self.member.id, reacter_id, message.id, self.guild.id, reaction_key, points, deadline,
                cap=self.settings["reputation_per_message_cap"],
            )
            if awarded:
                await self.log_award(message, "reputation", awarded, f"Reaction by <@{reacter_id}>")
                await self.refresh_progress()
                await self.announce_reaction(message, label, reacter_id, awarded, removed=False)

    async def lose_reaction(self, message: discord.Message, reaction_key: str, reacter_id: int, *, label: str):
        async with self.lock:
            await self.async_init()
            points = await self.db_reaction_history.revoke(
                self.member.id, reacter_id, message.id, self.guild.id, reaction_key
            )
            if points:
                await self.log_award(message, "reputation", points, f"Reaction removed by <@{reacter_id}>")
                await self.refresh_progress()
                await self.announce_reaction(message, label, reacter_id, points, removed=True)

    async def log_award(self, message, feature, points, source):
        await log_activity(self.bot, self.guild, feature,
                           f"{self.member.mention} {points:+,} {feature} points ({source}). "
                           f"[Message]({message.jump_url})")

    async def announce_reaction(self, message, emoji, reacter_id, points, *, removed):
        if not self.settings["verbose_messages"]:
            return

        if points > 0:
            change = "restored" if removed else "gave"
            punctuation = "." if removed else "!"
            description = f"<@{reacter_id}> {change} reputation points to {self.member.mention}{punctuation}"
        else:
            description = f"<@{reacter_id}> took away reputation points from {self.member.mention}."
        outcome = "Removed" if removed else "Reaction"
        details = f"**{outcome}:** {emoji}\n**Points:** {points:+,}\n**Message:** {message.jump_url}"
        if progress := self.next_level_text():
            details += f"\n\n*{progress}*"
        if removed:
            await self.send_notice("verbose_messages_channel_id", f"{description}\n{details}")
        else:
            await self.send_notice("verbose_messages_channel_id", description, details=details)
