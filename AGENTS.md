# Working on Leonof

- Keep changes small and readable. Reuse the existing bot, cog, panel, and PostgreSQL patterns. Ask before significant changes to architecture, guild or event handling, database structure or ownership, or established behavior that the request does not already cover.
- Scope settings, queries, permissions, and scheduled work to the guild. One Leonof instance serves multiple guilds.
- Default to using existing tests. Add focused tests when they protect an important contract between parts of the bot. Run `python -m unittest discover -s tests -v` with project dependencies installed. Prefer a temporary PostgreSQL database when verifying transactions or migrations.

## Discord

- Put server configuration in the admin dashboard under `/leonof`. Check administrator permissions on callbacks as well as when building the view.
- Use Components V2 for all bot messages, including standalone posts, ephemeral replies, and media storage posts. Check the installed discord.py source and official Discord documentation when changing component behavior.
- Allow mentions only when the feature intentionally sends a notification. Scheduled messages may ping explicitly selected roles. Profile mentions in shared cards and dashboard headings should be clickable without pinging.
- Ignore Leonof’s own reactions in the reputation handler. Showcase tallies votes separately from reputation and excludes the post author and bots.

## PostgreSQL

- `src/leonof/schema.sql` is the frozen `1.0` baseline. Add later SQL files to `src/leonof/migrations/` and register their versions in `src/leonof/schema.py`. The updater manages the transaction.
- Keep `major.minor` schema versions. Startup applies backward-compatible minor updates. Major versions and initial adoption use `leonof update-schema` with the bot offline. Preserve the downgrade check and advisory locks.

## Points, currency, and collectibles

- Reputation points come from reactions on a member’s posts. Activity points come from actions the member takes. Both count toward levels by default, with a server setting to change that. Currency is a separate balance and defaults to Double Dollars (`$$`). Exchanging points can lower levels.
- Keep purchase confirmation, ownership, and wallet updates consistent. Unique series allow one owner per card per guild. Gifting carries the original purchase receipt, and only admins can remove a purchase and refund the original buyer.
- Keep collectible roles exclusive to collectibles within Leonof. Reconcile affected roles from the cards the member still owns after a purchase, gift, or refund. Retry failed Discord role changes independently of the completed transaction.
- Store original artwork in a Components V2 media gallery in the guild’s media storage channel. Reload gallery media from the storage message for rendering. Discord returns these files in component metadata separately from `message.attachments`.
- Use the packaged Inter font for collectible badges and render WebP at quality 85 with a PNG fallback. Use personalized artwork in the owner’s collection and shop purchase announcements. Keep sharing exclusive to the owner’s collection. Keep local sample renders and experiments out of commits.
