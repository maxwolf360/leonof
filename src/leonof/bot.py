import aiosqlite
import discord

from discord.ext import commands
from leonof.util import logger, LeonofSettings


class LeonofBot(commands.Bot):
    def __init__(
        self,
        *args,
        initial_extensions: list[str],
        db: aiosqlite.Connection,
        config: dict,
        **kwargs
    ):
        logger.debug("Instantiating new Bot")
        super().__init__(*args, **kwargs)
        self.db = db
        self.initial_extensions = initial_extensions
        self.config = config

    async def setup_hook(self) -> None:
        for extension in self.initial_extensions:
            await self.load_extension(extension)

        # This is a comment from example code. Maybe remove it later.
        # This would also be a good place to connect to our database and
        # load anything that should be in memory prior to handling events.

        # Only load settings for guilds as we encounter them now (they join, become available,
        # etc.). This is just a dict to hold settings for each guild as they're loaded into memory.
        self.guild_settings = {}

    async def on_ready(self):
        logger.info(f"Logged on as {self.user}!")

    async def on_guild_join(self, guild):
        logger.info(f"Guild {guild.id} joined")
        if guild.id not in self.guild_settings:
            self.guild_settings[guild.id] = LeonofSettings(self.db, guild)
            await self.guild_settings[guild.id].async_init()
            await self.guild_settings[guild.id].load()

    async def on_guild_available(self, guild):
        logger.info(f"Guild {guild.id} became available")
        if guild.id not in self.guild_settings:
            self.guild_settings[guild.id] = LeonofSettings(self.db, guild)
            await self.guild_settings[guild.id].async_init()
            await self.guild_settings[guild.id].load()

    async def on_command_error(self, ctx, error):
        logger.debug(f"Member {ctx.author.id} in guild {ctx.guild.id} received a command error: {error}")
        await ctx.send(f"{error}")
