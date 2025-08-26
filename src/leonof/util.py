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
            logger.debug(res)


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
                (self.guild.id, self.member.id, self.member.global_name)
            )
            logger.debug(res)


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




class ReputationUser():
    def __init__(self, db: psycopg.AsyncConnection, settings, member: discord.Member, guild_id: int):
        self.db = db
        self.settings = settings
        self.member = member
        self.guild_id = guild_id
        self.points_received = None
        self.points_given = None
        self.level = None
        self.roles = None

    async def async_init(self):
        self.db_points = ReputationPoints(self.db)
        self.reaction_history = ReputationReactionHistory(self.db)
        await self.db_points.init_member(self.member.id, self.guild_id)
        await self.recalculate()

    async def get_row(self):
        return await self.db_points.get_member(self.member.id, self.guild_id)

    async def recalculate(self):
        row = await self.db_points.get_member(self.member.id, self.guild_id)
        self.points_received = row["points_received"]
        self.points_given = row["points_given"]
        new_level = bisect.bisect(json.loads(self.settings["levels"]), self.points_received)
        await self.level_change(self.level, new_level)
        self.level = new_level

    async def level_change(self, old_level: int, new_level: int):
        if new_level != old_level:
            if self.settings["announcements"]:
                announcements_channel = self.settings["announcements_channel_id"]
                if new_level > old_level:
                    await announcements_channel.send(f"Congratluations {self.member.mention}! You've reached Level {new_level} 🎉.")
                elif new_level < old_level:
                    await announcements_channel.send(f"Sorry {self.member.mention}! You've gone from Level {old_level} to Level {new_level} 😔.")
        else:
            logger.debug(f"No level change for {self.member.id}")

    async def reaction_add(self, emoji: list, message: discord.Message, reacter: discord.Member):
        if self.message_eligible(message, reacter):
            if self.member.id == message.author.id:
                # Points being given to the author
                points_type = "points_received"
            else:
                # Points being given to the reacter
                points_type = "points_given"
            await self.db_points.add(self.member.id, self.guild_id, points_type, self.settings["reactions"][emoji])
            await self.reaction_history.create(self.member.id, reacter_id, message_id, guild_id, emoji, points)
        logger.debug(f"Message {message.id} not eligible")
