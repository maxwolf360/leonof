import discord
import io
import json
import psycopg

from discord.ext import commands
from leonof.util import LeonofError, LeonofGuildMember, logger
from psycopg import sql
from psycopg.rows import DictRow, dict_row


class Welcome(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.name = "welcome"

    # Listeners

    @commands.Cog.listener()
    async def on_member_join(self, member):
        guild_id = member.guild.id
        settings = self.bot.guild_settings[guild_id][self.name].settings
        if settings["enabled"] == 1:
            # Make sure we have a guild member record for the author
            leonof_guild_member = LeonofGuildMember(
                db=self.bot.db,
                member=member,
                guild=member.guild
            )
            leonof_guild_member.async_init()
            channel = self.bot.get_channel(settings["channel_id"])
            if not channel:
                channel = await self.bot.fetch_channel(settings["channel_id"])
            if channel:
                # To-do: custom welcome messages!
                message = await channel.send(f"Welcome {member.mention} to **{member.guild.name}**!")
                if settings["prune"] == 1:
                    welcome_messages = WelcomeMessages(db=self.bot.db)
                    await welcome_messages.create(
                        message_id=message.id,
                        member_id=member.id,
                        guild_id=guild_id,
                        channel_id=channel.id
                    )
            else:
                logger.warning(f"Couldn't find welcome channel ID for guild {guild_id}")
        else:
            logger.debug(f"Welcome messages are disabled for guild {guild_id}")

    @commands.Cog.listener()
    async def on_raw_member_remove(self, payload):
        guild_id = payload.guild_id
        settings = self.bot.guild_settings[guild_id][self.name].settings
        if settings["enabled"] == 1 and settings["prune"] == 1:
            guild = self.bot.get_guild(guild_id)
            if not guild:
                guild = await self.bot.fetch_guild(guild_id)
            # Make sure we have a guild member record for the author
            leonof_guild_member = LeonofGuildMember(
                db=self.bot.db,
                member=payload.user,
                guild=guild
            )
            leonof_guild_member.async_init()
            messages = WelcomeMessages(db=self.bot.db)
            message_record = await messages.read(
                member_id=payload.user.id,
                guild_id=guild_id
            )
            if message_record:
                logger.debug(f"Deleting welcome message {message_record['id']} since member left guild {guild_id}")
                # Get channel and message, then delete
                channel = guild.get_channel(message_record["channel_id"])
                if not channel:
                    channel = await guild.fetch_channel(message_record["channel_id"])
                message = channel.get_message(message_record["message_id"])
                if not message:
                    message = await channel.fetch_message(message_record["message_id"])
                await messages.delete(
                    member_id=payload.user.id,
                    guild_id=guild_id
                )
            else:
                logger.debug(f"Couldn't find welcome message to remove for member {payload.user.id} and guild {guild_id}")
        else:
            logger.debug(f"Welcome extension or pruning is disabled for guild {guild_id}")

    # Commands

    @commands.hybrid_group(
        name="welcome",
        with_app_command=True,
        description="Configures welcome messages"
    )
    async def welcome(self, ctx):
        if not ctx.invoked_subcommand:
            await ctx.send("Invalid subcommand!", ephemeral=True)

    # /welcome enabled

    @commands.has_guild_permissions(administrator=True)
    @welcome.command(name="enabled")
    async def welcome_enabled(self, ctx, enabled: bool):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        await ext_settings.set("enabled", True if enabled else False)
        await ctx.send("Welcome messages enabled." if enabled else "Welcome messages disabled.", ephemeral=True)

    # /welcome set

    @welcome.group(name="set")
    async def welcome_set(self, ctx):
        if not ctx.invoked_subcommand:
            await ctx.send("Invalid subcommand!", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @welcome_set.command(name="channel")
    async def welcome_set_channel(self, ctx, channel: discord.TextChannel):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        await ext_settings.set("channel_id", channel.id)
        await ctx.send(f"Welcome channel set to {channel.mention}.", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @welcome_set.command(name="pruning")
    async def welcome_set_pruning(self, ctx, enabled: bool):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        await ext_settings.set("prune", True if enabled else False)
        await ctx.send("Pruning of welcome messages enabled." if enabled else "Pruning of welcome messages disabled.", ephemeral=True)

    # /welcome settings

    @welcome.group(name="settings")
    async def welcome_settings(self, ctx):
        if not ctx.invoked_subcommand:
            await ctx.send("Invalid subcommand!", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @welcome_settings.command(name="show")
    async def welcome_settings_show(self, ctx):
        settings = self.bot.guild_settings[ctx.guild.id][self.name].settings
        settings_dict = {k: settings[k] for k in settings.keys()}
        del settings_dict["guild_id"]  # No need to show guild ID
        settings_json = json.dumps(settings_dict, indent=4)
        settings_io = io.BytesIO(settings_json.encode())
        settings_file = discord.File(settings_io, filename="welcome_settings.json")
        await ctx.send(file=settings_file, ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @welcome_settings.command(name="import")
    async def welcome_settings_import(self, ctx, json: str):
        await ctx.send(f"Not implemented yet.", ephemeral=True)


async def setup(bot):
    await bot.add_cog(Welcome(bot))


# Utility classes

class WelcomeMessages():
    """
    Database class for welcome messages table.
    """
    def __init__(self, db: psycopg.AsyncConnection):
        self.db = db
        self.table = "welcome_messages"

    async def create(self, message_id: int, member_id: int, guild_id: int, channel_id: int):
        logger.debug(f"Creating welcome message {message_id} in guild {guild_id} for member {member_id}")
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                sql.SQL("INSERT INTO {} (welcome_message_id, member_id, guild_id, channel_id) VALUES (%s, %s, %s, %s)").format(
                    sql.Identifier(self.table)
                ),
                (message_id, member_id, guild_id, channel_id)
            )

    async def read(self, member_id: int, guild_id: int) -> DictRow | None:
        logger.debug(f"Reading welcome message for member {member_id} in guild {guild_id}")
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                sql.SQL("SELECT * FROM {} WHERE member_id = %s and guild_id = %s").format(
                    sql.Identifier(self.table)
                ),
                (member_id, guild_id)
            )
            if cur.rowcount != 1:
                raise LeonofError(f"Found more or fewer than one welcome message")
            else:
                return await cur.fetchone()

    async def delete(self, member_id: int, guild_id: int):
        logger.debug(f"Deleting welcome message for member {member_id} in guild {guild_id}")
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                sql.SQL("DELETE FROM {} WHERE member_id = %s and guild_id = %s").format(
                    sql.Identifier(self.table)
                ),
                (member_id, guild_id)
            )
