# Leonof

Discord puppet-master.

## SQL

Only supports SQLite. The database schema is in `db/schema.sql`. Before you can use a database, create it with:

```sh
sqlite3 leonof.db < db/schema.sql
```

## Initial setup

When the bot is first installed in a guild, all features are disabled. You should manually enable the features you want using commands.

## Commands

All commands other than sync commands are implemented as hybrid commands, which means they can be used as slash commands **or** commands prefixed by the bot prefix (currently `$` is hardcoded as the bot command prefix).

### Welcome

Controls welcome messages when members join a guild. Enabling pruning 

* `/welcome enabled <bool>`
* `/welcome channel <channel-id>`
* `/welcome pruning <bool>`

## To-do

- [ ] Write classes for different configuration items/database tables so getting/setting them is abstracted from SQL queries (consider an abstract SQL item class?)
    - [ ] Create cleanup of old welcome_messages records so there aren't multiple for a single user if they don't get removed successfully on leaving a server
- [ ] Add reaction score feature
- [ ] Make welcome message customizable
- [ ] Create import settings feature
- [ ] Fix double log messages
- [ ] Review permissions and allow non-owners of the bot to use /settings
