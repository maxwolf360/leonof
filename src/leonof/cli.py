import aiosqlite
import asyncio
import discord
import json
import sqlite3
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
    logger.debug(f"Got config: {json.dumps(config)}")

    # Start
    async with aiosqlite.connect(config["bot"]["database"]) as db:
        db.row_factory = sqlite3.Row

        extensions = []
        for extension in config["bot"]["extensions"]:
            extensions.append(extension)

        # Always load the admin cog
        extensions.append("leonof.cogs.admin")

        intents = discord.Intents.default()
        intents.members = True
        intents.message_content = True

        async with LeonofBot(
            command_prefix="$",  # Make customizable per guild later
            intents=intents,
            initial_extensions=extensions,
            db=db,
            config=config
        ) as bot:
            await bot.start(config["bot"]["token"])


def run():
    asyncio.run(main())
