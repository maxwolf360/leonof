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
    "battles": "Collectible battles",
    "dashboard": "Dashboard post",
    "scheduled_messages": "Scheduled messages",
    "paid_prompts": "Paid prompts",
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

    if channel.permissions_for(guild.default_role).view_channel:
        raise ValueError("Choose an activity log channel hidden from @everyone.")
    return channel


def log_ping_role(guild, role_id, channel=None):
    role = guild.get_role(role_id) if role_id is not None else None
    if role is None or role.is_default():
        return None
    if channel is not None and not (role.mentionable or channel.permissions_for(guild.me).mention_everyone):
        return None
    return role


async def log_activity(bot, guild, feature, text):
    extension = bot.guild_settings.get(guild.id, {}).get("panel")
    settings = extension.settings if extension else {}
    channel_id = settings.get("channel_id")
    if not settings.get("enabled") or channel_id is None or feature not in settings["features"]:
        return

    try:
        channel = log_channel(guild, channel_id)
        entry = " ".join(text.splitlines())
        mentions = discord.AllowedMentions.none()
        if feature in settings["ping_features"]:
            if role := log_ping_role(guild, settings["ping_role_id"], channel):
                entry = f"{role.mention} {entry}"
                mentions = discord.AllowedMentions(roles=[role], users=False, everyone=False, replied_user=False)
        await channel.send(view=message_view(f"**{LOG_FEATURES[feature]}:** {entry}"),
                           allowed_mentions=mentions)
    except (ValueError, discord.HTTPException, ClientError, TimeoutError) as error:
        logger.warning(f"Could not send activity log to channel {channel_id} in guild {guild.id}: {error}")
