import bisect
import discord
import emoji
import json

from datetime import datetime, timezone
from discord.ext import commands
from leonof.util import logger, ReputationUser
from psycopg.types.json import Jsonb
from typing import Literal


class Reputation(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.name = "reputation"

    # Listeners

    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload):
        if payload.emoji.is_unicode_emoji():
            guild_id = payload.guild_id
            settings = self.bot.guild_settings[guild_id][self.name]
            if (
                settings["enabled"]
                and payload.channel_id in settings["reaction_channels"]
                and payload.emoji.name in settings["reactions"]
            ):
                channel = await self.bot.fetch_channel(payload.channel_id)
                message = await channel.fetch_message(payload.message_id)
                reacter = payload.member

                # Get objects for each user involved in the reaction
                author_rep = ReputationUser(
                    db=self.bot.db,
                    settings=settings,
                    member=message.author,
                    guild_id=guild_id
                )
                await author_rep.async_init()
                reacter_rep = ReputationUser(
                    db=self.bot.db,
                    settings=settings,
                    member=reacter,
                    guild_id=guild_id
                )
                await reacter_rep.async_init()

                # Add points
                await author_rep.reaction_add(payload.emoji.name, message, reacter)
                await reacter_rep.reaction_add(payload.emoji.name, message, reacter)

                # Log reaction

                rep_points = ReputationPoints(
                    db=self.bot.db,
                    levels=settings["levels"],
                    roles=settings["roles"]
                )
                # Get existing rows before modifying
                author_prev_row = await rep_points.get_member(
                    member_id=message.author.id,
                    guild_id=guild_id
                )
                reacter_prev_row = await rep_points.get_member(
                    member_id=reacter.id,
                    guild_id=guild_id
                )
                # Add points
                await rep_points.add(
                    member_id=message.author.id,
                    guild_id=guild_id,
                    points_type="points_received",
                    points_to_add=settings["reactions"][payload.emoji.name]
                )
                await rep_points.add(
                    member_id=reacter.id,
                    guild_id=guild_id,
                    points_type="points_given",
                    points_to_add=settings["reactions"][payload.emoji.name]
                )
                # Check point effects (level change, etc.)
                await self.check_point_effects(
                    author_prev_row,
                    await rep_points.get_member(
                        member_id=message.author.id,
                        guild_id=guild_id
                    )
                )
                await self.check_point_effects(
                    reacter_prev_row,
                    await rep_points.get_member(
                        member_id=reacter.id,
                        guild_id=guild_id
                    )
                )

            # guild = self.bot.get_guild(payload.guild_id)
            # Get points for this reaction
            reactions = json.loads(self.bot.guild_settings[payload.guild_id].settings["reputation"]["reactions"])
            # if payload.emoji.name in reactions:
                # Check message eligibility
                # if self.message_eligible(message, reacter):
                    points_for_reaction = reactions[payload.emoji.name]
                    user_rep = LeonofUserReputation(
                        settings=self.bot.guild_settings[guild.id].settings["reputation"],
                        db=self.bot.db,
                        member=message.author
                    )
                    await user_rep.async_init()
                    logger.debug(f"Adding {points_for_reaction} points to member {message.author.id} for reaction {payload.emoji.name} from member {reacter.id}")
                    await user_rep.add_points(points_for_reaction)
                    await user_rep.log_reaction(message.author.id, reacter.id, message.id, payload.emoji.name, points_for_reaction)
            else:
                logger.debug(f"Emoji {payload.emoji.name} is not configured to grant any points in guild {payload.guild_id}")
        else:
            logger.warning("Only unicode emoji are supported right now")

    @commands.Cog.listener()
    async def on_raw_reaction_remove(self, payload):
        if payload.emoji.is_unicode_emoji():
            channel = self.bot.get_channel(payload.channel_id)
            message = await channel.fetch_message(payload.message_id)
            guild = self.bot.get_guild(payload.guild_id)
            reacter = guild.get_member(payload.user_id)
            # Check message eligibility
            if self.message_eligible(message, reacter):
                user_rep = LeonofUserReputation(
                    settings=self.bot.guild_settings[guild.id].settings["reputation"],
                    db=self.bot.db,
                    member=message.author
                )
                await user_rep.async_init()
                points_history_row = await user_rep.get_reaction_history(message.author.id, reacter.id, message.id, payload.emoji.name)
                points_given = points_history_row["points_given"]
                logger.debug(points_given)
                if points_given:
                    logger.debug(f"Removing {points_given} from member {message.author.id}")
                    await user_rep.remove_points(points_given)
                    await user_rep.delete_reaction_history(message.author.id, reacter.id, message.id, guild.id, payload.emoji.name)
        else:
            logger.warning("Only unicode emoji are supported right now")

    # Listener utility functions

    def check_point_effects(self, prev_row, new_row):
        settings = self.bot.guild_settings[self.bot.guild_id][self.name]
        old_level = bisect.bisect(settings["levels"])
        new_level = bisect.bisect(json.loads(self.settings["levels"]), self.points)

    # Commands

    @commands.hybrid_group(
        name="reputation",
        with_app_command=True,
        description="Configures reputation points, levels, and roles"
    )
    async def reputation(self, ctx):
        if not ctx.invoked_subcommand:
            await ctx.send("Invalid subcommand!", ephemeral=True)

    # /reputation enabled

    @commands.has_guild_permissions(administrator=True)
    @reputation.command(name="enabled")
    async def reputation_enabled(self, ctx, enabled: bool):
        settings = self.bot.guild_settings[ctx.guild.id][self.name]
        await settings.set("enabled", True if enabled else False)
        await ctx.send("Reputation features enabled." if enabled else "Reputation features disabled.", ephemeral=True)

    # /reputation set

    @reputation.group(name="set")
    async def reputation_set(self, ctx):
        if not ctx.invoked_subcommand:
            await ctx.send("Invalid subcommand!", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reputation_set.command(name="announcements")
    async def reputation_set_announcements(self, ctx, enabled: bool):
        settings = self.bot.guild_settings[ctx.guild.id][self.name]
        await settings.set("announcements", True if enabled else False)
        await ctx.send("Reputation announcements enabled." if enabled else "Reputation announcements disabled.", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reputation_set.command(name="channel")
    async def reputation_set_channel(self, ctx, channel: discord.TextChannel):
        settings = self.bot.guild_settings[ctx.guild.id][self.name]
        await settings.set("announcements_channel_id", channel.id)
        await ctx.send(f"Reputation announcements channel set to {channel.mention}.", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reputation_set.command(name="verbose")
    async def reputation_set_verbose(self, ctx, enabled: bool):
        settings = self.bot.guild_settings[ctx.guild.id][self.name]
        await settings.set("verbose_messages", True if enabled else False)
        await ctx.send("Verbose reputation messages enabled." if enabled else "Verbose reputation messages disabled.", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reputation_set.command(name="verbose_channel")
    async def reputation_set_verbose_channel(self, ctx, channel: discord.TextChannel):
        settings = self.bot.guild_settings[ctx.guild.id][self.name]
        await settings.set("verbose_messages_channel_id", channel.id)
        await ctx.send(f"Verbose reputation messages channel set to {channel.mention}.", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reputation_set.command(name="max_message_age")
    async def reputation_set_max_message_age(self, ctx, minutes: int):
        if minutes > 10080:
            await ctx.send(f"Max message age must be 10,080 minutes (1 week) or fewer.", ephemeral=True)
        else:
            settings = self.bot.guild_settings[ctx.guild.id][self.name]
            await settings.set("max_message_age_minutes", minutes)
            await ctx.send(f"Set max message age to {minutes} minutes.", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reputation_set.command(name="max_message_rep")
    async def reputation_set_max_message_rep(self, ctx, points: int):
        settings = self.bot.guild_settings[ctx.guild.id][self.name]
        await settings.set("max_message_reputation_per_reacter", points)
        await ctx.send(f"Set max message reputation per reacter to {points} points.", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reputation_set.command(name="first_time_message")
    async def reputation_set_first_time_message(self, ctx, enabled: bool):
        settings = self.bot.guild_settings[ctx.guild.id][self.name]
        await settings.set("first_time_reacter_message", True if enabled else False)
        await ctx.send("First time messages to reacters enabled." if enabled else "First time messages to reacters disabled.", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reputation_set.command(name="curve")
    async def reputation_set_curve(self, ctx, type: Literal["manual", "arcane", "disgaea", "linear", "mee6"]):
        settings = self.bot.guild_settings[ctx.guild.id][self.name]
        await settings.set("curve_type", type)
        if type == "manual":
            await ctx.send(f"Set reputation curve type to manual. To define the required points for levels, use `/reputation set levels`.", ephemeral=True)
        else:
            auto_levels = []
            # Hardcode support up to level 100 for now
            max_level = 100
            # Formulas are mostly from https://engau.ge/formulas
            if type == "arcane":
                for i in range(1, max_level + 1):
                    auto_levels.append(sum(100 * (x - 1) + 75 for x in range(1, i+1)))
            elif type == "disgaea":
                for i in range(1, max_level + 1):
                    auto_levels.append(sum(100 * 0.04 * (x - 1)**3 + 0.8 * (x - 1)**2 + 2 * (x - 1) + 0.5 for x in range(1, i+1)))
            elif type == "linear":
                for i in range(1, max_level + 1):
                    auto_levels.append(sum(100 + 20 * (x - 1) for x in range(1, i+1)))
            elif type == "mee6":
                for i in range(1, max_level + 1):
                    auto_levels.append(sum(5 * (x - 1)**2 + 50 * (x - 1) + 100 for x in range(1, i+1)))
            await settings.set("levels", Jsonb(auto_levels))
            await ctx.send(f"Set reputation curve type to {type}. You may want to recalculate roles.", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reputation_set.command(name="levels")
    async def reputation_set_levels(self, ctx, points: str):
        settings = self.bot.guild_settings[ctx.guild.id][self.name]
        curve_type = settings["curve_type"]
        if curve_type == "manual":
            points_list = [int(value.strip()) for value in points.split(",")]
            points_list.sort()
            await settings.set("levels", Jsonb(points_list))
            await ctx.send(f"Set required points for levels to to {points}. You may want to recalculate roles.", ephemeral=True)
        else:
            await ctx.send(f"Curve type {curve_type} does not allow manual levels. Use `/reputation set curve manual` to enable manually configured levels.", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reputation_set.command(name="stack")
    async def reputation_set_stack(self, ctx, enabled: bool):
        settings = self.bot.guild_settings[ctx.guild.id][self.name]
        await settings.set("stack", True if enabled else False)
        await ctx.send("Role stacking enabled." if enabled else "Role stacking disabled.", ephemeral=True)

    # /reputation role add|remove|set

    @reputation.group(name="role")
    async def reputation_role(self, ctx):
        if not ctx.invoked_subcommand:
            await ctx.send("Invalid subcommand!", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reputation_role.command(name="add")
    async def reputation_role_add(self, ctx, role: discord.Role, level: int):
        settings = self.bot.guild_settings[ctx.guild.id][self.name]
        roles = json.loads(settings["roles"])
        if str(role.id) not in roles:
            roles[str(role.id)] = level
            await settings.set("roles", Jsonb(roles))
            await ctx.send(f"Added role {role.name} to be assigned at level {level}.", ephemeral=True)
        else:
            await ctx.send(f"Role {role.name} is already configured to be assigned at level {roles[str(role.id)]}. Use `/role set` if you want to change this.", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reputation_role.command(name="remove")
    async def reputation_role_remove(self, ctx, role: discord.Role):
        settings = self.bot.guild_settings[ctx.guild.id][self.name]
        roles = json.loads(settings["roles"])
        if str(role.id) in roles:
            del roles[str(role.id)]
            await settings.set("roles", Jsonb(roles))
            await ctx.send(f"Removed role {role.name}. It will no longer be assigned at any level.", ephemeral=True)
        else:
            await ctx.send(f"Role {role.name} was not found.", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reputation_role.command(name="set")
    async def reputation_role_set(self, ctx, role: discord.Role, level: int):
        roles = json.loads(self.bot.guild_settings[ctx.guild.id].settings["reputation"]["roles"])
        if str(role.id) in roles:
            if roles[str(role.id)] == level:
                await ctx.send(f"Role {role.name} is already configured to be assigned at level {roles[str(role.id)]}.", ephemeral=True)
            else:
                roles[str(role.id)] = level
                await self.bot.guild_settings[ctx.guild.id].set("roles", json.dumps(roles), "reputation")
                await ctx.send(f"Configured role {role.name} to be assigned at level {level}.", ephemeral=True)
        else:
            await ctx.send(f"Role {role.name} was not found.", ephemeral=True)

    # /reputation recalculate roles

    @configure_reputation.group(name="recalculate")
    async def reputation_recalculate(self, ctx):
        if not ctx.invoked_subcommand:
            await ctx.send("Invalid subcommand!", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reputation_recalculate.command(name="roles")
    async def reputation_recalculate_roles(self, ctx):
        await ctx.send(f"Not implemented.", ephemeral=True)

    # /reputation reaction add|remove|set

    @configure_reputation.group(name="reaction")
    async def reputation_reaction(self, ctx):
        if not ctx.invoked_subcommand:
            await ctx.send("Invalid subcommand!", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reputation_reaction.command(name="add")
    async def reputation_reaction_add(self, ctx, reaction: str, points: int = 1):
        if emoji.is_emoji(reaction):
            reactions = json.loads(self.bot.guild_settings[ctx.guild.id].settings["reputation"]["reactions"])
            if reaction not in reactions:
                reactions[reaction] = points
                await self.bot.guild_settings[ctx.guild.id].set("reactions", json.dumps(reactions, ensure_ascii=False), "reputation")
                await ctx.send(f"Added reaction {reaction} to be worth {points} point(s).", ephemeral=True)
            else:
                await ctx.send(f"Reaction {reaction} is already configured to be worth {reactions[reaction]} point(s). Use `/reaction set` if you want to change this.", ephemeral=True)
        else:
            await ctx.send("Invalid emoji.", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reputation_reaction.command(name="remove")
    async def reputation_reaction_remove(self, ctx, reaction: str):
        if emoji.is_emoji(reaction):
            reactions = json.loads(self.bot.guild_settings[ctx.guild.id].settings["reputation"]["reactions"])
            if reaction in reactions:
                del reactions[reaction]
                await self.bot.guild_settings[ctx.guild.id].set("reactions", json.dumps(reactions, ensure_ascii=False), "reputation")
                await ctx.send(f"Removed reaction {reaction}.", ephemeral=True)
            else:
                await ctx.send(f"Reaction {reaction} was not found.", ephemeral=True)
        else:
            await ctx.send("Invalid emoji.", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reputation_reaction.command(name="set")
    async def reputation_reaction_set(self, ctx, reaction: str, points: int):
        if emoji.is_emoji(reaction):
            reactions = json.loads(self.bot.guild_settings[ctx.guild.id].settings["reputation"]["reactions"])
            if reaction in reactions:
                if reactions[reaction] == points:
                    await ctx.send(f"Reaction {reaction} is already configured to be worth {reactions[reaction]} point(s).", ephemeral=True)
                else:
                    reactions[reaction] = points
                    await self.bot.guild_settings[ctx.guild.id].set("reactions", json.dumps(reactions, ensure_ascii=False), "reputation")
                    await ctx.send(f"Configured reaction {reaction} to be worth {points} point(s).", ephemeral=True)
            else:
                await ctx.send(f"Reaction {reaction} is already configured to be worth {reactions[reaction]} point(s). Use `/reaction set` if you want to change this.", ephemeral=True)
        else:
            await ctx.send("Invalid emoji.", ephemeral=True)

    # /reputation points

    @commands.has_guild_permissions(administrator=True)
    @configure_reputation.command(name="points")
    async def reputation_points(self, ctx, member: discord.Member, points: int):
        user_rep = LeonofUserReputation(
            settings=self.bot.guild_settings[ctx.guild.id].settings["reputation"],
            db=self.bot.db,
            member=member
        )
        await user_rep.async_init()
        await user_rep.set_points(points)
        logger.debug(f"Set {member.name}'s reputation points to `{points}`, removing reaction history")
        await user_rep.delete_author_reaction_history(member.id)
        await ctx.send(f"Set {member.name}'s reputation points to `{points}`.", ephemeral=True)

    # /reputation stack

    # /reputation view me|member (can be used by non-admins!)

    @configure_reputation.group(name="view")
    async def reputation_view(self, ctx):
        if not ctx.invoked_subcommand:
            await ctx.send("Invalid subcommand!", ephemeral=True)

    @reputation_view.command(name="me")
    async def reputation_view_me(self, ctx):
        user_rep = LeonofUserReputation(
            settings=self.bot.guild_settings[ctx.guild.id].settings["reputation"],
            db=self.bot.db,
            member=ctx.author
        )
        await user_rep.async_init()
        await ctx.send(f"You are level `{user_rep.level}` and have `{user_rep.points}` points.", ephemeral=True)

    @reputation_view.command(name="member")
    async def reputation_view_member(self, ctx, member: discord.Member):
        if member.id == ctx.author.id:
            await ctx.send("Use `/reputation view me` to view your own reputation points!", ephemeral=True)
        else:
            user_rep = LeonofUserReputation(
                settings=self.bot.guild_settings[ctx.guild.id].settings["reputation"],
                db=self.bot.db,
                member=member
            )
            await user_rep.async_init()
            await ctx.send(f"{member.name} is level `{user_rep.level}` and has `{user_rep.points}` points.", ephemeral=True)

    @reputation_view.command(name="top")
    async def reputation_view_top(self, ctx, top: int = 10):
        if top > 25 or top < 1:
            await ctx.send("You can view anywhere from the top 1 to the top 25 members.", ephemeral=True)
        else:
            top_members = await self.bot.guild_settings[ctx.guild.id].get_reputation_leaders(top)
            # guild = self.bot.get_guild(ctx.guild.id)
            top_embed = discord.Embed(
                title=f"Top {len(top_members)} reputation earners in {ctx.guild.name}",
                # description=f"These are the top {len(top_members)} reputation earnings in {ctx.guild.name}.",
                color=discord.Color.blurple()
            )
            if ctx.guild.icon:
                top_embed.set_thumbnail(url=ctx.guild.icon.url)
            levels = json.loads(self.bot.guild_settings[ctx.guild.id].settings["reputation"]["levels"])
            embed_values = []
            for i, top_member in enumerate(top_members):
                member = ctx.guild.get_member(top_member["member_id"])
                level = bisect.bisect(levels, top_member["points"])
                embed_values.append(f"{i + 1}. {member.mention} - {top_member['points']} points (Level {level})")
            top_embed.add_field(
                name=f"Standings",
                value="\n".join(embed_values),
                inline=False
            )
            await ctx.send(embed=top_embed)

    # /reputation settings

    @configure_reputation.group(name="settings")
    async def configure_settings(self, ctx):
        if not ctx.invoked_subcommand:
            await ctx.send("Invalid subcommand!", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @configure_settings.command(name="show")
    async def show_settings(self, ctx):
        settings_row = self.bot.guild_settings[ctx.guild.id].settings["reputation"]
        settings_dict = {k: settings_row[k] for k in settings_row.keys()}
        settings_json = json.dumps(settings_dict, indent=4, ensure_ascii=False)
        logger.debug(f"Showing reputation settings for guild {ctx.guild.id}")
        await ctx.send(f"```{settings_json}```", ephemeral=True)




async def setup(bot):
    await bot.add_cog(Reputation(bot))
