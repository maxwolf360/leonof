from datetime import UTC, datetime, timedelta
from hashlib import sha256
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import discord
from aiohttp import ClientError
from discord.ext import tasks
from psycopg import Error
from psycopg.rows import dict_row

from leonof.activity_log import log_activity
from leonof.messages import message_view
from leonof.util import logger


FREQUENCIES = {"once": "One-time", "daily": "Daily", "weekly": "Weekly"}
SKIPPED_WHILE_DISABLED = "Skipped while Scheduled messages was off."


def scheduled_enabled_settings(enabled):
    return {"enabled": enabled, "enabled_since": discord.utils.utcnow() if enabled else None}


def parse_schedule_time(value):
    parts = value.split()
    if len(parts) not in (2, 3):
        raise ValueError("Enter a date, time, and optional time zone, such as 2027-01-15 18:30 America/New_York.")
    try:
        starts_at = datetime.strptime(" ".join(parts[:2]), "%Y-%m-%d %H:%M")
    except ValueError:
        raise ValueError("Use YYYY-MM-DD HH:MM and a 24-hour time.") from None
    try:
        zone = ZoneInfo(parts[2] if len(parts) == 3 else "UTC")
    except (ValueError, ZoneInfoNotFoundError):
        raise ValueError("Use a time zone like America/New_York, Europe/London, or UTC.") from None
    return starts_at, zone.key


def next_send(starts_at, time_zone, frequency, now):
    zone = ZoneInfo(time_zone)
    first = starts_at.replace(tzinfo=zone).astimezone(UTC)
    if first > now:
        return first
    if frequency == "once":
        return None

    days = 1 if frequency == "daily" else 7
    elapsed = (now.astimezone(zone).date() - starts_at.date()).days
    candidate = starts_at + timedelta(days=max(0, elapsed // days) * days)
    due = candidate.replace(tzinfo=zone).astimezone(UTC)
    if due <= now:
        due = (candidate + timedelta(days=days)).replace(tzinfo=zone).astimezone(UTC)
    return due


def scheduled_post_text(body, role_ids):
    mentions = " ".join(f"<@&{role_id}>" for role_id in role_ids)
    return f"{body.rstrip()} {mentions}" if mentions else body


def delivery_channel(guild, channel_id, role_ids):
    channel = guild.get_channel(channel_id)
    if not isinstance(channel, discord.TextChannel) or guild.me is None:
        raise ValueError("Choose a text or announcement channel in this server.")
    permissions = channel.permissions_for(guild.me)
    if not (permissions.view_channel and permissions.send_messages):
        raise ValueError("Leonof needs permission to view and send messages in the selected channel.")
    for role_id in role_ids:
        role = guild.get_role(role_id)
        if role is None or role.is_default():
            raise ValueError("Choose roles from this server that can be pinged.")
        if not (role.mentionable or permissions.mention_everyone):
            raise ValueError(f"Leonof cannot ping <@&{role_id}> in the selected channel.")
    return channel


class ScheduledMessages:
    def __init__(self, bot, guild_locks, showcase):
        self.bot = bot
        self.db = bot.db
        self.guild_locks = guild_locks
        self.showcase = showcase

    async def settings(self, guild_id):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute("SELECT * FROM scheduled_messages_settings WHERE guild_id = %s", (guild_id,))
            return await cur.fetchone() or {"enabled": False, "enabled_since": None}

    async def list(self, guild_id):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                "SELECT * FROM scheduled_messages WHERE guild_id = %s ORDER BY schedule_id",
                (guild_id,),
            )
            return await cur.fetchall()

    async def get(self, guild_id, schedule_id):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                "SELECT * FROM scheduled_messages WHERE guild_id = %s AND schedule_id = %s",
                (guild_id, schedule_id),
            )
            return await cur.fetchone()

    async def save(self, guild_id, schedule_id, channel_id, body, role_ids, starts_at, time_zone, frequency, next_at):
        values = (channel_id, body, role_ids, starts_at, time_zone, frequency, next_at)
        if schedule_id is None:
            await self.db.execute(
                """INSERT INTO scheduled_messages
                   (channel_id, body, role_ids, starts_at, time_zone, frequency, next_at, guild_id)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                (*values, guild_id),
            )
        else:
            cur = await self.db.execute(
                """UPDATE scheduled_messages SET channel_id = %s, body = %s, role_ids = %s, starts_at = %s,
                   time_zone = %s, frequency = %s, next_at = %s, last_error = NULL
                   WHERE guild_id = %s AND schedule_id = %s""",
                (*values, guild_id, schedule_id),
            )
            if not cur.rowcount:
                raise ValueError("That scheduled message was deleted.")

    async def set_paused(self, guild_id, schedule_id, paused):
        message = await self.get(guild_id, schedule_id)
        if message is None or message["next_at"] is None:
            raise ValueError("This scheduled message has no pending send.")
        next_at = message["next_at"]
        if not paused and message["frequency"] != "once":
            next_at = next_send(message["starts_at"], message["time_zone"], message["frequency"], discord.utils.utcnow())
        await self.db.execute(
            """UPDATE scheduled_messages SET paused = %s, next_at = %s, last_error = NULL
               WHERE guild_id = %s AND schedule_id = %s""",
            (paused, next_at, guild_id, schedule_id),
        )

    async def delete(self, guild_id, schedule_id):
        await self.db.execute(
            "DELETE FROM scheduled_messages WHERE guild_id = %s AND schedule_id = %s",
            (guild_id, schedule_id),
        )

    @tasks.loop(seconds=15)
    async def dispatch(self):
        try:
            await self.send_due()
            await self.send_showcase_reminders()
        except Error:
            logger.exception("Could not check scheduled messages")

    @dispatch.before_loop
    async def wait_until_ready(self):
        await self.bot.wait_until_ready()

    async def send_due(self):
        cur = await self.db.execute(
            """SELECT guild_id, schedule_id FROM scheduled_messages
               JOIN scheduled_messages_settings USING (guild_id)
               WHERE enabled AND NOT paused AND next_at <= now() ORDER BY next_at""",
        )
        for guild_id, schedule_id in await cur.fetchall():
            guild = self.bot.get_guild(guild_id)
            if guild is not None and not guild.unavailable:
                async with self.guild_locks[guild_id]:
                    await self.send_one(guild, schedule_id)

    async def send_showcase_reminders(self):
        for guild_id, scope in await self.showcase.due_reminders():
            guild = self.bot.get_guild(guild_id)
            if guild is None or guild.unavailable:
                continue
            async with self.guild_locks[guild_id]:
                reminder = await self.showcase.claim_reminder(guild_id, scope)
                if reminder is None:
                    continue
                body = self.showcase.reminder_text(guild, scope, reminder)
                if body is None:
                    continue
                role_id = reminder["role_id"]
                role_ids = [role_id] if role_id is not None else []
                destinations = [reminder["channel_id"]]
                if scope == "overall" and reminder["all_eligible"]:
                    destinations = list(dict.fromkeys(reminder["source_channels"]))
                due = reminder["ends_at"].timestamp()
                for destination in destinations:
                    try:
                        post = await self.deliver(guild, destination, body, role_ids,
                                                  f"showcase/{guild_id}/{scope}/{destination}/{due}")
                    except (ValueError, discord.HTTPException, ClientError, TimeoutError) as error:
                        logger.warning(f"Could not send showcase reminder in guild {guild_id}, "
                                       f"channel {destination}: {error}")
                        await log_activity(self.bot, guild, "showcase", f"Could not send reminder in <#{destination}>.")
                    else:
                        await log_activity(self.bot, guild, "showcase",
                                           f"Sent reminder in <#{destination}> · [Message]({post.jump_url})")

    async def deliver(self, guild, channel_id, body, role_ids, nonce_key):
        channel = delivery_channel(guild, channel_id, role_ids)
        mentions = discord.AllowedMentions(
            roles=[discord.Object(id=role_id) for role_id in role_ids],
            users=False, everyone=False, replied_user=False,
        )
        nonce = sha256(nonce_key.encode()).hexdigest()[:25]
        return await channel.send(view=message_view(scheduled_post_text(body, role_ids)),
                                  allowed_mentions=mentions, nonce=nonce)

    async def send_one(self, guild, schedule_id):
        settings = await self.settings(guild.id)
        if not settings["enabled"]:
            return
        message = await self.get(guild.id, schedule_id)
        now = discord.utils.utcnow()
        if message is None or message["paused"] or message["next_at"] is None or message["next_at"] > now:
            return

        due = message["next_at"]
        enabled_since = settings["enabled_since"]
        skipped = enabled_since is not None and due < enabled_since
        next_at = next_send(message["starts_at"], message["time_zone"], message["frequency"],
                            enabled_since if skipped else now)
        last_error = "The last delivery could not be confirmed."
        if skipped:
            last_error = SKIPPED_WHILE_DISABLED if next_at is None else None
        # Claim this occurrence before sending so a restart cannot repeat the ping.
        cur = await self.db.execute(
            """UPDATE scheduled_messages SET next_at = %s, last_error = %s
               WHERE guild_id = %s AND schedule_id = %s AND next_at = %s AND NOT paused
                 AND EXISTS (SELECT 1 FROM scheduled_messages_settings
                             WHERE guild_id = %s AND enabled AND enabled_since IS NOT DISTINCT FROM %s)""",
            (next_at, last_error, guild.id, schedule_id, due, guild.id, enabled_since),
        )
        if not cur.rowcount or skipped:
            return

        channel_id = message["channel_id"]
        try:
            post = await self.deliver(guild, channel_id, message["body"], message["role_ids"],
                                      f"{guild.id}/{schedule_id}/{due.timestamp()}")
        except (ValueError, discord.HTTPException, ClientError, TimeoutError) as error:
            reason = (str(error) if isinstance(error, ValueError)
                      else "Discord could not confirm delivery. Check the channel before resuming.")
            await self.db.execute(
                """UPDATE scheduled_messages SET paused = true, next_at = %s, last_error = %s
                   WHERE guild_id = %s AND schedule_id = %s""",
                (due, reason, guild.id, schedule_id),
            )
            logger.warning(f"Scheduled message {schedule_id} in guild {guild.id} paused after a delivery failure: {error}")
            await log_activity(self.bot, guild, "scheduled_messages",
                               f"Paused schedule {schedule_id} after a delivery failure in <#{channel_id}>.")
        else:
            await self.db.execute(
                "UPDATE scheduled_messages SET last_error = NULL WHERE guild_id = %s AND schedule_id = %s",
                (guild.id, schedule_id),
            )
            await log_activity(self.bot, guild, "scheduled_messages",
                               f"Sent schedule {schedule_id} in <#{channel_id}> · [Message]({post.jump_url})")
