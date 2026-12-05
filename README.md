# Leonof

Discord puppet-master.

## SQL

Leonof uses PostgreSQL. The Python package includes the database schema.

A connection string is required in the configuration file.

For a new database or an existing database without a recorded schema version, stop Leonof and initialize the schema. The command uses the database connection from `~/.config/leonof.toml`. Use `-c` to select a different configuration file.

```sh
leonof update-schema
```

The initial schema version is `1.0`. Startup applies any pending updates within the same major version before connecting to Discord. For a major upgrade, stop all Leonof instances, run `leonof update-schema`, then start the updated bot. An older Leonof release refuses to start or update a database with a newer schema.

Updates commit the SQL and version together. Leonof uses PostgreSQL advisory locks to serialize updates and check that version-aware bot instances are offline for major upgrades. Use a direct database connection or session pooling so the runtime lock stays on the bot’s connection.

`schema.sql` is the `1.0` baseline. Add later SQL files under `src/leonof/migrations/` and register their versions and paths in `src/leonof/schema.py`. The updater owns the transaction, so leave transaction-control statements out of the SQL files. Use minor versions for changes that are backward-compatible and can finish quickly enough for startup. Use a major version for changes that require an offline maintenance window.

## Discord panel

After installing or updating Leonof, the bot owner can run `$globalsync` to register `/dashboard`, `/leonof`, and `/payday` and remove retired global commands. If you previously registered commands in a specific server, run `$localsync` there to update those registrations too.

Run `/dashboard` to view your points, the leaderboard, point rules, your wallet, the shop, and your collection. Administrators can run `/leonof` to open **Server settings**. Use **Feature switches** there to turn features and reputation announcements on or off. Both panels open privately.

Use **Export settings** in **Server settings** to download an editable JSON backup of the server’s feature settings. The file contains no member balances, collectibles, scheduled messages, reaction role groups, or Showcase round history. To copy settings to another server, edit the channel, role, and Showcase emoji IDs for the destination server first.

Use **Import settings** to upload the JSON file. Choose individual features or leave the selection empty to import every section in the file. Omitted settings keep their current values. Review the changes and resolved channel and role names before choosing **Apply settings**.

Use **Server settings → Publish dashboard** to post an **Open dashboard** button in a text or announcement channel. When payday is enabled, that post also has a **Claim payday** button. Use **Publish server settings** to post an **Open server settings** button that checks for administrator permission when clicked. Both posts support introductory text, and their buttons keep working after Leonof restarts.

### Welcome

Choose a channel in **Welcome settings**, then enable welcome messages in **Feature switches**. Use **Edit welcome message** to customize the text with Markdown. `{member}` mentions the new member and `{server}` inserts the server name. Use `<#CHANNEL_ID>` to mention a channel. Clear the message field to restore the default. Welcome message cleanup removes a member's welcome message when they leave the server.

### Points and levels

Reputation points come from configured emoji reactions to your messages in the server's reputation reaction channels. The message must have an attachment or embed and be within the configured age limit. Only reactions from other users count. In **Reputation reactions**, enter a Unicode emoji or paste a custom emoji or its Discord ID to set an award.

Use **Set reputation cap** in **Reputation reactions** to limit the total positive reputation one member can give on one message, across all emoji. Leonof awards up to the remaining cap. Removing a reaction frees the amount it awarded while the reaction award is still reversible. Set the cap to zero to disable it.

Activity points come from sending messages, sharing images or videos, and adding reactions to other members' messages in configured activity channels. Each activity award defaults to zero. A post can earn both the message award and one media award. Media awards use the same image, video, and embed rules as Showcase and include qualifying previews Discord generates after posting. Both awards share a per-member cooldown. Reaction activity has a separate per-message cap, and removing and re-adding an emoji earns no additional activity points.

Members can view the server’s rates, channels, and limits under **Point rules → Activity awards** on their dashboard.

Enable points in **Feature switches**. Open **Points settings** to configure **Reputation reactions**, **Activity awards**, **Levels and roles**, and **Reputation announcements**, or to adjust a member's points. Activity point changes update levels and roles silently.

In **Adjust points**, choose a member to see both balances, then select reputation or activity and enter the new balance.

Both balances count toward levels by default. Use **Levels and roles** to choose which points count, set thresholds or a curve, assign roles, and configure role stacking. With stacking disabled, a member keeps the role for their highest qualifying level that has one. Use **Recalculate roles** to apply changed leveling settings to existing members. The leaderboard continues to rank members by reputation points.

### Reaction roles

Enable reaction roles in **Feature switches**. Under **Reaction roles → Manage posts**, choose **Publish post** and enter the channel, title, and body. To update a post Leonof sent, choose **Edit post**, then pick its channel and message to open the prefilled form. You can also use **Edit group post** from an existing group. Saving an older embed converts it to Components V2 in place and keeps its reaction-role groups.

Under **Manage groups → Create group**, pick the channel and message, then choose whether members can keep one or multiple roles in the group and whether removing a reaction removes its role. Open the group to manage emoji-to-role mappings. Each emoji can belong to one group per post. Leonof needs Manage Roles and a role above the roles it assigns, plus access to the post and permission to add or clear reactions.

### Moderation

Use **Server settings → Moderation** to configure the rules, then enable **Moderation** in **Feature switches**. **Block** removes the triggering message or reaction. **Kick** and **Timeout** remove it and apply the selected penalty. Configure timeout durations in minutes for each rule. If a message triggers several rules, Leonof applies the strongest action. Moderation runs before activity awards, reaction roles, and Showcase. Administrators, bots, and webhooks are exempt from automatic moderation.

- **Message limit** allows up to the configured number of messages per member across the server in a rolling window. With 5 messages per 10 seconds, the sixth triggers the rule.
- **Channel spam threshold** triggers when a member posts in the configured number of distinct channels within a rolling window. With 5 channels in 5 seconds, posting in the fifth triggers the rule. Set either spam limit to zero to turn that rule off.
- **Reaction spam** limits how many reactions a member can add across the server within a rolling window measured in minutes. Set the limit to zero to turn it off.
- **Content blocklist** matches case-insensitive terms or phrases anywhere in a message, including edits. Enter one term per line and choose one action for the list.
- **Link policy** checks HTTP and HTTPS links, `www.` links, and Discord invite links, including links added in an edit. In **Allowlist**, each link must match a rule. In **Blocklist**, any matching link triggers the rule. Enter domains or Python regular expressions, one per line. Domain rules match both the domain and its subdomains. Regular expressions match against the extracted URL. Link violations use **Block**.

Select **Moderation** in the **Leonof activity log** to record moderation actions. Use **Ban by Discord ID** to ban a user even if they haven't joined. Leonof needs **Manage Messages** to remove messages and reactions, **Kick Members** or **Moderate Members** for the corresponding actions, and **Ban Members** to pre-ban. Its role must be above the roles of the members it acts on.

### Leonof activity log

In **Server settings → Leonof activity log**, choose one text or announcement channel that only administrators and Leonof can view, then select the features to record. Entries are brief, start with the feature name, and never ping members or roles. Member point adjustments, reputation reactions, and activity awards are separate choices. Clearing the channel or the feature selection pauses logging. Member-facing announcements have their own settings.

An existing moderation log channel carries over with **Moderation** selected. If the channel is visible to other members, change its permissions or select a different channel to resume logging.

### Scheduled messages

Open **Server settings → Scheduled messages** to create, edit, pause, or delete a message. Pick a text or announcement channel and a one-time, daily, or weekly schedule. Enter a date and 24-hour time such as `2027-01-15 18:30 America/New_York`. Omit the time zone for UTC. Daily and weekly schedules keep the chosen local time across daylight-saving changes.

Use **Roles to ping** to choose which roles receive a notification. Each role must be mentionable or Leonof must have **Mention Everyone** in the destination channel. Leonof delivers at most one overdue post per schedule after downtime. If delivery fails, Leonof pauses the schedule and shows the reason in its settings.

Use **Preview message** on the Scheduled messages page to try a draft, or open an existing schedule and click **Preview message** to see its saved content. Previews are private and send no notifications.

### Showcase

Enable Showcase in **Server settings → Feature switches** and pick the source channels, showcase channel, and a voting emoji in **Server settings → Showcase**. Use a Unicode emoji such as ⭐ or a custom emoji from the server. The first round opens once setup is complete and closes at the next scheduled changeover. By default, rounds roll over on Mondays at 00:00 UTC and require three votes. Use **Start round now** while waiting for a scheduled round, or **Include earlier posts** during a shortened round, to make posts eligible from the previous scheduled changeover. The cutoff stays at or after the end of the latest round with a recorded winner. Members can add the voting emoji to earlier posts themselves. Under **Edit schedule**, set the number of days between rounds, the changeover time and time zone, and the weekday for schedules that repeat in whole weeks. Schedule edits apply to the next round. You can also set the minimum votes and the winner’s reputation award.

Leonof adds the voting emoji to eligible posts in the source channels. Posts qualify with attached images or videos, direct image or video links that Discord recognizes as media, or animated `gifv` embeds with a video URL, such as some Imgur previews. Other Discord link previews are excluded. When Leonof closes a round, it tallies the reactions present on eligible posts made during that round. Each member can vote once per post. Votes from the author and bots are excluded. By default, the highest qualifying tally across all source channels wins. The earlier post wins ties. Under **Edit winners**, choose **One per source channel** to tally each channel separately and post each qualifying winner to the shared showcase channel. Each winner receives the configured reputation award. To make voting itself award points, configure the same emoji under **Reputation reactions**.

Changing the voting emoji requires `RESET` confirmation and starts a fresh round. Turning Showcase off also ends the open round. After downtime Leonof tallies the overdue round and resumes the schedule from the current round. On startup, Leonof checks the current round’s source channels and adds its voting emoji to eligible posts it missed.

In **Showcase → Edit voting**, set **Currency per winner** to add a wallet award alongside any reputation points. The amount defaults to zero. Leonof records the award when the round closes with currency enabled and pays it after publishing the announcement. The payment appears in the winner’s wallet history.

Use **Preview winner** in Showcase settings with a message link and sample vote count to see a private preview of the announcement with the current awards.

### Currency and shop

Each server has its own currency settings, member wallets, shop listings, and collections. The default currency is Double Dollars (`$$`). In **Currency and shop → Currency settings**, choose the currency name and symbol. Turn currency on in **Feature switches**.

Use **Edit payday** in Currency settings to set the allowance, reset hour (0–23), and time zone, such as `America/New_York`. The default reset is midnight UTC. Members can claim from **My wallet** or use `/payday` once per reset window. Set the allowance to zero to disable claims.

Set **Activity points for full bonus** to add up to five currency units to payday. Leonof counts activity points earned in the previous payday window and rounds the bonus down to a whole unit. With a threshold of 50 activity points, 30 points earn three extra units and 50 or more earn five. Set the threshold to zero to turn off the bonus.

In **Currency settings**, choose a **Payday announcements** channel for successful claims and a **Shop announcements** channel for completed purchases. Clear either channel to turn off those posts. Shop announcements show the buyer’s personalized card as a thumbnail when Leonof can load the artwork and attach files in that channel.

**My wallet** shows the balance and transaction history. Use **Gift currency** to choose another member of the server, enter a whole amount, and confirm after reviewing your balance before and after the gift. The gift appears in both members’ transaction histories.

Admins can use **Server settings → Currency and shop → Adjust currency** when currency is enabled. Choose a member to see their current wallet balance in the form and add or remove currency. Each change appears in the member’s transaction history.

In **Manage shop**, choose a **Media storage channel**, then upload an image when adding an item. Leonof displays the original upload inline in that channel. Leonof needs permission to view the channel, send messages, attach files, and read message history. Keep the storage messages so Leonof can attach the image when someone opens an item. Use **Edit artwork** to replace an image or change its crop alignment. Use **Edit item** after saving a draft to assign an optional role.

Each item has a title, image, and price, with an optional description and Discord role. Use the Shop dropdowns to filter by series name and optionally by series number. Any member who can afford a listed item can buy one copy. The purchase confirmation shows the wallet balance before and after payment. Use **My collection** to see purchases or retry a role that Leonof couldn't grant. Unlisting an item hides it from the shop and keeps it in existing collections.

Use **View in my collection** on a shop card you own to jump to its page in your collection.

Admins can use **Server settings → Currency and shop → Manage collections** to remove a collectible and refund its original purchase price to the buyer. The refund appears in the buyer’s wallet history, including when the card has been gifted.

Cards in **My collection** show your display name, account username, and Discord user ID on the artwork. Use **Share to channel** to pick where to post the card and add an optional message. The post includes a clickable owner mention and buttons to browse the card’s collection or series in the shop.

Filter **My collection** by collection and series. Selecting a non-unique series shows how many of its published cards you own and provides a button to view that series in the shop. **My collection** also shows your total number of unique cards when you own any.

In **Manage shop**, use **Edit series** to give a collectible a collection name, series number, and collectible number. For example, collectible 2 in series 1 of Best Players displays `BestPlayers-01-02`. Changing the name updates the IDs across that collection in the server. Clear all three fields to make an item standalone.

Use **Filter by collection** in **Manage shop**, then optionally choose a series from that collection. The filters include drafts and unlisted cards.

Use **Share series preview** in **Manage shop** to show cards in card-number order. **Fanned deck** is the default. It spreads up to 10 cards in one row and represents the rest with a small stack. **Grid** shows up to 20 cards in rows of five. The Discord message shows the collection, series, item counts, and whether the series is unique. Counts include drafts and unlisted cards. Pick a collection and series, choose a text or announcement channel, and optionally add a message. The **Role to ping** picker appends the selected role to the message. You can also place `<@&ROLE_ID>` in the message text.

The **View series in shop** button on a shared preview opens the member’s private Shop filtered to the series and its listed cards.

Under **Edit series**, choose **5:7 portrait crop** to give the whole series a consistent artwork size. Original proportions are the default. Each card can use left, center, or right alignment horizontally and top, center, or bottom vertically. Set both when adding the card or change them later in **Edit artwork**. Leonof applies the crop from the stored original, and cropped animated artwork renders as a still image.

New items start as drafts. They stay out of the Shop while you edit them or assign them to a series. Use **Publish series** on a draft card to list all drafts with the same collection name and series number, or **Publish item** for a standalone draft. Cards previously unlisted stay unlisted.

To add a batch, use **Manage shop → Import series**. Upload a ZIP with exactly one CSV file, with any filename or folder. Include the artwork and give its path from the root of the ZIP in the `image` column. Choose the collection name, series number, and ownership in the form. If the series already exists, choose its current ownership setting and use unused card numbers.

```csv
number,title,description,price,image,horizontal_alignment,vertical_alignment
1,First Card,A short description,10,01.webp,left,top
2,Second Card,Another description,10,artwork/02.png,center,bottom
```

CSV headers are case-insensitive and accept spaces in place of underscores. The `description` and alignment columns may be blank or omitted. Alignment defaults to `center`.

The importer validates the CSV and images, then posts each original image to the media storage channel and saves its card as a draft. Use JPEG, PNG, WebP, or GIF. Each import supports up to 50 cards and 32 MiB of artwork, subject to Discord’s upload limits. If an import stops partway through, remove the rows Leonof reports as imported and retry the rest. Review the completed series before publishing it.

In **Edit series**, choose **Unique in this server** to give each collectible in the series one owner across the server. The owner can use **Gift card** in **My collection**, choose a recipient, and confirm the transfer. Gifting moves the card and its purchase receipt together.

In **Currency settings → Edit Unique badge**, choose the Unicode emoji shown in unique card details and on the artwork in **Shop** and **My collection**. The default is ✨. Leave the field blank for a text-only badge.

Reserve attached Discord roles for collectibles. Leonof rejects conflicts with its level rewards and reaction roles. After a purchase, gift, or refund, each affected member keeps the role while they own any card that grants it. Leonof retries Discord role changes that fail.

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

For development, install Ruff with pip 25.1 or newer and run it on the files you edit. Ruff uses a 120-character line length.

```sh
python -m pip install --group dev
ruff check path/to/file.py
ruff format path/to/file.py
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
Restart=on-failure
RestartSec=30s

[Install]
WantedBy=multi-user.target
```

Reload systemd daemons and start the service. You can watch the service logs with `journalctl -fu leonof`.

```sh
systemctl daemon-reload
systemctl start leonof
```
