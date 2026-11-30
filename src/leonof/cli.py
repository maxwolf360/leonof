import asyncio
import copy
import discord
import json
import psycopg
import sys

from discord.ext import commands
from leonof.bot import LeonofBot
from leonof.util import (
    LeonofException,
    logger,
    arg_handler,
    config_handler
)
from pathlib import Path
from psycopg.rows import dict_row


async def main(argv: list[str] = sys.argv) -> int:
    # Parse args
    arg_handler.parse(argv[1:])
    args = arg_handler.parsed_args

    if args.verbose:
        logger.info("Verbose mode enabled, setting log level to DEBUG")
        logger.setLevel("DEBUG")

    logger.debug(f"Got arguments: {json.dumps(vars(args))}")
    logger.debug(f"Loading config from {args.config}")

    # Load config
    config_handler.load(args.config)
    config = config_handler.config
    redacted_config = copy.deepcopy(config)
    redacted_config["bot"]["db_connection_string"] = "REDACTED"
    redacted_config["bot"]["token"] = "REDACTED"
    logger.debug(f"Got config: {json.dumps(redacted_config)}")

    # Start
    async with await psycopg.AsyncConnection.connect(
        conninfo=config["bot"]["db_connection_string"],
        autocommit=True
        # row_factory=dict_row
    ) as db:

        extensions = config["bot"]["extensions"]

        # Always load the admin cog
        extensions.append({ 
            "name": "admin",
            "cog": "leonof.cogs.admin",
            "settings_table": None
        })

        intents = discord.Intents.default()
        intents.members = True
        intents.message_content = True

        async with LeonofBot(
            command_prefix="$",  # Make customizable per guild later
            help_command=None,
            intents=intents,
            initial_extensions=extensions,
            db=db,
            config=config
        ) as bot:
            await bot.start(config["bot"]["token"])


def run():
    asyncio.run(main())
