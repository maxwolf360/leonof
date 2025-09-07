import discord
import io
import json
import psycopg

from datetime import datetime, timezone
from discord.ext import commands
from leonof.util import LeonofError, LeonofGuildMember, logger
from psycopg import sql
from psycopg.rows import DictRow, dict_row
from psycopg.types.json import Jsonb


class Games(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.name = "games"

    # Listeners

    # Commands

    @commands.hybrid_group(
        name="games",
        with_app_command=True,
        description="Configures games"
    )
    async def games(self, ctx):
        if not ctx.invoked_subcommand:
            await ctx.send("Invalid subcommand!", ephemeral=True)

    # /games enabled

    @commands.has_guild_permissions(administrator=True)
    @games.command(name="enabled")
    async def games_enabled(self, ctx, enabled: bool):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        await ext_settings.set("enabled", True if enabled else False)
        await ctx.send("Games enabled." if enabled else "Games disabled.", ephemeral=True)

    # /games set

    @games.group(name="set")
    async def games_set(self, ctx):
        if not ctx.invoked_subcommand:
            await ctx.send("Invalid subcommand!", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @games_set.command(name="lor_default_duration")
    async def games_set_lor_default_duration(self, ctx, duration: str):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        await ext_settings.set("lor_default_duration", duration)
        await ctx.send(f"Set left-or-right default duration to {duration}.", ephemeral=True)

    # /games lor_channels add|remove

    @games.group(name="lor_channels")
    async def games_lor_channels(self, ctx):
        if not ctx.invoked_subcommand:
            await ctx.send("Invalid subcommand!", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @games_lor_channels.command(name="add")
    async def games_lor_channels_add(self, ctx, channel: discord.TextChannel):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        settings = ext_settings.settings
        lor_channels = settings["lor_channels"]
        if channel.id not in lor_channels:
            lor_channels.append(channel.id)
            await ext_settings.set("lor_channels", Jsonb(lor_channels))
            await ctx.send(f"Added channel {channel.name} as a a left-or-right channel.", ephemeral=True)
        else:
            await ctx.send(f"Channel {channel.name} is already configured as a a left-or-right channel.", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @games_lor_channels.command(name="remove")
    async def games_lor_channels_remove(self, ctx, channel: discord.TextChannel):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        settings = ext_settings.settings
        lor_channels = settings["lor_channels"]
        if channel.id in lor_channels:
            lor_channels.remove(channel.id)
            await ext_settings.set("lor_channels", Jsonb(lor_channels))
            await ctx.send(f"Removed channel {channel.name} as a a left-or-right channel.", ephemeral=True)
        else:
            await ctx.send(f"Channel {channel.name} is not configured as a a left-or-right channel.", ephemeral=True)

    # /games settings

    @games.group(name="settings")
    async def games_settings(self, ctx):
        if not ctx.invoked_subcommand:
            await ctx.send("Invalid subcommand!", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @games_settings.command(name="show")
    async def games_settings_show(self, ctx):
        settings = self.bot.guild_settings[ctx.guild.id][self.name].settings
        settings_dict = {k: settings[k] for k in settings.keys()}
        del settings_dict["guild_id"]  # No need to show guild ID
        settings_json = json.dumps(settings_dict, indent=4)
        settings_io = io.BytesIO(settings_json.encode())
        settings_file = discord.File(settings_io, filename="games_settings.json")
        await ctx.send(file=settings_file, ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @games_settings.command(name="import")
    async def games_settings_import(self, ctx, json: str):
        await ctx.send(f"Not implemented yet.", ephemeral=True)

    # /games lor start|stop

    @games.group(name="lor")
    async def games_lor(self, ctx):
        if not ctx.invoked_subcommand:
            await ctx.send("Invalid subcommand!", ephemeral=True)

    @games_lor.command(name="start")
    async def games_lor_start(self, ctx, left_name: str, left_image: discord.Attachment, right_name: str, right_image: discord.Attachment, duration: str|None = None):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        settings = ext_settings.settings
        if not duration:
            duration = settings["lor_default_duration"]
        lor_view=discord.ui.LayoutView(
            
        )
        await ctx.send(content=f"Starting {left_name} vs. {right_name}! Pick your favorite by reacting.")


async def setup(bot):
    await bot.add_cog(Games(bot))


# Utility classes

class GamesMessages():
    """
    Database class for games messages table.
    """
    def __init__(self, db: psycopg.AsyncConnection):
        self.db = db
        self.table = "games_messages"

    async def create(self, message_id: int, member_id: int, guild_id: int, channel_id: int):
        logger.debug(f"Creating games message {message_id} in guild {guild_id} for member {member_id}")
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                sql.SQL("INSERT INTO {} (games_message_id, member_id, guild_id, channel_id, date) VALUES (%s, %s, %s, %s, %s)").format(
                    sql.Identifier(self.table)
                ),
                (message_id, member_id, guild_id, channel_id, datetime.now(tz=timezone.utc))
            )

    async def read(self, member_id: int, guild_id: int) -> DictRow | None:
        logger.debug(f"Reading most recent games message for member {member_id} in guild {guild_id}")
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                sql.SQL("SELECT * FROM {} WHERE member_id = %s and guild_id = %s ORDER BY date DESC LIMIT 1").format(
                    sql.Identifier(self.table)
                ),
                (member_id, guild_id)
            )
            return await cur.fetchone()

    async def delete(self, member_id: int, guild_id: int):
        logger.debug(f"Deleting games message for member {member_id} in guild {guild_id}")
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                sql.SQL("DELETE FROM {} WHERE member_id = %s and guild_id = %s").format(
                    sql.Identifier(self.table)
                ),
                (member_id, guild_id)
            )
