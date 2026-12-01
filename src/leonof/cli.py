import asyncio
import copy
import discord
import json
import psycopg
import sys

from leonof.bot import LeonofBot
from leonof.schema import SchemaError, lock_runtime, prepare_schema
from leonof.util import arg_handler, config_handler, logger


async def update_schema(connection_string: str) -> int:
    try:
        async with await psycopg.AsyncConnection.connect(conninfo=connection_string, autocommit=True) as db:
            await prepare_schema(db, manual=True)
    except (OSError, psycopg.Error, SchemaError) as error:
        logger.error(f"Could not update the database schema: {error}")
        return 1
    return 0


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

    if args.command == "update-schema":
        return await update_schema(config["bot"]["db_connection_string"])

    try:
        connection = await psycopg.AsyncConnection.connect(
            conninfo=config["bot"]["db_connection_string"], autocommit=True,
        )
    except psycopg.Error as error:
        logger.error(f"Could not connect to the database: {error}")
        return 1

    async with connection as db:
        try:
            await lock_runtime(db)
            await prepare_schema(db)
        except (OSError, psycopg.Error, SchemaError) as error:
            logger.error(f"Could not prepare the database schema: {error}")
            return 1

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

    return 0


def run() -> int:
    return asyncio.run(main())
