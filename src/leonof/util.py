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
                    # {
                    #     "name": "reputation"
                    #     "cog": "leonof.cogs.reputation",
                    #     "settings_table": "reputation_settings"
                    # }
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
        async with self.db.cursor() as cur:
            logger.debug(f"Creating guild record for guild {self.guild.id} if it doesn't already exist")
            await cur.execute(
                "INSERT INTO guilds (guild_id, name, install_date) VALUES (%s, %s, %s) ON CONFLICT (guild_id) DO NOTHING",
                (self.guild.id, self.guild.name, datetime.now(tz=timezone.utc))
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
        async with self.db.cursor() as cur:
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
        async with self.db.cursor() as cur:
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
            async with self.db.cursor() as cur:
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


class ReputationReactionHistory():
    def __init__(self, db: psycopg.AsyncConnection):
        self.db = db
        self.table = "reputation_reaction_history"

    async def create(self, author_id: int, reacter_id: int, message_id: int, guild_id: int, emoji: str, points: int):
        async with self.db.cursor() as cur:
            await cur.execute(
                sql.SQL("INSERT INTO {} (author_id, reacter_id, message_id, guild_id, emoji, points, date) VALUES (%s, %s, %s, %s, %s, %s, %s)").format(
                    sql.Identifier(self.table)
                ),
                (author_id, reacter_id, message_id, guild_id, emoji, points, datetime.now(tz=timezone.utc))
            )

    async def read(self, author_id: int, reacter_id: int, message_id: int, guild_id: int, emoji: str):
        async with self.db.cursor() as cur:
            await cur.execute(
                sql.SQL("SELECT * FROM {} WHERE author_id = %s AND reacter_id = %s AND message_id = %s AND guild_id = %s AND emoji = %s ORDER BY date DESC LIMIT 1").format(
                    sql.Identifier(self.table)
                ),
                (author_id, reacter_id, message_id, guild_id, emoji)
            )
            return await cur.fetchone()

    async def delete(self, author_id: int, reacter_id: int, message_id: int, guild_id: int, emoji: str):
        async with self.db.cursor() as cur:
            await cur.execute(
                sql.SQL("DELETE FROM {} WHERE author_id = %s AND reacter_id = %s AND message_id = %s AND guild_id = %s AND emoji = %s").format(
                    sql.Identifier(self.table)
                ),
                (author_id, reacter_id, message_id, guild_id, emoji)
            )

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
            await self.reaction_history.create(self.member.id, reacter_id: int, message_id: int, guild_id: int, emoji: str, points: int)
        logger.debug(f"Message {message.id} not eligible")

    def message_eligible(self, message: discord.Message, reacter: discord.Member):
        eligible = True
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
        # Reputation given would not exceed maximum reputation given per message per reacting user
        # To-do?
        return eligible



class ReputationPoints():
    def __init__(self, db: psycopg.AsyncConnection):
        self.db = db
        self.table = "reputation_points"

    async def init_member(self, member_id: int, guild_id: int):
        logger.debug(f"Creating reputation points record for member {member_id} if it doesn't already exist")
        async with self.db.cursor() as cur:
            await cur.execute(
                sql.SQL("INSERT INTO {} (member_id, guild_id) VALUES (%s, %s) ON CONFLICT (member_id) DO NOTHING").format(
                    sql.Identifier(self.table)
                ),
                (member_id, guild_id)
            )

    async def get_member(self, member_id: int, guild_id: int):
        async with self.db.cursor() as cur:
            await cur.execute(
                sql.SQL("SELECT * FROM {} WHERE member_id = %s and guild_id = %s").format(
                    sql.Identifier(self.table)
                ),
                (member_id, guild_id)
            )
            return await cur.fetchone()

    async def add(self, member_id: int, guild_id: int, points_type: str, points_to_add: int):
        async with self.db.cursor() as cur:
            await cur.execute(
                sql.SQL("UPDATE {} SET {} = {} + %s WHERE member_id = %s and guild_id = %s").format(
                    sql.Identifier(self.table),
                    sql.Identifier(points_type),
                    sql.Identifier(points_type)
                ),
                (points_to_add, member_id, guild_id)
            )

    async def subtract(self, member_id: int, guild_id: int, points_type: str, points_to_add: int):
        async with self.db.cursor() as cur:
            await cur.execute(
                sql.SQL("UPDATE {} SET {} = {} - %s WHERE member_id = %s and guild_id = %s").format(
                    sql.Identifier(self.table),
                    sql.Identifier(points_type),
                    sql.Identifier(points_type)
                ),
                (points_to_add, member_id, guild_id)
            )

# class LeonofUserReputation():
 
#     async def get_reaction_history(self, author_id: int, reacter_id: int, message_id: int, emoji: str):
#         async with self.db.execute("SELECT * FROM reputation_reaction_history WHERE author_id = ? AND reacter_id = ? AND message_id = ? AND guild_id = ? AND emoji = ? ORDER BY date DESC LIMIT 1", (author_id, reacter_id, message_id, self.member.guild.id, emoji)) as cur:
#             row = await cur.fetchone()
#             logger.debug(row)
#             return row
# 
#     async def delete_reaction_history(self, author_id: int, reacter_id: int, message_id: int, emoji: str, points: int):
#         await self.db.execute("DELETE FROM reputation_reaction_history WHERE author_id = ? AND reacter_id = ? AND message_id = ? AND guild_id = ? AND emoji = ?", (author_id, reacter_id, message_id, self.member.guild.id, emoji))
#         await self.db.commit()
# 
#     async def delete_author_reaction_history(self, author_id: int):
#         await self.db.execute("DELETE FROM reputation_reaction_history WHERE author_id = ? AND guild_id = ?", (author_id, self.member.guild.id))
#         await self.db.commit()
