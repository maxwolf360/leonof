# Working on Leonof

See the [README](README.md) for feature behavior and deployment.

## Structure and scope

- Keep code simple and readable. Reuse existing code and prefer Python’s standard library over third-party packages. Add abstractions or dependencies only for a concrete need.
- Keep commands and listeners in the relevant discord.py cog. Follow `bot.py`’s guild lifecycle and scope settings, queries, permissions, and scheduled work to the guild.
- Ask before significant changes to architecture, guild or event handling, database structure or ownership, or behavior beyond the request.

## Discord

- Use the `/leonof` admin dashboard for configuration. Recheck guild, member, and permissions on callbacks.
- Use Components V2 for all messages. Check installed discord.py source and official Discord docs for component changes. Allow only intentional pings.
- Load stored collectible artwork from the media gallery metadata. Keep sample renders out of commits.

## PostgreSQL

- Keep SQL in existing data access classes or feature services. Pass plain data to database classes.
- The shared psycopg connection uses autocommit. Prefer one atomic SQL statement for related writes. Isolate any multi-statement transaction from other tasks and keep Discord calls outside it. Preserve existing locks and constraints.
- Reuse the schema where practical. Keep `schema.sql` frozen and follow the [migration rules](README.md#sql).

## Verification

- Before handing off Python changes, run `ruff check` on the edited files and fix any findings introduced by the change.
- Add tests only for important contracts between components that existing tests miss. Run `python -m unittest discover -s tests -v` for code changes. Prefer temporary PostgreSQL for transaction and migration checks.
