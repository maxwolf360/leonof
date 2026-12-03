import discord
import psycopg
import re

from datetime import datetime, timezone
from discord.ext import commands
from leonof.activity_log import log_activity
from leonof.messages import message_view
from leonof.util import LeonofGuildMember, logger
from psycopg import sql
from psycopg.rows import DictRow, dict_row


DEFAULT_WELCOME_MESSAGE = "Welcome {member} to **{server}**!"
WELCOME_MESSAGE_LIMIT = 4000


def welcome_text(template, member):
    values = {"member": member.mention, "server": discord.utils.escape_markdown(member.guild.name)}
    return re.sub(r"\{(member|server)\}", lambda match: values[match[1]], template or DEFAULT_WELCOME_MESSAGE)


class Welcome(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.name = "welcome"

    # Listeners

    @commands.Cog.listener()
    async def on_member_join(self, member):
        guild_id = member.guild.id
        extension = self.bot.guild_settings.get(guild_id, {}).get(self.name)
        settings = extension.settings if extension else {}
        if settings.get("enabled") and settings["channel_id"]:
            # Make sure we have a guild member record for the author
            leonof_guild_member = LeonofGuildMember(
                db=self.bot.db,
                member=member,
                guild=member.guild
            )
            await leonof_guild_member.async_init()
            channel = self.bot.get_channel(settings["channel_id"])
            if not channel:
                channel = await self.bot.fetch_channel(settings["channel_id"])
            if channel:
                text = welcome_text(settings.get("message_template"), member)
                if len(text) > WELCOME_MESSAGE_LIMIT:
                    logger.warning(f"Welcome message exceeded the length limit in guild {guild_id}. Using the default.")
                    text = welcome_text(None, member)
                message = await channel.send(
                    view=message_view(text, thumbnail=member.display_avatar.url),
                    allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, users=[member]),
                )
                if settings["prune"] == 1:
                    welcome_messages = WelcomeMessages(db=self.bot.db)
                    await welcome_messages.create(
                        message_id=message.id,
                        member_id=member.id,
                        guild_id=guild_id,
                        channel_id=channel.id
                    )
                await log_activity(self.bot, member.guild, "welcome", f"Welcomed {member.mention} in {channel.mention}.")
            else:
                logger.warning(f"Couldn't find welcome channel ID for guild {guild_id}")

    @commands.Cog.listener()
    async def on_raw_member_remove(self, payload):
        guild_id = payload.guild_id
        extension = self.bot.guild_settings.get(guild_id, {}).get(self.name)
        settings = extension.settings if extension else {}
        if settings.get("enabled") and settings["prune"]:
            guild = self.bot.get_guild(guild_id)
            if not guild:
                guild = await self.bot.fetch_guild(guild_id)
            # Make sure we have a guild member record for the author
            leonof_guild_member = LeonofGuildMember(
                db=self.bot.db,
                member=payload.user,
                guild=guild
            )
            await leonof_guild_member.async_init()
            messages = WelcomeMessages(db=self.bot.db)
            message_record = await messages.read(
                member_id=payload.user.id,
                guild_id=guild_id
            )
            if message_record:
                logger.debug(f"Deleting welcome message {message_record['welcome_message_id']} since member left guild {guild_id}")
                # Get channel and message, then delete
                channel = guild.get_channel(message_record["channel_id"])
                if not channel:
                    channel = await guild.fetch_channel(message_record["channel_id"])
                message = await channel.fetch_message(message_record["welcome_message_id"])
                if message:
                    await message.delete()
                    await log_activity(self.bot, guild, "welcome", f"Removed the welcome message for {payload.user.mention} "
                                       f"from {channel.mention}.")
                else:
                    logger.error(f"Couldn't find Discord message {message_record['welcome_message_id']} to delete")
            else:
                logger.debug(f"Couldn't find welcome message to remove for member {payload.user.id} and guild {guild_id}")
        else:
            logger.debug(f"Welcome extension or pruning is disabled for guild {guild_id}")


async def setup(bot):
    await bot.add_cog(Welcome(bot))


# Utility classes

class WelcomeMessages():
    """
    Database class for welcome messages table.
    """
    def __init__(self, db: psycopg.AsyncConnection):
        self.db = db
        self.table = "welcome_messages"

    async def create(self, message_id: int, member_id: int, guild_id: int, channel_id: int):
        logger.debug(f"Creating welcome message {message_id} in guild {guild_id} for member {member_id}")
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                sql.SQL("INSERT INTO {} (welcome_message_id, member_id, guild_id, channel_id, date) VALUES (%s, %s, %s, %s, %s)").format(
                    sql.Identifier(self.table)
                ),
                (message_id, member_id, guild_id, channel_id, datetime.now(tz=timezone.utc))
            )

    async def read(self, member_id: int, guild_id: int) -> DictRow | None:
        logger.debug(f"Reading most recent welcome message for member {member_id} in guild {guild_id}")
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                sql.SQL("SELECT * FROM {} WHERE member_id = %s and guild_id = %s ORDER BY date DESC LIMIT 1").format(
                    sql.Identifier(self.table)
                ),
                (member_id, guild_id)
            )
            return await cur.fetchone()

    async def delete(self, member_id: int, guild_id: int):
        logger.debug(f"Deleting welcome message for member {member_id} in guild {guild_id}")
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                sql.SQL("DELETE FROM {} WHERE member_id = %s and guild_id = %s").format(
                    sql.Identifier(self.table)
                ),
                (member_id, guild_id)
            )
