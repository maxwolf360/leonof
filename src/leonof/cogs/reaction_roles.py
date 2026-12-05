from discord.ext import commands
from leonof.activity_log import log_activity
from leonof.db import DbReactionRolesGroups
from leonof.util import logger


class ReactionRoles(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.name = "reaction_roles"

    # Listeners

    @commands.Cog.listener()
    async def on_allowed_reaction_add(self, payload):
        extension = self.bot.guild_settings.get(payload.guild_id, {}).get(self.name)
        if not extension or not extension.settings.get("enabled") or payload.user_id == self.bot.user.id:
            return
        if payload.emoji.is_unicode_emoji():
            guild_id = payload.guild_id
            db_role_groups = DbReactionRolesGroups(db=self.bot.db, guild_id=guild_id)
            match = await db_role_groups.read_by_message_id(payload.message_id, payload.emoji.name)
            if match and payload.member:
                group, reaction = match
                # Get guild
                guild = self.bot.get_guild(guild_id)
                if not guild:
                    guild = await self.bot.fetch_guild(guild_id)
                # Member is included
                member = payload.member
                # Get role
                role_id = group['reactions'][reaction]
                role_to_add = guild.get_role(role_id)
                if not role_to_add:
                    role_to_add = await guild.fetch_role(role_id)
                logger.debug(
                    f"Adding role {role_to_add.id} to user {member.id} in "
                    f"guild {guild.id}"
                )
                had_role = role_to_add in member.roles
                await member.add_roles(role_to_add)
                if not had_role:
                    await log_activity(self.bot, guild, "reaction_roles", f"Granted {role_to_add.mention} to {member.mention}.")
                # Check for roles to remove
                if group["group_type"] == "single":
                    # Get roles managed by this group
                    managed_role_ids = set(group["reactions"].values())
                    # Get new member roles that are managed by this group
                    updated_member = guild.get_member(member.id)
                    if not updated_member:
                        updated_member = await guild.fetch_member(member.id)
                    member_roles_to_remove = set([
                        role for role in updated_member.roles
                        if role.id in managed_role_ids
                        and role.id != role_to_add.id
                    ])
                    for role in member_roles_to_remove:
                        await member.remove_roles(role)
                        await log_activity(self.bot, guild, "reaction_roles", f"Removed {role.mention} from {member.mention}.")
                    # Remove the reaction for the role too
                    reactions_to_remove = [
                        emoji for emoji, role_id
                        in group["reactions"].items()
                        if role_id in [
                            role.id for role
                            in member_roles_to_remove
                        ]
                    ]
                    channel = self.bot.get_channel(group["channel_id"])
                    if not channel:
                        channel = await self.bot.fetch_channel(group["channel_id"])
                    message = await channel.fetch_message(group["message_id"])
                    for emoji in reactions_to_remove:
                        await message.remove_reaction(emoji, member)

    @commands.Cog.listener()
    async def on_allowed_reaction_remove(self, payload):
        extension = self.bot.guild_settings.get(payload.guild_id, {}).get(self.name)
        if not extension or not extension.settings.get("enabled") or payload.user_id == self.bot.user.id:
            return
        if payload.emoji.is_unicode_emoji():
            guild_id = payload.guild_id
            db_role_groups = DbReactionRolesGroups(db=self.bot.db, guild_id=guild_id)
            match = await db_role_groups.read_by_message_id(payload.message_id, payload.emoji.name)
            if match and match[0]["remove_on_unreact"]:
                group, reaction = match
                # Get guild
                guild = self.bot.get_guild(guild_id)
                if not guild:
                    guild = await self.bot.fetch_guild(guild_id)
                # Get member
                member = guild.get_member(payload.user_id)
                if not member:
                    member = await guild.fetch_member(payload.user_id)
                # Get role
                role_id = group['reactions'][reaction]
                role_to_remove = guild.get_role(role_id)
                if not role_to_remove:
                    role_to_remove = await guild.fetch_role(role_id)
                logger.debug(
                    f"Removing role {role_to_remove.id} from user {member.id} "
                    f"in guild {guild.id}"
                )
                had_role = role_to_remove in member.roles
                await member.remove_roles(role_to_remove)
                if had_role:
                    await log_activity(self.bot, guild, "reaction_roles", f"Removed {role_to_remove.mention} from {member.mention}.")


async def setup(bot):
    await bot.add_cog(ReactionRoles(bot))
