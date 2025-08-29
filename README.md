# Leonof

Discord puppet-master.

## SQL

Only supports PostgreSQL. The database schema is in `db/schema.sql`.

A connection string is required in the configuration file.

## Initial setup

When the bot is first installed in a guild, all features are disabled. You should manually enable the features you want using commands.

## Commands

All commands other than sync commands are implemented as hybrid commands, which means they can be used as slash commands **or** commands prefixed by the bot prefix (currently `$` is hardcoded as the bot command prefix).

The bot owner can use `$globalsync` or `$localsync` to sync slash commands (`$localsync` doesn't seem to work for some reason).

### Welcome

Controls welcome messages when members join a guild.

* `/welcome enabled <bool>`
* `/welcome set channel <channel-id>`
* `/welcome set pruning <bool>`
* `/welcome settings show`
* `/welcome settings import <json>` (to be implemented later)

### Reputation

Reputation points can be earned based on reactions to your messages. You do not earn points for reacting to your own messages. Reactions to messages from bot or system users will also not grant reputation points. 

Reputation levels can be reached based on the number of points earned. The number of points required for each level can be set manually or configured to follow a formula. With manually set levels, the maximum level is the one that you set. With a formula, the maximum level is effectively infinite. Levels are **not** stored persistently in the database and are always calculated on-demand from a member's points (which are stored in the database).

Reputation roles can be associated with reputation levels to grant the designated role to someone who has reached a reputation level. Not every level has to have a role associated with it. Reputation roles are optional. By default, all roles associated with lower reputation levels will be unassigned when a higher level with an associated reputation role is reached. You may manually configure Leonof so that roles associated with lower reputation roles are retained even when higher levels with roles are reached.

* `/reputation enabled <bool>`
* `/reputation set announcements <bool>`
* `/reputation set channel <channel>`
* `/reputation set verbose <bool>`
* `/reputation set verbose_channel <channel>`
* `/reputation set max_message_age <minutes>`
* `/reputation set max_message_rep <minutes>`
* `/reputation set first_time_message <bool>`
* `/reputation set curve manual|arcane|disgaea|linear|mee6`
* `/reputation set levels 1,100,500,1000,5000` (for example)
* `/reputation set stack <bool>` (Controls "stacking" of lower roles as members gain higher ones)
* `/reputation role add <role> <level>`
* `/reputation role remove <role>`
* `/reputation role set <role> <level>`
* `/reputation recalculate`
* `/reputation reaction add 👍 [points]`
* `/reputation reaction remove 👍`
* `/reputation reaction set 👍 <points>`
* `/reputation reaction channels add <channel>`
* `/reputation reaction channels remove <channel>`
* `/reputation points <member> <points>`
* `/reputation view me`
* `/reputation view member <member>`
* `/reputation view roles`
* `/reputation view top [top]`
* `/reputation settings show`
* `/reputation settings import <json>`

Manual curve type requires you to set the required points for each level manually.

## Testing

To run an instance of the bot locally, first start the database:

```sh
docker-compose up
```

This will start a PostgreSQL server with a data directory in `db/data` and initialize the database with the schema from `db/schema.sql`.

Create and activate a virtualenv and run the application:

```sh
python3 -m venv .venv
source .venv/bin/activate
pip install .
```

Create a configuration file at `~/.config/leonof.toml` and populate it with the following:

```toml
[bot]
token = "<bot token>"
db_connection_string = "host=localhost dbname=leonof user=leonof password=<postgres password>"
```

Run the bot:

```sh
leonof -v
```

To reinstall the bot with the latest code and run it:

```sh
pip install --force-reinstall . && leonof -v
```

## To-do (small tasks)

- [x] Write classes for different configuration items/database tables so getting/setting them is abstracted from SQL queries (consider an abstract SQL item class?)
    - [ ] Create cleanup of old welcome_messages records so there aren't multiple for a single user if they don't get removed successfully on leaving a server
- [x] Add reaction score feature
- [ ] Make welcome message customizable
- [ ] Create import settings feature
- [x] Fix double log messages
- [ ] More robust permissions to commands (currently hardcoded requirements for administrator permission in a guild)
- [x] Allow configuration of points per different reaction emoji
- [ ] Don't reload all extensions' settings after inserting a new setting in LeonofSettings
- [ ] Add rate limiting for gaining points (e.g. only once per minute)
- [ ] Add randomness to points (e.g. MEE6 gives you between 15-25 points per message by default)
- [ ] Add points for other behaviors (sending media messages)
- [x] Use embeds for messages to look fancier
- [ ] Make customizable or at least nice-looking banners for level-ups and levels that grant roles especially
- [x] ~~Delete users from points table if their points become 0~~
- [x] Reorganize reputation subcommands (probably put a lot under a `set` parent command)
- [x] Consider reorganizing classes that abstract database queries to be a class per DB table
- [ ] Error out when setting something and a row for the guild doesn't exist
- [ ] Have all instances of fetch_* functions first try get_* to load from the cache, and fall back to calling the API with fetch_* as necessary
- [ ] Implement first time reacter messages (only setting exists now) (rethink this and maybe just implement a help command)
- [ ] Add roles to /reputation view me/member commands
- [ ] Add top channel(s) to /reputation view top...
- [ ] Maybe add a refresh command, or just document that roles will be recalculated after any changes by a user running /reputation view me (or another user viewing their rep)

## Larger features/extension to implement

- [ ] [**Moderation**] Pre-banning (banning based on Discord user ID, before a user actually joins a guild)
- [ ] [**Moderation**] Flexible (maybe regex-based) matching of things that will mute or kick users (make the punishment flexible too)
- [ ] [**AuditLog**] Audit log of basically all possible events on the server (publish to a designated channel)
- [ ] [**ReactionRoles**] Role assignment based on reactions to messages
- [ ] [**LeftOrRight**] Game that shows two images and lets users react with ⬅️ or ➡️

## General coding practices

* Avoid discord.* types in classes that represent database tables (e.g. WelcomeMessages)
* Never write SQL inside of cogs, always create classes to wrap a database table
