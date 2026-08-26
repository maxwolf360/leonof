import bisect
import discord
import io
import json
import psycopg

from datetime import datetime, timezone
from discord.ext import commands
from leonof.db import DbReputationPoints, DbReputationReactionHistory, DbReactionRolesGroups
from leonof.util import LeonofGuildMember, logger
from operator import itemgetter
from psycopg.types.json import Jsonb


class ReactionRoles(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.name = "reaction_roles"

    # Listeners

    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload):
        if payload.emoji.is_unicode_emoji():
            guild_id = payload.guild_id
            settings = self.bot.guild_settings[guild_id][self.name].settings
            db_role_groups = DbReactionRolesGroups(db=self.bot.db, guild_id=guild_id)
            group = await db_role_groups.read_by_message_id(payload.message_id)
            if (
                settings["enabled"]
                and group
                and payload.emoji.name in group["reactions"]
                and payload.user_id != self.bot.user.id
            ):
                # Get guild
                guild = self.bot.get_guild(guild_id)
                if not guild:
                    guild = await self.bot.fetch_guild(guild_id)
                # Member is included
                member = payload.member
                # Get role
                role_id = group['reactions'][payload.emoji.name]
                role_to_add = guild.get_role(role_id)
                if not role_to_add:
                    role_to_add = await guild.fetch_role(role_id)
                logger.debug(
                    f"Adding role {role_to_add.id} to user {member.id} in "
                    f"guild {guild.id}"
                )
                await member.add_roles(role_to_add)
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
    async def on_raw_reaction_remove(self, payload):
        if payload.emoji.is_unicode_emoji():
            guild_id = payload.guild_id
            settings = self.bot.guild_settings[guild_id][self.name].settings
            db_role_groups = DbReactionRolesGroups(db=self.bot.db, guild_id=guild_id)
            group = await db_role_groups.read_by_message_id(payload.message_id)
            if (
                settings["enabled"]
                and group
                and payload.emoji.name in group["reactions"]
                and payload.user_id != self.bot.user.id
                and group["remove_on_unreact"]
            ):
                # Get guild
                guild = self.bot.get_guild(guild_id)
                if not guild:
                    guild = await self.bot.fetch_guild(guild_id)
                # Get member
                member = guild.get_member(payload.user_id)
                if not member:
                    member = await guild.fetch_member(payload.user_id)
                # Get role
                role_id = group['reactions'][payload.emoji.name]
                role_to_remove = guild.get_role(role_id)
                if not role_to_remove:
                    role_to_remove = await guild.fetch_role(role_id)
                logger.debug(
                    f"Removing role {role_to_remove.id} from user {member.id} "
                    f"in guild {guild.id}"
                )
                await member.remove_roles(role_to_remove)

    # Commands

    @commands.hybrid_group(
        name="reaction_roles",
        with_app_command=True,
        description="Configures reaction roles"
    )
    async def reaction_roles(self, ctx):
        if not ctx.invoked_subcommand:
            await ctx.send("Invalid subcommand!", ephemeral=True)

    # /reaction_roles enabled

    @commands.has_guild_permissions(administrator=True)
    @reaction_roles.command(name="enabled")
    async def reaction_roles_enabled(self, ctx, enabled: bool):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        await ext_settings.set("enabled", True if enabled else False)
        await ctx.send("Reaction roles enabled." if enabled else "Reaction roles disabled.", ephemeral=True)

    # /reaction_roles set

    @reaction_roles.group(name="set")
    async def reaction_roles_set(self, ctx):
        if not ctx.invoked_subcommand:
            await ctx.send("Invalid subcommand!", ephemeral=True)

    # /reaction_roles embed add/edit

    @reaction_roles.group(name="embed")
    async def reaction_roles_embed(self, ctx):
        if not ctx.invoked_subcommand:
            await ctx.send("Invalid subcommand!", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reaction_roles_embed.command(name="add")
    async def reaction_roles_embed_add(
        self,
        ctx,
        channel: discord.TextChannel,
        title: str,
        source_message: discord.Message,
        show_icon: bool = False
    ):
        embed = discord.Embed(
            title=title,
            description=source_message.content,
            color=discord.Color.blurple()
        )
        if ctx.guild.icon and show_icon:
            embed.set_thumbnail(url=ctx.guild.icon.url)
        await channel.send(embed=embed)
        await ctx.send(f"Sent embed to use for reaction roles in {channel.mention}.", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reaction_roles_embed.command(name="edit")
    async def reaction_roles_embed_edit(
        self,
        ctx,
        message: discord.Message,
        title: str,
        source_message: discord.Message,
        show_icon: bool = False
    ):
        embed = discord.Embed(
            title=title,
            description=source_message.content,
            color=discord.Color.blurple()
        )
        if ctx.guild.icon and show_icon:
            embed.set_thumbnail(url=ctx.guild.icon.url)
        await message.edit(embed=embed)
        await ctx.send(f"Edited embed {message.jump_url}.", ephemeral=True)

    # /reaction_roles group add|remove

    @reaction_roles.group(name="group")
    async def reaction_roles_group(self, ctx):
        if not ctx.invoked_subcommand:
            await ctx.send("Invalid subcommand!", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reaction_roles_group.command(name="add")
    @discord.app_commands.choices(
        group_type=[
            discord.app_commands.Choice(name="Single", value="single"),
            discord.app_commands.Choice(name="Multi", value="multi")
        ]
    )
    async def reaction_roles_group_add(
        self,
        ctx,
        name: str,
        message: discord.Message,
        group_type: discord.app_commands.Choice[str],
        remove_on_unreact: bool = True
    ):
        db_role_groups = DbReactionRolesGroups(db=self.bot.db, guild_id=ctx.guild.id)
        # Check for existing
        role_group = await db_role_groups.read(name=name)
        if role_group:
            await ctx.send(f"Reaction roles group {name} already exists.", ephemeral=True)
        else:
            logger.debug(f"Creating new reaction roles group {name} in guild {ctx.guild.id}")
            await db_role_groups.create(
                name=name,
                group_type=group_type.value,
                remove_on_unreact=remove_on_unreact,
                message_id=message.id,
                channel_id=message.channel.id
            )
            await ctx.send(f"Added new reaction roles group {name} to message {message.jump_url}.", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reaction_roles_group.command(name="remove")
    async def reaction_roles_group_remove(
        self,
        ctx,
        name: str
    ):
        db_role_groups = DbReactionRolesGroups(db=self.bot.db, guild_id=ctx.guild.id)
        # Check for existing
        role_group = await db_role_groups.read(name=name)
        if role_group:
            logger.debug(f"Removing reaction roles group {name} in guild {ctx.guild.id}")
            await db_role_groups.remove(name=name)
            await ctx.send(f"Removed role group {name}.", ephemeral=True)
        else:
            await ctx.send(f"Couldn't find reaction group {name}.", ephemeral=True)

    # /reaction_roles reaction add|remove

    @reaction_roles.group(name="reaction")
    async def reaction_roles_reaction(self, ctx):
        if not ctx.invoked_subcommand:
            await ctx.send("Invalid subcommand!", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reaction_roles_reaction.command(name="add")
    async def reaction_roles_reaction_add(self, ctx, name: str, emoji: str, role: discord.Role):
        db_role_groups = DbReactionRolesGroups(db=self.bot.db, guild_id=ctx.guild.id)
        role_group = await db_role_groups.read(name=name)
        if role_group:
            group_reactions = role_group["reactions"]
            if emoji in group_reactions:
                await ctx.send(f"Emoji is already configured as a reaction for group {name}.", ephemeral=True)
            else:
                group_reactions[emoji] = role.id
                await db_role_groups.set_reactions(name=name, reactions=group_reactions)
                # Set reaction on message
                reaction_channel = self.bot.get_channel(role_group["channel_id"])
                if not reaction_channel:
                    reaction_channel = await self.bot.fetch_channel(role_group["channel_id"])
                reaction_message = await reaction_channel.fetch_message(role_group["message_id"])
                if reaction_message:
                    await reaction_message.add_reaction(emoji)
                await ctx.send(f"Set {emoji} to give role {role.mention}.", ephemeral=True)
        else:
            await ctx.send(f"Couldn't find reaction group {name}.", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reaction_roles_reaction.command(name="remove")
    async def reaction_roles_reaction_remove(self, ctx, name: str, emoji: str):
        db_role_groups = DbReactionRolesGroups(db=self.bot.db, guild_id=ctx.guild.id)
        role_group = await db_role_groups.read(name=name)
        if role_group:
            group_reactions = role_group["reactions"]
            if emoji in group_reactions:
                del group_reactions[emoji]
                await db_role_groups.set_reactions(name=name, reactions=group_reactions)
                # Remove reaction from message
                reaction_channel = self.bot.get_channel(role_group["channel_id"])
                if not reaction_channel:
                    reaction_channel = await self.bot.fetch_channel(role_group["channel_id"])
                reaction_message = await reaction_channel.fetch_message(role_group["message_id"])
                if reaction_message:
                    await reaction_message.clear_reaction(emoji)
                await ctx.send(f"Removed {emoji} from reaction group {name}.", ephemeral=True)
            else:
                await ctx.send(f"Emoji not found in reaction group {name}.", ephemeral=True)
        else:
            await ctx.send(f"Couldn't find reaction group {name}.", ephemeral=True)

    # /reaction_roles settings

    @reaction_roles.group(name="settings")
    async def reaction_roles_settings(self, ctx):
        if not ctx.invoked_subcommand:
            await ctx.send("Invalid subcommand!", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reaction_roles_settings.command(name="show")
    async def reaction_roles_settings_show(self, ctx):
        settings = self.bot.guild_settings[ctx.guild.id][self.name].settings
        settings_dict = {k: settings[k] for k in settings.keys()}
        del settings_dict["guild_id"]  # No need to show guild ID
        settings_json = json.dumps(settings_dict, indent=4, ensure_ascii=False)
        settings_io = io.BytesIO(settings_json.encode())
        settings_file = discord.File(settings_io, filename="reaction_roles_settings.json")
        await ctx.send(file=settings_file, ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reaction_roles_settings.command(name="import")
    async def reaction_roles_settings_import(self, ctx, json: str):
        await ctx.send("Not implemented yet.", ephemeral=True)


async def setup(bot):
    await bot.add_cog(ReactionRoles(bot))
