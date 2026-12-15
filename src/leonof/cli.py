import asyncio
import discord
import json
import psycopg
import sys

from aiohttp import ClientError
from tempfile import TemporaryFile

from leonof.bot import LeonofBot
from leonof.media_migration import channel_media_items, migrate_media
from leonof.schema import SchemaError, lock_runtime, prepare_schema
from leonof.util import arg_handler, config_handler, logger


DATABASE_CHECK_INTERVAL = 30
DATABASE_CHECK_TIMEOUT = 10


async def monitor_database(db: psycopg.AsyncConnection) -> None:
    while True:
        await asyncio.sleep(DATABASE_CHECK_INTERVAL)
        query = asyncio.create_task(db.execute("SELECT 1"))
        try:
            done, _ = await asyncio.wait({query}, timeout=DATABASE_CHECK_TIMEOUT)
            if not done:
                raise TimeoutError
            query.result()
        except (psycopg.Error, TimeoutError) as error:
            logger.error(f"PostgreSQL connection check failed ({type(error).__name__}). Shutting down.")
            return
        finally:
            if not query.done():
                # Close the socket before cancellation so psycopg cannot wait on an unresponsive server.
                await db.close()
                query.cancel()
                await asyncio.gather(query, return_exceptions=True)


async def update_schema(connection_string: str) -> int:
    try:
        async with await psycopg.AsyncConnection.connect(conninfo=connection_string, autocommit=True) as db:
            await prepare_schema(db, manual=True)
    except SchemaError as error:
        logger.error(f"Could not update the database schema: {error}")
        return 1
    except (OSError, psycopg.Error) as error:
        logger.error(f"Could not update the database schema ({type(error).__name__}). "
                     "Check db_connection_string in [bot].")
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

    try:
        config = config_handler.load(args.config, require_token=args.command != "update-schema")
    except (ValueError, OSError) as error:
        reason = error.strerror if isinstance(error, OSError) else str(error)
        logger.error(f"Could not load config from {args.config}. {reason}")
        return 1

    if args.command == "update-schema":
        return await update_schema(config["db_connection_string"])

    try:
        connection = await psycopg.AsyncConnection.connect(
            conninfo=config["db_connection_string"], autocommit=True,
        )
    except (OSError, psycopg.Error) as error:
        logger.error(f"Could not connect to PostgreSQL ({type(error).__name__}). Check db_connection_string in [bot].")
        return 1

    async with connection as db:
        try:
            await lock_runtime(db, offline=args.command == "migrate-media")
            await prepare_schema(db)
        except SchemaError as error:
            logger.error(f"Could not prepare the database schema: {error}")
            return 1
        except (OSError, psycopg.Error) as error:
            logger.error(f"Could not prepare the database schema ({type(error).__name__}).")
            return 1

        media_dir = config["media_dir"]
        try:
            media_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            with TemporaryFile(dir=media_dir):
                pass
        except OSError as error:
            logger.error(f"Could not write to media_dir {media_dir}: {error.strerror or error}")
            return 1

        try:
            if args.command == "migrate-media":
                return await migrate_media(db, media_dir, config["token"])
            if await channel_media_items(db, limit=1):
                logger.error("Collectible media is still in Discord. Run `leonof migrate-media` before starting.")
                return 1
        except (discord.DiscordException, ClientError, OSError, psycopg.Error) as error:
            logger.error(f"Could not prepare collectible media ({type(error).__name__}): {error}")
            return 1

        # Always load the admin cog
        extensions = [*config["extensions"], {
            "name": "admin",
            "cog": "leonof.cogs.admin",
            "settings_table": None
        }]

        intents = discord.Intents.default()
        intents.members = True
        intents.message_content = True

        async with LeonofBot(
            command_prefix="$",  # Make customizable per guild later
            help_command=None,
            intents=intents,
            initial_extensions=extensions,
            db=db,
            media_dir=media_dir,
        ) as bot:
            bot_task = asyncio.create_task(bot.start(config["token"]))
            database_task = asyncio.create_task(monitor_database(db))
            try:
                done, _ = await asyncio.wait({bot_task, database_task}, return_when=asyncio.FIRST_COMPLETED)
                if database_task in done:
                    await database_task
                    return 1
                await bot_task
            finally:
                bot_task.cancel()
                database_task.cancel()
                await asyncio.gather(bot_task, database_task, return_exceptions=True)

    return 0


def run() -> int:
    return asyncio.run(main())
