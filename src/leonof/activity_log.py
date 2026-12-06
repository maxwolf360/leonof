import discord
from aiohttp import ClientError

from leonof.messages import message_view
from leonof.util import logger


LOG_FEATURES = {
    "moderation": "Moderation",
    "welcome": "Welcome messages",
    "reaction_roles": "Reaction roles",
    "points": "Member point adjustments",
    "reputation": "Reputation reactions",
    "activity": "Activity awards",
    "leveling": "Levels and roles",
    "currency": "Currency",
    "collectibles": "Collectibles",
    "dashboard": "Dashboard post",
    "scheduled_messages": "Scheduled messages",
    "showcase": "Showcase",
}


def log_channel(guild, channel_id):
    channel = guild.get_channel(channel_id)
    bot_member = guild.me
    if not isinstance(channel, discord.TextChannel) or bot_member is None:
        raise ValueError("Choose a text or announcement channel in this server.")
    permissions = channel.permissions_for(bot_member)
    if not (permissions.view_channel and permissions.send_messages):
        raise ValueError("Leonof needs to view the activity log channel and send messages there.")

    for role in guild.roles:
        if role.tags and role.tags.bot_id == bot_member.id:
            continue
        role_permissions = channel.permissions_for(role)
        if role_permissions.view_channel and not role_permissions.administrator:
            raise ValueError("Choose a channel that only server administrators and Leonof can view.")
    for target, overwrite in channel.overwrites.items():
        if isinstance(target, discord.Role) or target.id == bot_member.id or not overwrite.view_channel:
            continue
        member = guild.get_member(target.id)
        if member is None or not member.guild_permissions.administrator:
            raise ValueError("Choose a channel that only server administrators and Leonof can view.")
    return channel


async def log_activity(bot, guild, feature, text):
    extension = bot.guild_settings.get(guild.id, {}).get("panel")
    settings = extension.settings if extension else {}
    channel_id = settings.get("channel_id")
    if not settings.get("enabled") or channel_id is None or feature not in settings["features"]:
        return

    try:
        channel = log_channel(guild, channel_id)
        entry = " ".join(text.splitlines())
        await channel.send(view=message_view(f"**{LOG_FEATURES[feature]}** · {entry}"),
                           allowed_mentions=discord.AllowedMentions.none())
    except (ValueError, discord.HTTPException, ClientError, TimeoutError) as error:
        logger.warning(f"Could not send activity log to channel {channel_id} in guild {guild.id}: {error}")
