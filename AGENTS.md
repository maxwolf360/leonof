# Working on Leonof

See the [README](README.md) for setup and feature behavior.

- Keep code simple and readable. Reuse existing logic and prefer the Python standard library. Add dependencies and abstractions only for a concrete need.
- Keep commands and listeners in the relevant discord.py cog. Follow `bot.py`’s guild lifecycle and scope settings, queries, permissions, and scheduled work to the guild.
- Ask before significant changes to architecture, guild or event handling, database structure or ownership, or behavior beyond the request.
- Configure features through `/leonof`. Recheck guild, member, and permissions on callbacks. Use Components V2 for all messages, verify changes against installed discord.py and official Discord docs, and allow only intentional pings.
- Reuse the shared emoji helpers and the shared media rules for Showcase and activity awards. Load stored collectible artwork from media gallery metadata. Keep sample renders out of commits.
- Keep SQL in existing data access classes or feature services. Pass plain data to database classes. The shared psycopg connection uses autocommit. Prefer atomic statements, isolate multi-statement transactions, keep Discord calls outside them, and preserve locks and constraints.
- Keep `schema.sql` frozen and follow the [migration rules](README.md#sql). Review settings export and import when adding or changing guild settings.
- Run `ruff check` on edited Python files and fix new findings. Run `python -m unittest discover -s tests -v` for code changes. Add tests only for important contracts between components that existing tests miss. Prefer temporary PostgreSQL for transaction and migration checks.
