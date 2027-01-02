from importlib.resources import files

from leonof.util import logger


# The baseline also adopts databases created before schema versioning.
SCHEMA_UPDATES = {
    (1, 0): "schema.sql", (1, 1): "migrations/1.1.sql", (1, 2): "migrations/1.2.sql", (1, 3): "migrations/1.3.sql",
    (1, 4): "migrations/1.4.sql", (1, 5): "migrations/1.5.sql", (1, 6): "migrations/1.6.sql", (1, 7): "migrations/1.7.sql",
    (1, 8): "migrations/1.8.sql", (1, 9): "migrations/1.9.sql", (1, 10): "migrations/1.10.sql",
    (1, 11): "migrations/1.11.sql", (1, 12): "migrations/1.12.sql",
    (1, 13): "migrations/1.13.sql", (1, 14): "migrations/1.14.sql", (1, 15): "migrations/1.15.sql",
    (1, 16): "migrations/1.16.sql", (1, 17): "migrations/1.17.sql",
    (1, 18): "migrations/1.18.sql", (1, 19): "migrations/1.19.sql",
    (1, 20): "migrations/1.20.sql", (1, 21): "migrations/1.21.sql",
    (1, 22): "migrations/1.22.sql", (1, 23): "migrations/1.23.sql",
    (1, 24): "migrations/1.24.sql", (1, 25): "migrations/1.25.sql", (1, 26): "migrations/1.26.sql",
    (1, 27): "migrations/1.27.sql", (1, 28): "migrations/1.28.sql", (1, 29): "migrations/1.29.sql",
    (1, 30): "migrations/1.30.sql", (1, 31): "migrations/1.31.sql", (1, 32): "migrations/1.32.sql",
    (1, 33): "migrations/1.33.sql", (1, 34): "migrations/1.34.sql", (1, 35): "migrations/1.35.sql",
    (1, 36): "migrations/1.36.sql", (1, 37): "migrations/1.37.sql", (1, 38): "migrations/1.38.sql",
    (1, 39): "migrations/1.39.sql", (1, 40): "migrations/1.40.sql", (1, 41): "migrations/1.41.sql",
    (1, 42): "migrations/1.42.sql", (1, 43): "migrations/1.43.sql", (1, 44): "migrations/1.44.sql",
    (1, 45): "migrations/1.45.sql", (1, 46): "migrations/1.46.sql", (1, 47): "migrations/1.47.sql",
    (1, 48): "migrations/1.48.sql", (1, 49): "migrations/1.49.sql",
    (1, 50): "migrations/1.50.sql", (1, 51): "migrations/1.51.sql",
    (1, 52): "migrations/1.52.sql", (1, 53): "migrations/1.53.sql",
    (1, 54): "migrations/1.54.sql",
}
SCHEMA_LOCK = (0x4C454F4E, 1)
RUNTIME_LOCK = (0x4C454F4E, 2)


class SchemaError(Exception):
    pass


def version_label(version):
    return f"{version[0]}.{version[1]}"


async def read_version(db):
    cur = await db.execute("SELECT to_regclass('leonof_schema_version')")
    if (await cur.fetchone())[0] is None:
        return None
    cur = await db.execute("SELECT major, minor FROM leonof_schema_version WHERE singleton")
    version = await cur.fetchone()
    if version is None:
        raise SchemaError("The schema version table is empty. Check the database before continuing.")
    return version


async def lock_runtime(db):
    # Keep a shared lock on the bot's connection until it shuts down.
    cur = await db.execute("SELECT pg_try_advisory_lock_shared(%s, %s)", RUNTIME_LOCK)
    if not (await cur.fetchone())[0]:
        raise SchemaError("An offline schema update is in progress. Start Leonof after it finishes.")


def check_version(current, target, *, manual):
    if current is None:
        if not manual:
            raise SchemaError("The database has no schema version. Stop Leonof and run `leonof update-schema` first.")
        return
    if current > target:
        raise SchemaError(
            f"The database schema is {version_label(current)}, newer than this release supports ({version_label(target)})."
        )
    if current not in SCHEMA_UPDATES:
        raise SchemaError(f"This release has no update path from schema {version_label(current)}.")
    if current[0] < target[0] and not manual:
        raise SchemaError(
            f"Schema {version_label(current)} requires an offline update to {version_label(target)}. "
            "Stop Leonof and run `leonof update-schema`."
        )


async def prepare_schema(db, *, manual=False):
    updates = sorted(SCHEMA_UPDATES)
    target = updates[-1]
    current = await read_version(db)
    check_version(current, target, manual=manual)
    if current == target:
        log = logger.info if manual else logger.debug
        log(f"Database schema is up to date ({version_label(target)}).")
        return

    async with db.transaction():
        await db.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
        await db.execute("SET LOCAL lock_timeout = '5s'")
        if not manual:
            await db.execute("SET LOCAL statement_timeout = '30s'")
        await db.execute("SELECT pg_advisory_xact_lock(%s, %s)", SCHEMA_LOCK)

        current = await read_version(db)
        check_version(current, target, manual=manual)
        if current == target:
            logger.info(f"Database schema is up to date ({version_label(target)}).")
            return

        if current is None or current[0] < target[0]:
            cur = await db.execute("SELECT pg_try_advisory_xact_lock(%s, %s)", RUNTIME_LOCK)
            if not (await cur.fetchone())[0]:
                raise SchemaError("Stop all running Leonof instances before applying an offline schema update.")

        if current is None:
            await db.execute(
                """CREATE TABLE leonof_schema_version (
                       singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
                       major int NOT NULL CHECK (major > 0),
                       minor int NOT NULL CHECK (minor >= 0)
                   )""",
            )

        package = files("leonof")
        for version in updates:
            if current is None or version > current:
                script = package.joinpath(SCHEMA_UPDATES[version]).read_text(encoding="utf-8")
                await db.execute(script, prepare=False)

        await db.execute(
            """INSERT INTO leonof_schema_version (major, minor) VALUES (%s, %s)
               ON CONFLICT (singleton) DO UPDATE SET major = excluded.major, minor = excluded.minor""",
            target,
        )

    logger.info(f"Database schema updated to {version_label(target)}.")
