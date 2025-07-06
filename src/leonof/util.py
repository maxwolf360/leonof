import aiosqlite
import argparse
import discord
import logging
import os
import sys
import tomllib

from collections.abc import Iterator
from datetime import datetime, timezone
from discord.utils import setup_logging
from logging import handlers
from pathlib import Path
from tomllib import TOMLDecodeError


class LeonofException(Exception):
    pass


class Logger():
    def __init__(self) -> None:
        self.logger = logging.getLogger(__name__)
        stream_handler = logging.StreamHandler()
        setup_logging(handler=stream_handler)
        self.logger.addHandler(stream_handler)
        # May be overriden later if the -v argument is used
        self.logger.setLevel("INFO")


logger = Logger().logger


class ArgHandler:
    def __init__(self) -> None:
        self.parser = argparse.ArgumentParser(
            formatter_class=argparse.ArgumentDefaultsHelpFormatter
        )

    def parse(self, args: list) -> None:
        self.parser.add_argument(
            "-c", "--config",
            action="store",
            default=str(Path.home() / ".config" / "leonof.toml"),
            help="Set the path to the config file"
        )
        self.parser.add_argument(
            "-v", "--verbose",
            action="store_true",
            default=False,
            help="Enable verbose mode"
        )
        self.parsed_args = self.parser.parse_args(args)


arg_handler = ArgHandler()


class ConfigHandler:
    def __init__(self) -> None:
        # Defaults
        self.config = {
            "bot": {
                "database": "leonof.db",
                "extensions": [
                    "leonof.cogs.ping",
                    "leonof.cogs.welcome"
                ]
            },
        }

    def load(self, path: str) -> None:
        try:
            with open(path, "rb") as f:
                try:
                    config = tomllib.load(f)
                    for key in self.config:
                        self.config[key] = {**self.config[key], **config[key]}
                except TOMLDecodeError as e:
                    logger.error(f"Could not decode config file at {path}: {e}")
                    sys.exit(1)
        except FileNotFoundError as e:
            logger.error(f"Could not find config file at path {path}: {e}")
            sys.exit(1)


config_handler = ConfigHandler()


class LeonofSettings():
    """
    Settings for a guild stored in SQLite. This class should abstract things and not require SQL in
    other parts of the bot code. For each guild that the bot sees, it should create one instance of
    this class.
    """
    def __init__(self, db: aiosqlite.Connection, guild: discord.Guild) -> None:
        self.db = db
        self.guild = guild

    async def async_init(self):
        """
        Create a new guild record if one doesn't exist.
        """
        async with self.db.execute("SELECT EXISTS(SELECT 1 FROM guilds WHERE id = ?)", (self.guild.id,)) as cur:
            row = await cur.fetchone()
            if row[0] == 0:  # Does not exist (SELECT EXISTS returns 1 or 0)
                logger.info(f"Creating new record for guild {self.guild.id}")
                await cur.execute("INSERT INTO guilds(id, name, install_date) VALUES(?, ?, ?)", (self.guild.id, self.guild.name, datetime.now(timezone.utc).isoformat()))
                await self.db.commit()
            else:
                logger.debug(f"Record exists for guild {self.guild.id}, skipping creation")

    async def load(self):
        """
        Load settings for guild into memory. If no settings exist, set defaults.
        """
        async with self.db.execute("SELECT * FROM guild_settings WHERE guild_id = ?", (self.guild.id,)) as cur:
            row = await cur.fetchone()
            if not row:  # Does not exist
                logger.info(f"No settings found for guild {self.guild.id}, setting defaults and reloading")
                await self.set_defaults()
                await self.load()
            else:
                self.settings = row
                logger.debug(f"Loaded settings for guild {self.guild.id} into Row object: {str({k: row[k] for k in row.keys()})}")

    async def set_defaults(self):
        """
        Sets all settings to defaults.
        """
        default_settings = {
            "guild_id": self.guild.id,
            "welcome_enabled": 0,
            "welcome_channel_id": None,
            "welcome_prune": 0
        }
        await self.db.execute("INSERT INTO guild_settings VALUES(:guild_id, :welcome_enabled, :welcome_channel_id, :welcome_prune)", default_settings)
        await self.db.commit()

    async def set(self, setting: str, value: int|str):
        """
        Sets a setting value and reloads settings for a guild.
        """
        logger.debug(f"Setting {setting} to {value} for guild {self.guild.id}")
        await self.db.execute(f"UPDATE guild_settings SET {setting} = ? WHERE guild_id = ?", (value, self.guild.id))
        await self.db.commit()
        logger.debug(f"Reloading settings for guild {self.guild.id}")
        await self.load()
