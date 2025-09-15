# Leonof

Discord puppet-master.

## SQL

Only supports PostgreSQL. The database schema is in `db/schema.sql`.

A connection string is required in the configuration file.

## Initial setup

When the bot is first installed in a guild, all features are disabled. You should manually enable the features you want using commands.

## Commands

All commands other than sync commands are implemented as hybrid commands, which means they can be used as slash commands **or** commands prefixed by the bot prefix (currently `$` is hardcoded as the bot command prefix; this may be configurable in the future).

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
* `/reputation reaction_channels add <channel>`
* `/reputation reaction_channels remove <channel>`
* `/reputation points <member> <points>`
* `/reputation view me`
* `/reputation view member <member>`
* `/reputation view roles`
* `/reputation view top [top]`
* `/reputation settings show`
* `/reputation settings import <json>`

Manual curve type requires you to set the required points for each level manually.

### Reaction roles

Reaction roles work by adding reaction groups to messages. A reaction group is a set of emoji (which must not overlap with the emoji of any other reaction group on the same message) and associated settings. Settings are to remove a role on reaction removal, the maximum number of reactions per reaction group for a single user (if this is unset, allow any number), and each emoji's role to assign.



## Running locally

To run an instance of the bot locally (for testing, etc.), first populate the `.env` file at the root of the repo with a database user and password. For example:

```ini
POSTGRES_USER=leonof
POSTGRES_PASSWORD=example-password
```

Start the database:

```sh
docker-compose up
```

This will start a PostgreSQL server with a data directory in `db/data` and initialize the database with the schema from `db/schema.sql`.

Create and activate a Python virtualenv and install the application directly from the repo with `pip`:

```sh
python3 -m venv .venv
source .venv/bin/activate
pip install .
```

Create a file at `~/.config/leonof.toml` and populate it with the following:

```toml
[bot]
token = "<bot token>"
db_connection_string = "host=localhost dbname=leonof user=leonof password=example-password"
```

Run the bot:

```sh
leonof -v
```

To reinstall the bot with the latest code and run it:

```sh
pip install --force-reinstall . && leonof -v
```

## Production installation

These steps will set up the bot to run as a systemd service and connect to a PostgreSQL database hosted on the same server. This is just one possible way to run the bot, and not necessarily the only or best way to do so. The commands below should work on modern Debian and Ubuntu versions, but can likely be adapted easily to RHEL and derivates as well.

Install PostgreSQL and Python 3 virtual environment support:

```sh
apt install postgresql python3-venv
```

Create a user to run the bot service:

```sh
useradd -d /var/lib/leonof -m --system leonof
```

Connect to the PostgreSQL server:

```sh
sudo -u postgres psql template1
```

Set the `postgres` user's password and create a user `leonof` with the appropriate permissions on the `public` schema of the database `leonof` (replace `superuser-password` and `leonof-password` with secure passwords):

```sql
ALTER USER postgres with encrypted password 'superuser-password';
CREATE USER leonof WITH SUPERUSER PASSWORD 'leonof-password';
CREATE DATABASE leonof;
GRANT ALL PRIVILEGES ON DATABASE leonof to leonof;
GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA public TO leonof;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO leonof;
```

Quit `psql` with `\q` and switch to the `leonof` user:

```sh
su - leonof -s /bin/bash
```

Create a virtual environment, activate it, and install Leonof directly from the repo:

```sh
cd ~
python3 -m venv .venv
source .venv/bin/activate
pip3 install git+https://codeberg.org/maxwolf360/leonof.git
```

You may also clone the repo with `git` and run `pip3 install .` from the root of the repo to install.

Download `db/schema.sql` from the repo and use it to create the needed database tables:

```
psql -f db/schema.sql -U postgres -d leonof -h 127.0.0.1
```

Now you're ready to create the systemd service and start it! Populate the file `/etc/systemd/system/leonof.service` with the following:

```ini
[Unit]
Description=leonof
After=syslog.target network.target

[Service]
Type=simple
User=leonof
WorkingDirectory=/var/lib/leonof
ExecStart=/var/lib/leonof/.venv/bin/leonof -v
Restart=on-abort
RestartSec=30s

[Install]
WantedBy=multi-user.target
```

Reload systemd daemons and start the service. You can watch the service logs with `journalctl -fu leonof`.

```sh
systemctl daemon-reload
systemctl start leonof
```

## General coding practices

* Avoid `discord.*` types in classes that represent database tables (for example, `WelcomeMessages`)
* Never write SQL inside of cogs, always create classes to wrap CRUD operations on database tables
