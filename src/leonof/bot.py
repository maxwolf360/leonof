import discord
import psycopg

from discord.ext import commands
from pathlib import Path
from leonof.messages import message_view
from leonof.util import LeonofExtensionSettings, LeonofGuild, logger


class LeonofBot(commands.Bot):
    def __init__(
        self,
        *args,
        initial_extensions: dict,
        db: psycopg.AsyncConnection,
        media_dir: Path,
        **kwargs
    ):
        logger.info("Instantiating new Leonof Bot 🫸🔴🫷")
        super().__init__(*args, **kwargs)
        self.db = db
        self.media_dir = media_dir
        self.initial_extensions = initial_extensions

    async def setup_hook(self) -> None:
        for extension in self.initial_extensions:
            logger.debug(f"Loading cog {extension['cog']} for extention {extension['name']}")
            await self.load_extension(extension["cog"])

        # Only load settings for guilds as we encounter them now (they join, become available,
        # etc.). This is just a dict to hold settings for each guild as they're loaded into memory.
        self.guild_settings = {}

    async def on_ready(self):
        logger.info(f"Logged on as {self.user}")

    async def load_guild_settings(self, guild):
        if guild.id in self.guild_settings:
            return
        logger.debug(f"Loading all extension settings for guild {guild.id}")
        settings = {}
        for extension in self.initial_extensions:
            entry = LeonofExtensionSettings(self.db, guild, extension)
            await entry.async_init()
            settings[extension["name"]] = entry
        self.guild_settings.setdefault(guild.id, settings)

    async def on_guild_join(self, guild):
        logger.info(f"Guild {guild.id} joined")
        joined_guild = LeonofGuild(self.db, guild)
        await joined_guild.async_init()
        await self.load_guild_settings(guild)

    async def on_guild_available(self, guild):
        logger.info(f"Guild {guild.id} became available")
        available_guild = LeonofGuild(self.db, guild)
        await available_guild.async_init()
        await self.load_guild_settings(guild)

    async def on_message(self, message):
        moderation = self.get_cog("Moderation")
        if moderation is not None and await moderation.moderate(message):
            return
        self.dispatch("allowed_message", message)
        await super().on_message(message)

    async def on_raw_message_edit(self, payload):
        if payload.guild_id is None:
            return
        moderation = self.get_cog("Moderation")
        if moderation is not None and await moderation.moderate_edit(payload):
            return
        if payload.data.get("embeds"):
            if moderation is not None and await moderation.message_rejected(payload.guild_id, payload.message_id):
                return
            self.dispatch("allowed_message_embed", payload.message)

    async def on_raw_reaction_add(self, payload):
        moderation = self.get_cog("Moderation")
        if moderation is not None:
            if await moderation.moderate_reaction(payload):
                return
            moderation.forget_rejected_reaction(payload)
        self.dispatch("allowed_reaction_add", payload)

    async def on_raw_reaction_remove(self, payload):
        moderation = self.get_cog("Moderation")
        if moderation is None or not moderation.forget_rejected_reaction(payload):
            self.dispatch("allowed_reaction_remove", payload)

    async def on_command_error(self, ctx, error):
        if isinstance(error, commands.CommandNotFound):
            return
        logger.debug(f"Member {ctx.author.id} received a command error: {error}")
        await ctx.send(view=message_view(str(error)[:4000]), allowed_mentions=discord.AllowedMentions.none())
