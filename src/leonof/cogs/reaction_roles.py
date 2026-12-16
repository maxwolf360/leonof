import asyncio
from weakref import WeakValueDictionary

import discord
from discord.ext import commands

from leonof.activity_log import log_activity
from leonof.db import DbReactionRolesGroups


class ReactionRoles(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.name = "reaction_roles"
        self.group_locks = WeakValueDictionary()

    @commands.Cog.listener()
    async def on_allowed_reaction_add(self, payload):
        if payload.member is not None:
            await self.handle_reaction(payload, removed=False)

    @commands.Cog.listener()
    async def on_allowed_reaction_remove(self, payload):
        await self.handle_reaction(payload, removed=True)

    async def handle_reaction(self, payload, *, removed):
        guild_id = payload.guild_id
        extension = self.bot.guild_settings.get(guild_id, {}).get(self.name)
        if not extension or not extension.settings.get("enabled") or payload.user_id == self.bot.user.id:
            return
        if not payload.emoji.is_unicode_emoji():
            return
        groups = DbReactionRolesGroups(self.bot.db, guild_id)
        match = await groups.read_by_message_id(payload.message_id, payload.emoji.name)
        if match is None:
            return
        group, reaction = match
        if removed and not group["remove_on_unreact"]:
            return
        key = (guild_id, group["group_id"], payload.user_id)
        lock = self.group_locks.setdefault(key, asyncio.Lock())
        async with lock:
            await self.update_roles(payload, group, reaction, removed=removed)

    async def update_roles(self, payload, group, reaction, *, removed):
        guild = self.bot.get_guild(payload.guild_id) or await self.bot.fetch_guild(payload.guild_id)
        role_id = group["reactions"][reaction]
        try:
            role = guild.get_role(role_id) or await guild.fetch_role(role_id)
            if group["group_type"] == "single":
                # Gateway member updates can lag behind completed Discord role requests.
                member = await guild.fetch_member(payload.user_id)
            else:
                member = (payload.member or guild.get_member(payload.user_id)
                          or await guild.fetch_member(payload.user_id))
        except discord.NotFound:
            return

        if removed:
            had_role = role in member.roles
            await member.remove_roles(role)
            if had_role:
                await log_activity(self.bot, guild, "reaction_roles", f"Removed {role.mention} from {member.mention}.")
            return

        moderation = self.bot.get_cog("Moderation")
        if moderation is not None and await moderation.message_rejected(payload.guild_id, payload.message_id):
            return
        removed_ids = set()
        if group["group_type"] == "single":
            managed = set(group["reactions"].values())
            for previous in member.roles:
                if previous.id in managed and previous.id != role_id:
                    await member.remove_roles(previous)
                    removed_ids.add(previous.id)
                    await log_activity(self.bot, guild, "reaction_roles",
                                       f"Removed {previous.mention} from {member.mention}.")
        await member.add_roles(role)
        if role not in member.roles:
            await log_activity(self.bot, guild, "reaction_roles", f"Granted {role.mention} to {member.mention}.")

        if removed_ids:
            channel_id = group["channel_id"]
            channel = self.bot.get_channel(channel_id) or await self.bot.fetch_channel(channel_id)
            message = await channel.fetch_message(group["message_id"])
            for emoji, mapped_role in group["reactions"].items():
                if mapped_role in removed_ids:
                    await message.remove_reaction(emoji, member)


async def setup(bot):
    await bot.add_cog(ReactionRoles(bot))
