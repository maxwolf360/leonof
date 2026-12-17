# Working on Leonof

See the [README](README.md) for setup and feature behavior.

Install for development in a virtual environment with `python -m pip install -e . --group dev` (pip 25.1+). Target Ubuntu 24.04 for Linux and GitHub Actions.

- `src/leonof/cli.py` starts the bot and checks the database. `bot.py` loads cogs and guild settings and dispatches events after moderation.
- `src/leonof/cogs/` contains Discord commands and listeners. `panel.py` serves both dashboards and calls the feature services. `messages.py` provides shared message and media helpers.
- `src/leonof/db.py`, `currency_db.py`, and the feature services hold guild-scoped data access. `settings_transfer.py` validates settings imports and exports.

- Keep code simple and readable. Reuse existing logic and prefer the Python standard library. Add dependencies and abstractions only for a concrete need.
- Keep commands and listeners in the relevant discord.py cog. Follow `bot.py`’s guild lifecycle and scope settings, queries, permissions, and scheduled work to the guild.
- Ask before significant changes to architecture, guild or event handling, database structure or ownership, or behavior beyond the request.
- Configure features through `/admin`. Recheck guild, member, and permissions on callbacks. Use Components V2 for all messages, verify changes against installed discord.py and official Discord docs, and allow only intentional pings.
- Avoid inline bullet and middle-dot separators in Discord copy. Use plain hyphens between leaderboard fields.
- Reuse the shared emoji helpers and the shared media rules for the showcase and activity awards. Store collectible originals by guild-scoped media key. Keep sample renders out of commits.
- Keep SQL in existing data access classes or feature services. Pass plain data to database classes. The shared psycopg connection uses autocommit. Prefer atomic statements, isolate multi-statement transactions, keep Discord calls outside them, and preserve locks and constraints.
- Keep `schema.sql` frozen at version 1.0. Add SQL under `src/leonof/migrations/` and register it in `schema.py`, which manages transactions. Use a minor version for changes safe to apply on startup and a major version for offline changes. Review settings export and import when changing guild settings.
- Run `ruff check` on edited Python files and fix new findings. Run `python -m unittest discover -s tests -v` for code changes. Add tests only for important contracts between components that existing tests miss. Prefer temporary PostgreSQL for transaction and migration checks.
