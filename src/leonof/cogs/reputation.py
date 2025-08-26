import bisect
import discord
import emoji
import io
import json
import psycopg

from datetime import datetime, timezone
from discord.ext import commands
from leonof.util import LeonofGuildMember, logger
from psycopg import sql
from psycopg.rows import DictRow, dict_row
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
            ext_settings = self.bot.guild_settings[guild_id][self.name]
            settings = ext_settings["settings"]
            if (
                settings["enabled"]
                and payload.channel_id in settings["reaction_channels"]
                and payload.emoji.name in settings["reactions"]
            ):
                # Get message object
                channel = await self.bot.fetch_channel(payload.channel_id)
                message = await channel.fetch_message(payload.message_id)
                # Get author member object
                guild = await self.bot.fetch_guild(guild_id)
                author_member = await guild.fetch_member(payload.message_author_id)
                # Create object to manager author reputation
                author = ReputationUser(self.bot.db, settings, author_member, guild)
                await author.async_init()
                # Award points to author
                await author.receive_reaction(message=message, emoji=payload.emoji.name, reacter=payload.member)
            else:
                logger.debug(f"Emoji {payload.emoji.name} is not configured to grant any points in guild {payload.guild_id}")
        else:
            logger.warning("Only unicode emoji are supported right now")

    @commands.Cog.listener()
    async def on_raw_reaction_remove(self, payload):
        if payload.emoji.is_unicode_emoji():
            guild_id = payload.guild_id
            ext_settings = self.bot.guild_settings[guild_id][self.name]
            settings = ext_settings["settings"]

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
        settings = self.bot.guild_settings[self.bot.guild_id][self.name].settings
        old_level = bisect.bisect(settings["levels"])
        new_level = bisect.bisect(self.settings["levels"], self.points)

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
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        await ext_settings.set("enabled", True if enabled else False)
        await ctx.send("Reputation features enabled." if enabled else "Reputation features disabled.", ephemeral=True)

    # /reputation set

    @reputation.group(name="set")
    async def reputation_set(self, ctx):
        if not ctx.invoked_subcommand:
            await ctx.send("Invalid subcommand!", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reputation_set.command(name="announcements")
    async def reputation_set_announcements(self, ctx, enabled: bool):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        await ext_settings.set("announcements", True if enabled else False)
        await ctx.send("Reputation announcements enabled." if enabled else "Reputation announcements disabled.", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reputation_set.command(name="channel")
    async def reputation_set_channel(self, ctx, channel: discord.TextChannel):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        await ext_settings.set("announcements_channel_id", channel.id)
        await ctx.send(f"Reputation announcements channel set to {channel.mention}.", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reputation_set.command(name="verbose")
    async def reputation_set_verbose(self, ctx, enabled: bool):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        await ext_settings.set("verbose_messages", True if enabled else False)
        await ctx.send("Verbose reputation messages enabled." if enabled else "Verbose reputation messages disabled.", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reputation_set.command(name="verbose_channel")
    async def reputation_set_verbose_channel(self, ctx, channel: discord.TextChannel):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        await ext_settings.set("verbose_messages_channel_id", channel.id)
        await ctx.send(f"Verbose reputation messages channel set to {channel.mention}.", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reputation_set.command(name="max_message_age")
    async def reputation_set_max_message_age(self, ctx, minutes: int):
        if minutes > 10080:
            await ctx.send(f"Max message age must be 10,080 minutes (1 week) or fewer.", ephemeral=True)
        else:
            ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
            await ext_settings.set("max_message_age_minutes", minutes)
            await ctx.send(f"Set max message age to {minutes} minutes.", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reputation_set.command(name="max_message_rep")
    async def reputation_set_max_message_rep(self, ctx, points: int):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        await ext_settings.set("max_message_reputation_per_reacter", points)
        await ctx.send(f"Set max message reputation per reacter to {points} points.", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reputation_set.command(name="first_time_message")
    async def reputation_set_first_time_message(self, ctx, enabled: bool):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        await ext_settings.set("first_time_reacter_message", True if enabled else False)
        await ctx.send("First time messages to reacters enabled." if enabled else "First time messages to reacters disabled.", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reputation_set.command(name="curve")
    async def reputation_set_curve(self, ctx, type: Literal["manual", "arcane", "disgaea", "linear", "mee6"]):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        await ext_settings.set("curve_type", type)
        if type == "manual":
            await ctx.send(f"Set reputation curve type to manual. To define the required points for levels, use `/reputation set levels`.", ephemeral=True)
        else:
            auto_levels = []
            # Hardcode support up to level 100 for now
            max_level = 100
            # Formulas are mostly from https://engau.ge/formulas
            if type == "arcane":
                for i in range(1, max_level + 1):
                    auto_levels.append(int(sum(100 * (x - 1) + 75 for x in range(1, i+1))))
            elif type == "disgaea":
                for i in range(1, max_level + 1):
                    auto_levels.append(int(sum(100 * 0.04 * (x - 1)**3 + 0.8 * (x - 1)**2 + 2 * (x - 1) + 0.5 for x in range(1, i+1))))
            elif type == "linear":
                for i in range(1, max_level + 1):
                    auto_levels.append(int(sum(100 + 20 * (x - 1) for x in range(1, i+1))))
            elif type == "mee6":
                for i in range(1, max_level + 1):
                    auto_levels.append(int(sum(5 * (x - 1)**2 + 50 * (x - 1) + 100 for x in range(1, i+1))))
            await ext_settings.set("levels", Jsonb(auto_levels))
            await ctx.send(f"Set reputation curve type to {type}. You may want to recalculate roles.", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reputation_set.command(name="levels")
    async def reputation_set_levels(self, ctx, points: str):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        settings = ext_settings.settings
        curve_type = settings["curve_type"]
        if curve_type == "manual":
            points_list = [int(value.strip()) for value in points.split(",")]
            points_list.sort()
            await ext_settings.set("levels", Jsonb(points_list))
            await ctx.send(f"Set required points for levels to to {points}. You may want to recalculate roles.", ephemeral=True)
        else:
            await ctx.send(f"Curve type {curve_type} does not allow manual levels. Use `/reputation set curve manual` to enable manually configured levels.", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reputation_set.command(name="stack")
    async def reputation_set_stack(self, ctx, enabled: bool):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        await ext_settings.set("stack", True if enabled else False)
        await ctx.send("Role stacking enabled." if enabled else "Role stacking disabled.", ephemeral=True)

    # /reputation role add|remove|set

    @reputation.group(name="role")
    async def reputation_role(self, ctx):
        if not ctx.invoked_subcommand:
            await ctx.send("Invalid subcommand!", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reputation_role.command(name="add")
    async def reputation_role_add(self, ctx, role: discord.Role, level: int):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        settings = ext_settings.settings
        roles = settings["roles"]
        if str(role.id) not in roles:
            roles[str(role.id)] = level
            await ext_settings.set("roles", Jsonb(roles))
            await ctx.send(f"Added role {role.name} to be assigned at level {level}.", ephemeral=True)
        else:
            await ctx.send(f"Role {role.name} is already configured to be assigned at level {roles[str(role.id)]}. Use `/role set` if you want to change this.", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reputation_role.command(name="remove")
    async def reputation_role_remove(self, ctx, role: discord.Role):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        settings = ext_settings.settings
        roles = settings["roles"]
        if str(role.id) in roles:
            del roles[str(role.id)]
            await ext_settings.set("roles", Jsonb(roles))
            await ctx.send(f"Removed role {role.name}. It will no longer be assigned at any level.", ephemeral=True)
        else:
            await ctx.send(f"Role {role.name} was not found.", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reputation_role.command(name="set")
    async def reputation_role_set(self, ctx, role: discord.Role, level: int):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        settings = ext_settings.settings
        roles = settings["roles"]
        if str(role.id) in roles:
            if roles[str(role.id)] == level:
                await ctx.send(f"Role {role.name} is already configured to be assigned at level {roles[str(role.id)]}.", ephemeral=True)
            else:
                roles[str(role.id)] = level
                await ext_settings.set("roles", Jsonb(roles))
                await ctx.send(f"Configured role {role.name} to be assigned at level {level}.", ephemeral=True)
        else:
            await ctx.send(f"Role {role.name} was not found.", ephemeral=True)

    # /reputation recalculate

    @commands.has_guild_permissions(administrator=True)
    @reputation.command(name="recalculate")
    async def reputation_recalculate(self, ctx):
        # For each member of a guild, get rep points and assign correct roles
        await ctx.send(f"Recalculating roles based on current level configuration.", ephemeral=True)

    # /reputation reaction add|remove|set

    @reputation.group(name="reaction")
    async def reputation_reaction(self, ctx):
        if not ctx.invoked_subcommand:
            await ctx.send("Invalid subcommand!", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reputation_reaction.command(name="add")
    async def reputation_reaction_add(self, ctx, reaction: str, points: int = 1):
        if emoji.is_emoji(reaction):
            ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
            settings = ext_settings.settings
            reactions = settings["reactions"]
            if reaction not in reactions:
                reactions[reaction] = points
                await ext_settings.set("reactions", Jsonb(reactions))  # ensure_ascii?
                await ctx.send(f"Added reaction {reaction} to be worth {points} point(s).", ephemeral=True)
            else:
                await ctx.send(f"Reaction {reaction} is already configured to be worth {reactions[reaction]} point(s). Use `/reaction set` if you want to change this.", ephemeral=True)
        else:
            await ctx.send("Invalid emoji.", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reputation_reaction.command(name="remove")
    async def reputation_reaction_remove(self, ctx, reaction: str):
        if emoji.is_emoji(reaction):
            ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
            settings = ext_settings.settings
            reactions = settings["reactions"]
            if reaction in reactions:
                del reactions[reaction]
                await ext_settings.set("reactions", Jsonb(reactions))
                await ctx.send(f"Removed reaction {reaction}.", ephemeral=True)
            else:
                await ctx.send(f"Reaction {reaction} was not found.", ephemeral=True)
        else:
            await ctx.send("Invalid emoji.", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reputation_reaction.command(name="set")
    async def reputation_reaction_set(self, ctx, reaction: str, points: int):
        if emoji.is_emoji(reaction):
            ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
            settings = ext_settings.settings
            reactions = settings["reactions"]
            if reaction in reactions:
                if reactions[reaction] == points:
                    await ctx.send(f"Reaction {reaction} is already configured to be worth {reactions[reaction]} point(s).", ephemeral=True)
                else:
                    reactions[reaction] = points
                    await ext_settings.set("reactions", Jsonb(reactions))
                    await ctx.send(f"Configured reaction {reaction} to be worth {points} point(s).", ephemeral=True)
            else:
                await ctx.send(f"Reaction {reaction} is already configured to be worth {reactions[reaction]} point(s). Use `/reaction set` if you want to change this.", ephemeral=True)
        else:
            await ctx.send("Invalid emoji.", ephemeral=True)

    # /reputation reaction_channels add|remove

    @reputation.group(name="reaction_channels")
    async def reputation_reaction_channels(self, ctx):
        if not ctx.invoked_subcommand:
            await ctx.send("Invalid subcommand!", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reputation_reaction_channels.command(name="add")
    async def reputation_reaction_channels_add(self, ctx, channel: discord.TextChannel):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        settings = ext_settings.settings
        reaction_channels = settings["reaction_channels"]
        if channel.id not in reaction_channels:
            reaction_channels.append(channel.id)
            await ext_settings.set("reaction_channels", Jsonb(reaction_channels))
            await ctx.send(f"Added channel {channel.name} as a reaction channel.", ephemeral=True)
        else:
            await ctx.send(f"Channel {channel.name} is already configured as a reaction channel.", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reputation_reaction_channels.command(name="remove")
    async def reputation_reaction_channels_remove(self, ctx, channel: discord.TextChannel):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        settings = ext_settings.settings
        reaction_channels = settings["reaction_channels"]
        if channel.id in reaction_channels:
            reaction_channels.remove(channel.id)
            await ext_settings.set("reaction_channels", Jsonb(reaction_channels))
            await ctx.send(f"Removed channel {channel.name} as a reaction channel.", ephemeral=True)
        else:
            await ctx.send(f"Channel {channel.name} is not configured as a reaction channel.", ephemeral=True)

    # /reputation points

    @commands.has_guild_permissions(administrator=True)
    @reputation.command(name="points")
    async def reputation_points(self, ctx, member: discord.Member, points: int):
        await ctx.send(f"Not implemented yet.", ephemeral=True)
        
    # /reputation view me|member (can be used by non-admins!)

    @reputation.group(name="view")
    async def reputation_view(self, ctx):
        if not ctx.invoked_subcommand:
            await ctx.send("Invalid subcommand!", ephemeral=True)

    @reputation_view.command(name="me")
    async def reputation_view_me(self, ctx):
        await ctx.send(f"Not implemented yet.", ephemeral=True)

    @reputation_view.command(name="member")
    async def reputation_view_member(self, ctx, member: discord.Member):
        if member.id == ctx.author.id:
            await ctx.send("Use `/reputation view me` to view your own reputation points!", ephemeral=True)
        else:
            await ctx.send(f"Not implemented yet.", ephemeral=True)

    @reputation_view.command(name="top")
    async def reputation_view_top(self, ctx, top: int = 10):
        if top > 25 or top < 1:
            await ctx.send("You can view anywhere from the top 1 to the top 25 members.", ephemeral=True)
        else:
            await ctx.send(f"Not implemented yet.", ephemeral=True)
#             top_members = await self.bot.guild_settings[ctx.guild.id].get_reputation_leaders(top)
#             # guild = self.bot.get_guild(ctx.guild.id)
#             top_embed = discord.Embed(
#                 title=f"Top {len(top_members)} reputation earners in {ctx.guild.name}",
#                 # description=f"These are the top {len(top_members)} reputation earnings in {ctx.guild.name}.",
#                 color=discord.Color.blurple()
#             )
#             if ctx.guild.icon:
#                 top_embed.set_thumbnail(url=ctx.guild.icon.url)
#             levels = json.loads(self.bot.guild_settings[ctx.guild.id].settings["reputation"]["levels"])
#             embed_values = []
#             for i, top_member in enumerate(top_members):
#                 member = ctx.guild.get_member(top_member["member_id"])
#                 level = bisect.bisect(levels, top_member["points"])
#                 embed_values.append(f"{i + 1}. {member.mention} - {top_member['points']} points (Level {level})")
#             top_embed.add_field(
#                 name=f"Standings",
#                 value="\n".join(embed_values),
#                 inline=False
#             )
#             await ctx.send(embed=top_embed)

    # /reputation settings

    @reputation.group(name="settings")
    async def reputation_settings(self, ctx):
        if not ctx.invoked_subcommand:
            await ctx.send("Invalid subcommand!", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reputation_settings.command(name="show")
    async def reputation_settings_show(self, ctx):
        settings = self.bot.guild_settings[ctx.guild.id][self.name].settings
        settings_dict = {k: settings[k] for k in settings.keys()}
        del settings_dict["guild_id"]  # No need to show guild ID
        settings_json = json.dumps(settings_dict, indent=4, ensure_ascii=False)
        settings_io = io.BytesIO(settings_json.encode())
        settings_file = discord.File(settings_io, filename="reputation_settings.json")
        await ctx.send(file=settings_file, ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @reputation_settings.command(name="import")
    async def reputation_settings_import(self, ctx, json: str):
        await ctx.send(f"Not implemented yet.", ephemeral=True)


async def setup(bot):
    await bot.add_cog(Reputation(bot))


class ReputationUser():
    def __init__(self, db: psycopg.AsyncConnection, settings: dict, member: discord.Member, guild: discord.Guild):
        self.db = db
        self.settings = settings
        self.member = member
        self.guild = guild
        self.db_points = None
        self.points_received = None
        # self.points_given = None
        self.level = None
        self.reputation_roles = []

    async def async_init(self):
        """
        Always called after creating instance of this class. Populates current points, level, and
        roles (via recalculate_roles). Also creates objects to help interfacing with the
        reputation_points and reputation_reaction_history database tables (db_points and
        db_reaction_history, respectively).
        """
        self.db_points = DbReputationPoints(self.db, self.member.id, self.guild.id)
        await self.db_points.create()
        points_row = await self.db_points.read()
        self.points_received = points_row["points_received"] if points_row else None
        # self.points_given = points_row["points_given"]
        # Set initial level based on points received
        self.level = self.get_level(points_row["points_received"]) if points_row else None
        await self.recalculate_roles()
        self.db_reaction_history = DbReputationReactionHistory(self.db)

    def get_level(self, points):
        return bisect.bisect(self.settings["levels"], points)

    async def recalculate_roles(self):
        # Set roles
        roles_by_level = {}
        for role_id, role_level in self.settings["roles"].items():
            if role_level not in roles_by_level:
                roles_by_level[role_level] = []
            roles_by_level[role_level].append(role_id)

        role_ids_from_level = [
            role_id for role_id, level
            in self.settings["roles"].items()
            if level >= self.level
        ]
        current_role_ids = [role.id for role in self.member.roles]
        for role_id in role_ids_from_level:
            if role_id not in current_role_ids:
                # To-do: send message here to announcements channel about gaining a role
                role_to_add = await self.guild.fetch_role(role_id)
                await self.member.add_roles(role_to_add)

    async def receive_reaction(self, message: discord.Message, emoji: str, reacter: discord.Member):
        if self.message_eligible(message, reacter):
            if self.db_points:
                points = self.settings["reactions"][emoji]
                await self.db_points.add("points_received", points)
                await self.db_reaction_history.create(
                    self.member.id,
                    reacter.id,
                    message.id,
                    self.guild.id,
                    emoji,
                    points
                )
                if self.settings["verbose_messages"]:
                    verbose_channel = await self.guild.fetch_channel(self.settings["verbose_channel_id"])
                    await verbose_channel.send(f"{emoji} {self.member.mention} just received {points} points from {reacter.mention} on {message.jump_url}!")
            else:
                logger.error("Error finding DbReputationPoints object")

    def message_eligible(self, message: discord.Message, reacter: discord.Member):
        message_age = datetime.now(tz=timezone.utc) - message.created_at
        max_age_minutes = self.settings["max_message_age_minutes"]
        # Message author did not add reaction themselves
        if message.author.id == reacter.id:
            logger.debug(f"Reaction by {reacter.id} to their own message does not grant reputation points")
            eligible = False
        # Message author is not a bot or system user
        elif message.author.bot or message.author.system:
            logger.debug(f"Reaction by {reacter.id} to a bot or system user does not grant reputation points")
            eligible = False
        # Message is less than max message age
        elif message_age.total_seconds() / 60 > max_age_minutes:
            logger.debug(f"Reaction to a message older than {max_age_minutes} minutes does not grant reputation points")
            eligible = False
        else:
            eligible = True
        # Reputation given would not exceed maximum reputation given per message per reacting user
        # To-do?
        return eligible


class DbReputationPoints():
    def __init__(self, db: psycopg.AsyncConnection, member_id: int, guild_id: int):
        self.db = db
        self.table = "reputation_points"
        # await self.recalculate()
        self.member_id = member_id
        self.guild_id = guild_id

    async def create(self):
        logger.debug(f"Creating reputation points record for member {self.member_id} if it doesn't already exist")
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                sql.SQL("INSERT INTO {} (member_id, guild_id) VALUES (%s, %s) ON CONFLICT (member_id) DO NOTHING").format(
                    sql.Identifier(self.table)
                ),
                (self.member_id, self.guild_id)
            )

    async def read(self) -> DictRow | None:
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                sql.SQL("SELECT * FROM {} WHERE member_id = %s and guild_id = %s").format(
                    sql.Identifier(self.table)
                ),
                (self.member_id, self.guild_id)
            )
            return await cur.fetchone()

    # Update

    async def add(self, points_type: str, points_to_add: int):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                sql.SQL("UPDATE {} SET {} = {} + %s WHERE member_id = %s and guild_id = %s").format(
                    sql.Identifier(self.table),
                    sql.Identifier(points_type),
                    sql.Identifier(points_type)
                ),
                (points_to_add, self.member_id, self.guild_id)
            )

    async def subtract(self, points_type: str, points_to_add: int):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                sql.SQL("UPDATE {} SET {} = {} - %s WHERE member_id = %s and guild_id = %s").format(
                    sql.Identifier(self.table),
                    sql.Identifier(points_type),
                    sql.Identifier(points_type)
                ),
                (points_to_add, self.member_id, self.guild_id)
            )


class DbReputationReactionHistory():
    def __init__(self, db: psycopg.AsyncConnection):
        self.db = db
        self.table = "reputation_reaction_history"

    async def create(self, author_id: int, reacter_id: int, message_id: int, guild_id: int, emoji: str, points: int):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                sql.SQL("INSERT INTO {} (author_id, reacter_id, message_id, guild_id, emoji, points, date) VALUES (%s, %s, %s, %s, %s, %s, %s)").format(
                    sql.Identifier(self.table)
                ),
                (author_id, reacter_id, message_id, guild_id, emoji, points, datetime.now(tz=timezone.utc))
            )

    async def read(self, author_id: int, reacter_id: int, message_id: int, guild_id: int, emoji: str) -> DictRow | None:
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                sql.SQL("SELECT * FROM {} WHERE author_id = %s AND reacter_id = %s AND message_id = %s AND guild_id = %s AND emoji = %s ORDER BY date DESC LIMIT 1").format(
                    sql.Identifier(self.table)
                ),
                (author_id, reacter_id, message_id, guild_id, emoji)
            )
            return await cur.fetchone()

    async def delete(self, author_id: int, reacter_id: int, message_id: int, guild_id: int, emoji: str):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                sql.SQL("DELETE FROM {} WHERE author_id = %s AND reacter_id = %s AND message_id = %s AND guild_id = %s AND emoji = %s").format(
                    sql.Identifier(self.table)
                ),
                (author_id, reacter_id, message_id, guild_id, emoji)
            )
