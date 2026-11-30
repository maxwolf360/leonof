# Leonof

Discord puppet-master.

## SQL

Leonof uses PostgreSQL. The Python package includes the database schema.

A connection string is required in the configuration file.

For a new database or after upgrading Leonof, apply the schema before starting the bot. The command uses the database connection from `~/.config/leonof.toml`. Use `-c` to select a different configuration file.

```sh
leonof update-schema
```

Leonof applies the schema in a single transaction, then exits. Existing records are preserved.

## Discord panel

After installing or updating Leonof, the bot owner can run `$globalsync` to register `/leonof` and `/payday` and remove the retired global commands. If you previously registered commands in a specific server, run `$localsync` there to remove those registrations too.

Run `/leonof` in a server to open the private panel. Members can view points and levels, the reputation leaderboard, and the configured reactions, thresholds, and level roles. Administrators can use the same panel to manage the server settings. Changes are saved when you submit a form or select an option. Reopen `/leonof` when a panel expires.

### Welcome

Choose a welcome channel and enable welcome messages. Enable pruning to remove a member's welcome message when they leave the server.

### Points and levels

Reputation points come from configured emoji reactions to your messages in the server's reputation reaction channels. The message must have an attachment or embed and be within the configured age limit. Only reactions from other users count.

Activity points come from sending messages, sharing images or videos, and adding reactions to other members' messages in configured activity channels. Each activity award defaults to zero. A post can earn both the message award and one media award when Leonof receives it. Those two awards share a per-member cooldown. Reaction activity has a separate per-message cap, and removing and re-adding an emoji earns no additional activity points.

Use **Reputation settings** to enable points, configure reaction channels and awards, adjust a member's reputation balance, and choose where announcements and verbose points messages go. Use **Activity settings** to configure activity channels, awards, and limits.

Both balances count toward levels by default. Use **Leveling settings** to choose which points count, set thresholds or a curve, assign roles, and configure role stacking. With stacking disabled, a member keeps the role for their highest qualifying level that has one. Use **Recalculate roles** to apply changed leveling settings to existing members. The leaderboard continues to rank members by reputation points.

### Reaction roles

Enable **Reaction roles** in the panel. Publish a new post with text or a source message link, or use the link to an existing post. Create a group for the post, choose whether members can keep one or multiple roles in that group, and decide whether removing a reaction removes its role. Open the group to add or remove emoji-to-role mappings. Each emoji can belong to one group per post. Leonof needs Manage Roles and a role above the roles it assigns, plus access to the post and permission to add or clear reactions.

New bot messages use Discord Components V2. Use **Edit post** with a link to an older Leonof reaction-role post to convert it in place and keep the same message link and role groups.

### Currency and shop

Each server has its own currency settings, member wallets, shop listings, and collections. The default currency is Double Dollars (`$$`). In **Currency settings**, choose the currency name and symbol, the points required for one currency unit, and the payday allowance. Currency starts disabled. A payday allowance of zero disables the claim. Otherwise members can claim from their **Wallet** or use `/payday` every 24 hours from their last successful claim in that server.

The **Wallet** shows the balance, transaction history, and how many points are available to exchange. Activity points can be exchanged immediately. Reputation points awarded for reactions are available once the message's reaction window closes. Leonof uses the window in effect when the points were awarded. The exchange preview shows the resulting level and any level roles the member will lose before they confirm.

Use **Manage shop** to add and edit items. Each item has a title, description, HTTPS image link or Unicode emoji, price, and optional Discord role. Any member who can afford a listed item can buy one copy. Use **My collection** to see purchases or retry a role that Leonof couldn't grant. Unlisting an item hides it from the shop and keeps it in existing collections.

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

This starts PostgreSQL with a data directory in `db/data` and applies the packaged schema when creating a new database.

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

Create `~/.config/leonof.toml` with the bot token and PostgreSQL connection string as shown above, then initialize the schema:

```sh
leonof update-schema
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
