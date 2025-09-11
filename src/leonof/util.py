import argparse
import bisect
import discord
import json
import logging
import os
import psycopg
import sys
import tomllib

from collections.abc import Iterator
from datetime import datetime, timezone
from discord.utils import setup_logging
from logging import handlers
from pathlib import Path
from psycopg import sql
from psycopg.rows import DictRow, dict_row
from tomllib import TOMLDecodeError


class LeonofException(Exception):
    pass


class Logger():
    def __init__(self) -> None:
        self.logger = logging.getLogger(__name__)
        stream_handler = logging.StreamHandler()
        setup_logging(handler=stream_handler)
        # self.logger.addHandler(stream_handler)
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
                "extensions": [
                    {
                        "name": "ping",
                        "cog": "leonof.cogs.ping",
                        "settings_table": None
                    },
                    {
                        "name": "welcome",
                        "cog": "leonof.cogs.welcome",
                        "settings_table": "welcome_settings"
                    },
                    {
                        "name": "reputation",
                        "cog": "leonof.cogs.reputation",
                        "settings_table": "reputation_settings"
                    },
                    {
                        "name": "catalog",
                        "cog": "leonof.cogs.catalog",
                        "settings_table": "catalog_settings"
                    },
                    {
                        "name": "games",
                        "cog": "leonof.cogs.games",
                        "settings_table": "games_settings"
                    }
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


class LeonofGuild():
    def __init__(self, db: psycopg.AsyncConnection, guild: discord.Guild) -> None:
        self.db = db
        self.guild = guild

    async def async_init(self):
        """
        Create a new guild record if it doesn't exist yet.
        """
        async with self.db.cursor(row_factory=dict_row) as cur:
            logger.debug(f"Creating guild record for guild {self.guild.id} if it doesn't already exist")
            res = await cur.execute(
                "INSERT INTO guilds (guild_id, name, install_date) VALUES (%s, %s, %s) ON CONFLICT (guild_id) DO NOTHING",
                (self.guild.id, self.guild.name, datetime.now(tz=timezone.utc))
            )


class LeonofGuildMember():
    def __init__(self, db: psycopg.AsyncConnection, member: discord.Member, guild: discord.Guild) -> None:
        self.db = db
        self.member = member
        self.guild = guild

    async def async_init(self):
        """
        Create a new member record if it doesn't exist yet.
        """
        async with self.db.cursor(row_factory=dict_row) as cur:
            logger.debug(f"Creating member record for member {self.member.id} and guild {self.guild.id} if it doesn't already exist")
            res = await cur.execute(
                "INSERT INTO guild_members (member_id, guild_id, global_name) VALUES (%s, %s, %s) ON CONFLICT (member_id, guild_id) DO NOTHING",
                (self.member.id, self.guild.id, self.member.global_name)
            )


class LeonofExtensionSettings():
    def __init__(self, db: psycopg.AsyncConnection, guild: discord.Guild, extension: dict) -> None:
        self.db = db
        self.guild = guild
        self.extension = extension
        self.settings = {}

    async def async_init(self):
        """
        Create new extension settings record if it doesn't exist.
        """
        async with self.db.cursor(row_factory=dict_row) as cur:
            logger.debug(f"Loading or initializing settings for extension {self.extension['name']} for guild {self.guild.id}")
            if self.extension["settings_table"]:
                logger.debug(f"Creating {self.extension['settings_table']} record for extension {self.extension['name']} if it doesn't already exist")
                await cur.execute(
                    sql.SQL("INSERT INTO {} (guild_id) VALUES (%s) ON CONFLICT (guild_id) DO NOTHING").format(
                        sql.Identifier(self.extension["settings_table"])
                    ),
                    (self.guild.id,)
                )
                await self.reload()

    async def reload(self):
        async with self.db.cursor(row_factory=dict_row) as cur:
            if self.extension["settings_table"]:
                await cur.execute(
                    sql.SQL("SELECT * FROM {} WHERE guild_id = %s").format(
                        sql.Identifier(self.extension["settings_table"])
                    ),
                    (self.guild.id,)
                )
                if cur.rowcount != 1:
                    logger.error(f"Could not find {self.extension['settings_table']} record for guild {self.guild.id}")
                else:
                    self.settings = await cur.fetchone()

    async def set(self, setting: str, value: int|str|bool):
        """
        Sets a setting value and reloads settings for the extension.
        """
        if self.extension["settings_table"]:
            logger.debug(f"Setting {self.extension['name']} extension setting {setting} in table {self.extension['settings_table']} to {value} for guild {self.guild.id}")
            async with self.db.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    sql.SQL("UPDATE {} SET {} = %s WHERE guild_id = %s").format(
                        sql.Identifier(self.extension["settings_table"]),
                        sql.Identifier(setting)
                    ),
                    (value, self.guild.id)
                )
            logger.debug(f"Reloading {self.extension['settings_table']} record for guild {self.guild.id}")
            await self.reload()
        else:
            logger.warn(f"There is no settings table for extension {self.extension['name']}")


class LeonofError(Exception):
    pass

def make_ordinal(number: int):
    if 11 <= (number % 100) <= 13:
        suffix = "th"
    else:
        suffix = ["th", "st", "nd", "rd", "th"][min(number % 10, 4)]
    return f"{number}{suffix}"
