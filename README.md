# Leonof

Leonof is a general-purpose Discord bot with reaction roles, welcome messages, moderation tools, points and levels, scheduled messages, media showcases, and a collectible shop. One instance can serve multiple servers with separate settings and data.

## Contents

- [Discord setup](#discord-setup)
- [Running locally](#running-locally)
- [Production installation](#production-installation)
- [Database schema](#database-schema)
- [Media storage](#media-storage)
- [Register slash commands](#register-slash-commands)
- [Admin dashboard](#admin-dashboard)
  - [Welcome messages](#welcome-messages)
  - [Points and levels](#points-and-levels)
  - [Reaction roles](#reaction-roles)
  - [Moderation](#moderation)
  - [Leonof activity log](#leonof-activity-log)
  - [Scheduled messages](#scheduled-messages)
  - [Paid prompts](#paid-prompts)
  - [Showcase](#showcase)
  - [Currency and shop](#currency-and-shop)
    - [Timed bonuses](#timed-bonuses)
    - [Collectibles](#collectibles)
    - [Import a series](#import-a-series)
    - [Collectible battles](#collectible-battles)

See [AGENTS.md](AGENTS.md) for development setup and a code map.

## Discord setup

Create a bot in the Discord Developer Portal. Enable **Server Members Intent** and **Message Content Intent** under **Bot**. For **Guild Install**, select the `bot` and `applications.commands` scopes. [Discord bot setup](https://docs.discord.com/developers/quick-start/getting-started)

Grant the permissions needed by the features you enable. Check channel overrides where Leonof reads or posts messages.

- **View Channel**, **Send Messages**, and **Read Message History** for posts and message lookups.
- **Add Reactions** in reaction role and showcase channels. **Manage Messages** lets Leonof clear reactions or remove other members’ messages and reactions.
- **Manage Roles** for reaction roles, level roles, or roles granted by collectibles. Place Leonof’s role above the roles it manages.
- **Attach Files** where Leonof posts collectible artwork or series previews. Grant **Send Messages in Threads** if members share collectibles in threads.
- **Create Public Threads** and **Send Messages in Threads** for paid prompts. Members need **Send Messages in Threads** to reply.
- **Kick Members**, **Moderate Members**, or **Ban Members** for the moderation actions you enable. Give Leonof a role above the members it moderates.

## Running locally

Install Python 3.12 or newer. Use an existing PostgreSQL database owned by the Leonof login, or start one with Docker Compose. For Compose, create `.env` in the repo root.

```ini
POSTGRES_USER=leonof
POSTGRES_PASSWORD=example-password
PGDATA=/var/lib/postgresql/data
```

```sh
docker compose up -d database
```

The example runs PostgreSQL 19 on `127.0.0.1:5432`, stores PostgreSQL data in `db/data`, and loads the baseline SQL on a fresh database. `PGDATA` matches the bind mount. Use a PostgreSQL image that matches your existing data directory’s major version. [PostgreSQL image storage layout](https://hub.docker.com/_/postgres#pgdata)

Leonof itself should run in a container. Running the bot in a container is currently untested. Mount a persistent volume at the configured media directory if you use collectibles.

Install Leonof in a virtual environment from the repo root.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
mkdir -p ~/.config
```

Create `~/.config/leonof.toml` with your bot token and database connection.

```toml
[bot]
token = "<bot token>"
db_connection_string = "host=127.0.0.1 dbname=leonof user=leonof password=example-password"
```

Initialize the schema and start Leonof. Use `-c PATH` for a different configuration file and `-v` for verbose logs.

```sh
leonof update-schema
leonof
```

## Production installation

This example runs Leonof under systemd with PostgreSQL on the same Ubuntu 24.04 host.

```sh
sudo apt install postgresql python3-venv git
sudo useradd --system --create-home --home-dir /var/lib/leonof leonof
sudo -u postgres psql -d postgres
```

Create a PostgreSQL login that owns its database. Enter the database password when prompted.

```sql
CREATE ROLE leonof LOGIN;
\password leonof
CREATE DATABASE leonof OWNER leonof;
\q
```

Open a shell as the service user. Install the bot and create its configuration file as in [Running locally](#running-locally), using the password you just set.

```sh
sudo -H -u leonof /bin/bash
cd ~
python3 -m venv .venv
source .venv/bin/activate
python -m pip install git+https://github.com/maxwolf360/leonof.git@v0.1.0
mkdir -p ~/.config
```

Run `leonof update-schema` as the service user after saving the configuration. Exit that shell and save this unit at `/etc/systemd/system/leonof.service`.

```ini
[Unit]
Description=Leonof Discord bot
After=network.target

[Service]
User=leonof
WorkingDirectory=/var/lib/leonof
ExecStart=/var/lib/leonof/.venv/bin/leonof
Restart=on-failure
RestartSec=30s

[Install]
WantedBy=multi-user.target
```

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now leonof
sudo journalctl -fu leonof
```

Leonof checks its PostgreSQL connection and exits with an error if the check fails. The unit restarts the service.

## Database schema

Run `leonof update-schema` for a new or unversioned database, including one started with the Compose example. This command uses the same configuration file as the bot.

Back up the database before updating. Startup applies pending minor updates before connecting to Discord. For a major update, stop every Leonof instance, run `leonof update-schema` with the new release, then start it. Leonof exits if the database schema is newer than the installed release supports.

The updater commits the migration and version together. It uses PostgreSQL advisory locks to serialize updates and keep major updates offline. Use a direct connection or a pool in session mode so Leonof’s runtime lock stays on its connection.

## Media storage

Leonof saves original collectible uploads under `~/.local/share/leonof/media` by default. To use another location, set an absolute path in the `[bot]` table of `leonof.toml`, for example `media_dir = "/var/lib/leonof/media"` under systemd. The service user needs write access to the directory. Back up PostgreSQL and the media directory together, and restore both when moving hosts. When you delete a collectible, Leonof removes its image file if no other collectible uses it. Replaced images remain on disk.

## Register slash commands

Once Leonof is online, the bot owner can run `$globalsync` to register slash commands. Run it after upgrades that add, change, or retire commands. If you previously registered commands in an individual server, run `$localsync` there to update those registrations.

## Admin dashboard

- **`/dashboard`** opens the private shortcut menu for **Points**, **Currency**, and **Collectibles**.
- **`/points`**, **`/leaderboard`**, and **`/pointrules`** open their private views directly. Use **Share** to post your points or the leaderboard in a channel you choose, with an optional message.
- **`/wallet`**, **`/shop`**, and **`/collection`** open the wallet, shop, and personal collection privately.
- **`/admin`** opens the private **Admin dashboard**. **Feature switches** and **Configure features** list the same features.
- **Publish dashboard** posts shortcuts for the server’s enabled member features. Each shortcut opens its view privately, and **Claim payday** appears when payday is enabled.
- **Refresh dashboard** in `/admin` takes a message link for an existing member or admin dashboard. It updates the post in place with the current shortcuts and layout while keeping any custom introduction.
- **Help! What is all this?** opens a private overview of the server’s enabled member features from either dashboard. It covers payday and rewards, collectibles, and how points count toward levels.
- In **`/admin` → Dashboard help**, choose **Edit help text** to customize what members see. The editor starts with the server’s default help or the saved custom text. Members see custom text as written. Choose **Restore default** to use the help that follows the server’s settings again. Changes appear the next time members open Help, including from existing dashboard posts.
- **Publish admin dashboard** posts the admin shortcuts and server icon. Each button checks administrator permission when clicked and opens its view privately. Dismiss the private view to return to the post. Both publishing forms accept optional introductory text, and the buttons work after a restart.

Members can open **Participation settings** from `/dashboard` or a published member dashboard to turn off **Currency participation**, **Enter my posts in Showcase**, or both for that server. Both are on by default. Turning currency off pauses claims, wallet adjustments, purchases, incoming and outgoing gifts, and rewards from Showcase, paid prompts, collectible battles, and series completion. Members can still view their wallet and collection, and admins can process refunds and reverse prior claims.

Turning Showcase participation off excludes the member’s posts from the current round and future rounds. They can still vote for other posts. Regular activity and reputation points continue with either setting off. Members who leave Showcase on can still win and earn its reputation award while currency is off. Opting back in makes new posts and prompt replies eligible. Members can also claim currently available paydays and timed bonuses under the usual rules.

Use **Export settings** for a JSON backup of feature settings. **Import settings** can restore all included features or a selection. Edit channel, role, and showcase emoji IDs before importing into another server. Selected battle collections must already exist in the destination server. Review the changes and resolved references, then choose **Apply settings**. Omitted settings keep their values. The backup excludes member data, collectibles, timed bonuses, scheduled posts, reaction role groups, showcase history, and battle results.

If a moderation list exceeds the dashboard’s field limit, the export names the omitted field. When the link policy or content blocklist is incomplete, the destination keeps all settings for those rules and keeps its moderation switch. Copy omitted rules manually in the destination server’s admin dashboard and shorten each list to fit.

### Welcome messages

Choose a channel in **Welcome messages** and enable the feature. **Edit welcome message** accepts Markdown, `{member}` for the newcomer, `{server}` for the server name, and `<#CHANNEL_ID>` for channel mentions. Clear the field to restore the default. The post includes the member’s avatar. **Welcome message cleanup** removes the welcome post when that member leaves.

### Points and levels

Enable **Points** in **Feature switches** and select its **Settings** button to configure it. Members can check activity rates and limits under **Point rules → Activity awards**.

- **Reputation reactions** award points to the author of someone else’s eligible post. Set the channels, maximum post age, and points per Unicode emoji, custom emoji, or custom emoji ID. A post needs an attachment or an embed. **Set reputation cap** limits the total positive points one person can give per post across all reactions. Zero removes the cap. Removing a reaction within the award’s time limit reverses its points.
- In **Activity awards**, set points for posting, sharing images or videos, and reacting to other members’ posts in configured text channels, announcement channels, and threads. A media post can earn both the message and media awards, which share a cooldown per member. Reactions have a separate cap per post and each emoji earns points once. Activity awards and the showcase use the same media rules.
- **Levels and roles** sets thresholds, the point types that count, and the roles for each level. Both point types count by default. With stacking off, members keep the role for the highest qualifying level that has one. Use **Recalculate roles** after changing the rules. The leaderboard ranks members by reputation and offers Top 10, Top 25, Top 50, and Top 100.
- **Reputation announcements** sets channels for level and role notices and detailed reputation point updates. Either type of points can trigger level and role announcements.
- Share your current level from **My points**, or use **Share milestone** on your level-up announcement. An administrator can open `/points`, use **View a member**, and select **Share level milestone** to share that member’s current level.
- **Adjust points** shows a member’s two balances and sets the selected one. Uncheck **Post reputation update** to skip the detailed reputation update for that adjustment.

### Reaction roles

Under **Reaction roles → Manage posts**, choose **Publish post** to create a message or **Edit post** to select and edit one Leonof sent. You can also use **Edit group post** from a group. Saving an older embed updates it in place to Components V2 and keeps its groups.

Under **Manage groups → Create group**, select the channel and post. Choose whether members can keep one or several roles and whether removing a reaction removes its role. Open the group to assign a role to each Unicode emoji. An emoji can belong to one group per post. Removing a group deletes its configuration. Members keep the roles they already received.

### Moderation

Set rules in **Moderation** and enable the feature. Administrators, bots, and webhook messages are exempt from automatic moderation. Blocked content and reactions are excluded from Leonof’s points, reaction roles, and showcase handling. If several rules match, Leonof uses the strongest action.

- **Message spam** blocks the next message after a member reaches the limit in a rolling window. **Channel spam** triggers when the member reaches the configured number of distinct channels. **Reaction spam** blocks the next reaction after the limit is reached. Set a limit to zero to turn the rule off.
- **Content blocklist** checks messages and edits for case-insensitive terms or phrases, one per line. Set one action for the whole list.
- For spam and blocked content, choose **Remove only**, **Kick**, or **Timeout**. All three remove the offending message or reaction. Set the duration for timeouts.
- **Link policy** checks HTTP and HTTPS links, `www.` links, and Discord invites, including edits. Links to messages in the same server are exempt. For other links, allowlist mode requires each link to match a rule, and blocklist mode blocks a message if any link matches. Enter domains or Python regular expressions, one per line. Domain rules include subdomains. Expressions match the extracted URL. Link violations delete the message.
- **Allow Discord media links** is checked by default. In allowlist mode, it permits links to Discord attachments with common image or video file extensions. In blocklist mode, configured rules apply to these links.
- **Allow common GIF and image links** is off by default. In allowlist mode, it permits supported media and share links from Imgur, Klipy, Tenor, and GIPHY, plus direct Reddit image links from `i.redd.it` and `preview.redd.it`. Other links in the same message still need to pass the link policy.
- Regex checks time out after half a second. If a check times out, Leonof applies the domain rules and treats URLs that needed regex evaluation as unmatched.

Use **Ban by Discord ID** to ban a user who has not joined. Select **Moderation** in the activity log settings to record actions.

Use **Moderate member** in Moderation to remove a post, warn a member, or do both. Supply a message ID from the current channel or a message link from this server to remove the selected member’s post and the reputation and posting or media activity points they earned from it. Leave **Warn member** unchecked for a quiet removal, or check it to post a public warning with a mention of the member and an optional note.

The `/moderate` command has the same options. Select a `member` and provide `message_id` for quiet removal, set `warn` to `True` for a public warning, or do both. The optional `note` appears below the warning. A warning goes to the post’s channel if you supply a post, or the current channel otherwise. Post removal details go to the moderator privately. Both actions require **Manage Messages** in the target channel. Administrators can use quiet removal on another administrator’s post, except one by the server owner.

### Leonof activity log

Enable **Leonof activity log** and select a text or announcement channel hidden from `@everyone`. Leonof needs permission to view the channel and send messages there. Use Discord’s channel permissions to grant access to staff and other bots. Use **Choose actions to log** to select what Leonof records. Each entry starts with the feature name. Turn the switch off to pause logging and keep its settings.

In **Edit notifications**, choose a role and the logged features that should mention it. Role mentions are off by default. The role must be mentionable or Leonof must have **Mention Everyone** in the log channel. Moderators can set that channel to **Mentions** in their Discord notification settings to receive only mention alerts.

### Scheduled messages

Enable **Scheduled messages** in **Feature switches** to send posts. Open its settings to create, edit, pause, or delete a post. Pick a text or announcement channel and a one-time, daily, or weekly schedule. Enter the date and 24-hour time, for example `2027-01-15 18:30 America/New_York`. Omit the time zone for UTC. Repeating posts keep their local time across daylight-saving changes. The schedule shows **Starts** in the configured time zone and the next send in your time.

**Roles to ping** appends the selected roles to the end of the message, on the same line when the formatting allows it. Roles must be mentionable or Leonof needs **Mention Everyone** in that channel. **Preview message** shows a draft or saved post privately without sending pings.

Turning the feature off pauses delivery across the server. On re-enable, recurring posts resume at the next scheduled time and missed one-time posts show as **Skipped**. Servers with existing schedules keep the feature enabled on upgrade. While the feature is on, Leonof sends at most one overdue post per schedule after downtime. A failed send pauses that schedule and shows the reason in its settings.

### Paid prompts

Enable **Currency and shop** and **Paid prompts** in **Feature switches**. Set the channel and reply window in **Edit prompt delivery**. In **Edit prompt schedule**, choose how many weeks between posts, which weekdays are allowed, and the daily posting hours and time zone. Leonof saves one random time per period and skips missed posting windows.

Use **Add prompt** to enter the text, reply requirement, participation payout, and optional winner prize. Choose any reply, text, an image or video, or text plus an image or video. Media follows the same rules as activity awards and the showcase. A winner prize can be currency, a collectible, or both. Open a queued prompt to preview, edit, remove, or move it to the front. Use **Edit title** to set the heading on the prompt and its result. A blank title uses **Paid prompt**.

Members can find an active prompt from **Paid prompts** under **Currency** on the dashboard, or reply in the Discord thread attached to the prompt. At the deadline, Leonof checks for qualifying replies that are still present and pass moderation. Each qualifying member receives the participation payout once. The result appears on the original post, and payouts appear in **My wallet**.

To include a series in collectible draws, select a non-unique series in **Manage shop** and choose **Enable drops**. Published unlisted collectibles can be drawn. Drafts are excluded. At close, Leonof picks a qualifying member who hasn’t won a drop during the prompt’s closing week (starting Monday at 00:00 UTC) and has at least one eligible collectible missing. Leonof draws from that member’s missing items and adds the prize to **My collection**. If nobody qualifies for a collectible, a configured currency prize can still be awarded. Drops count toward series progress and roles. An administrator can remove a drop from a member’s collection.

Disabling Paid prompts hides the member dashboard shortcut and pauses new posts. Use **Refresh dashboard** in `/admin` to update an existing published dashboard. An open prompt still finishes on schedule. In `/admin` under **Paid prompts**, use **Stop prompt** to cancel rewards and mark the original post as stopped, or **Delete prompt** to cancel rewards and remove the original post. You can also delete the post from the stopped prompt’s details.

While currency is disabled, expired prompts wait for settlement. Failed posts and settlement errors appear in **Paid prompts** settings for an admin to review. Settings export includes the schedule and channel, while queues and results stay in their original server.

### Showcase

Enable the showcase in **Feature switches**, then choose source channels, a results destination, and a Unicode or server emoji. The first round opens after setup. The default schedule resets Monday at 00:00 UTC, with a minimum of three votes. **Edit schedule** sets the interval in days, time, time zone, and weekday for whole-week intervals. Schedule edits take effect after the current round.

Leonof adds the voting emoji to posts with image or video attachments, direct media links that Discord recognizes, or animated `gifv` embeds with a video URL. At round close, Leonof counts one vote per member per post and ignores votes from bots and the author. The highest count wins, with earlier posts breaking ties. Each winner gets a separate announcement with media and a link to the original post.

In **Edit winners**, choose **One per eligible channel** to enable **Announce in each winning channel**. With that option on, Leonof posts each result in the winning post’s channel and needs permission to send messages in every eligible channel. Otherwise, announcements go to the results channel selected in **Edit channels**.

**Start round now** opens a waiting round, and **Include earlier posts** extends a shortened round back toward the scheduled start. Neither goes before the end of the latest round with a recorded winner. Members can vote on those earlier posts by adding the emoji. Changing the voting emoji requires `RESET` and voids the current round. Disabling the showcase also ends the round. After downtime, Leonof closes the overdue round and adds its emoji to eligible posts it missed in the current round.

Enable **Scheduled messages** in **Feature switches**, then open **Showcase → Reminder settings**. Set how many hours before voting closes to post a reminder and optionally choose a role to ping. With one winner overall, choose the results channel (the default) or all eligible channels. With one winner per eligible channel, set the timing and role separately for each channel you want to remind. Leonof posts in that channel.

Reminders show how many hours are left, which posts are eligible, any winner rewards, and the voting emoji. If you select a role, Leonof pings it in each channel that gets the reminder. Manage or disable reminders in Showcase settings. A reminder is skipped if its scheduled time falls before the round opens or while Scheduled messages is off.

In **Edit voting**, set the minimum votes and optional reputation and currency awards. Currency must be enabled when the round closes. Leonof credits the award after publishing the announcement and records the currency in wallet history. To award reputation for votes as well, configure the same emoji under **Reputation reactions**. Use **Preview winner** with a message link and sample vote count to preview the announcement privately.

If a shared results channel is removed, select a new one in the showcase settings. Pending announcements for the shared channel go to its replacement. If Leonof can still read the old channel, it checks for an earlier announcement first.

Use **Publish showcase rules** to post the current rules in the results channel or another text or announcement channel. Select **Publish and pin** to pin the post. Leonof needs **Pin Messages** in that channel. Publish an updated post after changing the rules.

### Currency and shop

Enable **Currency and shop** and set the name and symbol in **Currency settings**. The default is Double Dollars (`$$`). Members can claim payday from **My wallet**, `/payday`, or a published dashboard with a claim button.

Turning off **Currency and shop** hides its sections on the private dashboard and blocks member access through slash commands, published dashboard buttons, and existing dashboard views. Leonof keeps wallet balances and collectible ownership so members can use them again when the feature is enabled.

- **Edit payday** sets the base amount, reset hour (0–23), and time zone. The default reset is midnight UTC. A base amount of zero turns off payday.
- **Activity points for full bonus** adds up to five currency units based on points earned in the previous payday window. Leonof rounds down to whole units. With a threshold of 50, 30 points earn three units and 50 or more earn five. A threshold of zero turns off the bonus.
- **Payday announcements** and **Shop announcements** are optional channel settings for claims and purchases. Both the private payday confirmation and the announcement show base pay and the activity bonus. The private confirmation also shows your wallet balance. Purchase posts show the collectible with its owner badge when Leonof can attach the artwork. For a collectible in a series, **Shop this series** opens that series in the shop.
- Open **My wallet** with `/wallet` or from the dashboard to see your balance and transactions. **Gift currency** sends a whole amount to another member after confirmation. Administrators can use **Adjust currency** to add or remove currency.
- Use `/admin` → **Currency and shop** → **Revert payday** to review and undo a member’s latest payday claim. Leonof deducts the allowance and its activity bonus, records the reversal in wallet history, and lets the member claim payday again. Timed bonus payouts have their own revert controls. The member needs enough currency in their wallet to return the original payday payout.

#### Timed bonuses

Open **Currency and shop → Timed bonuses** in `/admin` and choose **Create bonus**. Enter the title, description, payout per member, and opening and closing times. Use `YYYY-MM-DD HH:MM` in UTC, or add a time zone such as `America/New_York`. For example, `2026-12-25 00:00 America/New_York` through `2027-01-02 00:00 America/New_York` includes all of New Year’s Day.

Choose **Share bonus** to post an upcoming or open bonus in a channel, with an optional role ping. **View bonus** opens the current details even if the bonus was edited after the post. You can also edit or cancel a bonus from the same admin page. Cancelling closes claims immediately and keeps prior payouts in wallet history.

Claiming payday also collects open, unclaimed timed bonuses. Eligibility uses the time you claim payday. You can also claim each bonus once from **Timed bonuses** in `/wallet` or `/payday`, or through a shared post. Currency must be enabled. Timed bonuses work even if you already claimed payday that day or the daily allowance is zero.

Leonof reports timed bonus payouts in the configured **Payday announcements** channel. Bonuses collected with payday appear in the same announcement.

To pay a bonus on a member’s behalf, open the bonus in `/admin` and use **Choose a member to grant this bonus**. Confirm **Grant bonus** to credit their wallet and record the claim. Admins can grant bonuses before or after the claim window for bonuses that haven’t been cancelled. You can undo the grant using the same steps as any other claim.

To undo a claim, open the bonus in `/admin` and select the member under **Choose a member to revert their bonus claim**. Confirm **Revert bonus claim** to deduct the original payout and record the reversal in wallet history. The member can claim again while the bonus is open. If their balance is below the original payout, the claim stays in place.

#### Collectibles

1. Under **Manage shop**, add an item with a title, image, and price. Descriptions are optional. Use **Edit item** to attach a role. Saving an included role also queues it for current owners whose copies have no included role. To apply an already configured role to those owners, save the item again.
2. Use **Edit series** to set the collection name, series number, and collectible number. Collectible 2 in series 1 of Best Players displays `BestPlayers-01-02`. Renaming the collection updates its collectible IDs. Clear all three fields to make the item standalone. Rendered artwork shows the collectible name, with the ID below it for items in a series.
3. New collectibles are drafts. Use **Publish series** to list the drafts in the series or **Publish item** for a standalone item. Unlisting an item hides it from the shop and keeps existing ownership. Use **List item** to relist it.
4. Use **Delete item** to permanently remove a collectible that nobody owns. Later items in the same series move down one number. Deleting a published item also removes it from series progress. Past purchases and refunds remain in wallet history.

A member can buy one copy of a listed item. The purchase confirmation shows the wallet balance before and after payment. **Unique in this server** limits each collectible in a series to one owner across the server. That owner can use **Gift collectible** to transfer it and its purchase receipt. **Edit Unique badge** in Currency settings sets the Unicode emoji on unique collectibles. The default is ✨, and a blank value shows the text alone.

**Shop** opens a list of series with listed item counts, average prices, progress, and completion rewards. Each series has a rounded stack showing up to three listed collectibles. It sorts by the creation order of each series’ earliest published item, newest series first. Use **Filter by collection** to narrow the list or sort by average price in either direction. **Shop this series** opens that series’ items. **Back to all series** returns to the full list, or **Back to collection** returns to the list filtered by collection. **All items** opens the full item view with individual price sorting, including items outside a series. The shop averages listed prices to the nearest whole currency unit. **Manage shop** and shared previews include drafts and unlisted items in their averages.

**My collection** previews use up to 1,280 pixels on the longest side of the artwork. **View artwork** opens a larger, private card with the title and collectible ID at the lower left. Personalized cards show the owner’s display name, username, and user ID at the upper right. The detail view uses up to 2,400 pixels on the longest side of the artwork, or up to 1,500 × 2,100 for a portrait crop, depending on the source and Discord’s attachment limit. Choose **View original** for the original upload, including its animation when present. Listed originals are available to shop visitors, unlisted originals to their owners, and drafts to administrators.

In **Manage shop** and **My collection**, use **Filter by collection**, then **Filter by series**. The admin filters include drafts and unlisted items. **View in my collection** jumps straight to an owned collectible. Select a series to see progress and rewards once in its summary. Use **Share series progress** to choose a channel and add an optional message. The post includes a **Shop this series** button. Unlisting a published item keeps it in the total, and drafts are excluded. **My collection** also shows a separate count of unique collectibles you own.

In **Manage shop**, filter to a non-unique series and use **Edit completion role** to choose an optional role. Leonof grants it to members who own every published item in the series, including members who already completed it. If a member no longer qualifies, they keep the role only while another collectible or completed series grants it. Leonof checks for role updates every 30 seconds.

Use **Edit completion bonus** to set a one-time currency award for buying the last published item needed to complete the series. Set the amount to zero to disable it. The award applies to future qualifying purchases and appears in wallet history, the purchase confirmation, and shop announcements if configured. Making a series unique clears its completion rewards.

**Share** lets you pick a destination and add an optional comment. Share an owned item right after purchase or from **My collection**. The post puts your comment first and shows the collectible as a thumbnail with your display name, Discord username, and user ID on the artwork. You can also share a listed item you don’t own from **Shop**. Both posts include **Shop this series** for items in a series and **Open shop** for standalone items. If you own every published item in a series, use **Share series milestone** in **My collection**. The milestone shows the configured completion role and the bonus you received, when applicable, and includes **Shop this series**.

Under **Edit series**, **5:7 portrait crop** gives the series a consistent aspect ratio. The default uses the original proportions. Set horizontal alignment to left, center, or right and vertical alignment to top, center, or bottom when uploading or in **Edit artwork**. Cropping uses the stored original and renders animated artwork as a still image.

Under **Manage shop**, use **Default effects** to set gloss, drop shadow, perspective tilt, and rotation for named collections. Filter by collection and use **Collection effects** to override each setting. Gloss accepts 0 to 100, with zero turning it off. The gentle drop shadow is on by default. X tilt tips the top or bottom, and Y tilt tips the left or right. Tilt accepts whole degrees from −25 to 25. Rotation accepts −180 to 180, with positive angles rotating clockwise. Blank numbers and **Use default** inherit the shop settings. Effects render from the stored artwork and use a still frame for animated images.

**Share series preview** posts a series to a text or announcement channel. **Fanned layout** is the default and shows up to 10 cards. **Grid** shows up to 20 cards in rows of five. Preview totals include drafts and unlisted items. The preview shows the configured completion rewards. To ping a role, use the optional role picker or include `<@&ROLE_ID>` in the message text. Leonof gathers those pings at the end of the message. **Shop this series** opens the private shop filtered to that series.

In **Manage collections**, choose a member and a collectible, then select **Remove without refund** or **Remove and refund**. Refunds go to the original buyer, including after a gift. Reserve item and series roles for collectibles. Leonof rejects roles used by reaction roles or levels and retries failed role changes. Members can also use **Claim role** from their collection for individual item roles.

#### Import a series

Use **Manage shop → Import series**. Upload a ZIP with one UTF-8 CSV file and the collectible artwork. The `image` column gives the path from the ZIP root. Choose the collection, series number, and ownership setting in the form. For an existing series, use its current ownership setting and unused collectible numbers.

```csv
number,title,description,price,image,horizontal_alignment,vertical_alignment
1,First item,A short description,10,01.webp,left,top
2,Second item,,10,artwork/02.png,center,bottom
```

Required headers are `number`, `title`, `price`, and `image`. Headers are case-insensitive and allow spaces in place of underscores. Description and alignment columns may be blank or omitted. Alignment defaults to center.

Use JPEG, PNG, WebP, or GIF. Each ZIP can contain up to 50 items, with limits of 32 MiB each for the ZIP and total image size, and 256 KiB for the CSV. Individual uploads also follow Discord’s file size limit. Imported items start as drafts. If the import stops partway through, remove the rows Leonof reports as imported before retrying.

#### Collectible battles

Open **Currency and shop → Collectible battles** in the admin dashboard. Enable battles, select a text channel, and set the minimum number of votes and whether to reveal voter names. Leonof needs permission to view the channel, send messages, read message history, attach files, and create and post in public threads. To keep discussion in threads, turn off **Send Messages** for members in the battle channel and allow **Send Messages in Threads**. [Discord thread permissions](https://docs.discord.com/developers/topics/permissions#inherited-permissions-threads)

In **Edit battle settings**, select an optional **Role to ping** when an automatic or paid manual battle starts. Make the role mentionable or give Leonof permission to mention all roles in the battle channel. Test battles and skip notices are silent.

A purchase opts in a member who hasn’t set a battle preference. Members can join or leave from **My collection**, and later purchases respect that choice. Admins can use **Opt in member** even while battles are disabled.

In **My collection**, open **Choose battle cards** to select the eligible cards on each page, or use **Exclude from battles** and **Allow in battles** on a card. Existing and newly acquired cards are eligible by default, including gifts. Card choices apply to future automatic and paid manual battles. Joining battles and the server’s eligibility rules still apply.

In **Edit battle schedule**, check **Schedule automatic battles** and set the interval in days, start time, and **Allowed start days (UTC)**. The default is daily at midnight UTC with all days allowed. If the next draw falls on an excluded day, Leonof moves it to the next allowed day and counts the next interval from that draw. Voting lasts 24 hours for each configured day in the interval. For a daily weekday schedule, Friday’s vote closes Saturday and the next draw starts Monday.

Use **Start next battle now** on any day if no battle is open. An early battle gets the configured voting duration, capped at the next scheduled draw. If there’s no valid matchup, the scheduled draw stays in place. Schedule edits preserve any open battle’s voting deadline.

While voting is open, **Edit voting deadline** changes when the current battle closes. Enter `YYYY-MM-DD HH:MM` in UTC or add a time zone after the time. The new deadline must be in the future and at or before the next draw if automatic battles are enabled. Leonof updates the original battle post and keeps the existing votes.

Use **Edit eligible collections** to limit automatic draws to specific collections. Leave it blank to allow all collections and standalone items. Leonof chooses two opted-in members who currently own different eligible items. It counts appearances in the last 10 posted battles, or as many battles as there are eligible members if that number is higher. It favors members with fewer appearances, then those who have waited longest. It breaks ties by favoring members who have never faced each other or faced each other longest ago.

After picking the members, Leonof prefers two collectibles making their battle debut, then one. Among equally fresh options, it favors collectibles that have never faced each other. Remaining ties are random. Test battles do not affect the draw. If Leonof cannot find a valid matchup, it posts a skip notice in the battle channel without pinging anyone.

Use **Start a paid battle** to choose two opted-in members, two different eligible collectibles they own by ID or exact title, and a voting duration in seconds. **Start a test battle** lets you pair two server members with any two distinct collectibles. A server can have one open battle at a time.

The matchup image uses the server’s collectible effects and collection overrides, with larger views in the discussion thread. The thread posts use the same details as shared collectibles, including the collectible ID, Unique badge, included role, and **Shop this series** where available. The owner badge appears when the participant owns the collectible.

In **Edit battle prizes**, set the winner’s prize for scheduled and paid manual battles. Set it to zero to disable prizes. Leonof pays at most one battle prize per server per day, resetting at midnight UTC. **Max payouts per member** caps payouts during the configured rolling window. Set the cap to zero to turn it off. Members who reach a cap can still enter and win. Test battles, ties, and battles below the minimum vote count do not pay out. Prize and member-cap changes apply to newly opened battles.

Members can cast one vote before the deadline. Click the other collectible’s button to switch votes, or use **Remove vote** to withdraw your vote. Participants can vote in test battles. In other battles, voting is open to members outside the matchup. The battle post updates the total number of votes about every 15 seconds and reveals the score when voting closes. Leonof updates the original heading with the winner or tie and shows the payout outcome below. The battle post tells voters whether their names will be listed in the thread. Prizes appear in the winner’s wallet history.

Open **Battle results** from the member dashboard to rank collectibles or server members by wins. Use **My results** or select a server member to see wins and appearances for each collectible they entered. The rankings include completed scheduled and manual prize battles regardless of payout. Ties and rounds below the vote minimum count as appearances.
