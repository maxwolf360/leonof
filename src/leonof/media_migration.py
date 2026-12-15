import asyncio

import discord
from aiohttp import ClientError

from leonof.collectible_media import save_collectible_media
from leonof.messages import DISCORD_MESSAGE_URL
from leonof.util import logger


async def channel_media_items(db, *, limit=None):
    cursor = await db.execute(
        "SELECT guild_id, item_id, image FROM shop_items WHERE image LIKE %s ORDER BY guild_id, item_id LIMIT %s",
        ("https://%/channels/%", limit),
    )
    return await cursor.fetchall()


def gallery_image(message):
    for component in message.components:
        if isinstance(component, discord.Container):
            for child in component.children:
                if isinstance(child, discord.MediaGalleryComponent) and child.items:
                    return child.items[0].media
    return None


async def migrate_media(db, media_dir, token):
    items = await channel_media_items(db)
    if not items:
        logger.info("No collectible media needs migration.")
        return 0

    migrated = 0
    channels = {}
    async with discord.Client(intents=discord.Intents.none()) as client:
        await client.login(token)
        for guild_id, item_id, link in items:
            try:
                match = DISCORD_MESSAGE_URL.fullmatch(link)
                if match is None or int(match[1]) != guild_id:
                    raise ValueError("Invalid media message link for this guild.")
                channel_id, message_id = int(match[2]), int(match[3])
                if channel_id not in channels:
                    channels[channel_id] = await client.fetch_channel(channel_id)
                channel = channels[channel_id]
                if not isinstance(channel, discord.TextChannel) or channel.guild.id != guild_id:
                    raise ValueError("The media channel is not a text channel in this guild.")
                message = await channel.fetch_message(message_id)
                media = gallery_image(message)
                if (message.author.id != client.user.id or media is None or media.attachment_id is None
                        or not media.url.startswith("https://")):
                    raise ValueError("The storage message has no Leonof gallery image.")
                # Gallery media on fetched messages has no connection state for AssetMixin.read().
                data = await client.http.get_from_cdn(media.url)
                key = await asyncio.to_thread(save_collectible_media, media_dir, guild_id, data)
                changed = await db.execute(
                    "UPDATE shop_items SET image = %s WHERE guild_id = %s AND item_id = %s AND image = %s",
                    (key, guild_id, item_id, link),
                )
                if changed.rowcount != 1:
                    raise ValueError("The collectible changed during migration.")
                migrated += 1
            except (ValueError, OSError, discord.DiscordException, ClientError) as error:
                logger.error(f"Could not migrate media for collectible {item_id} in guild {guild_id}: {error}")

    remaining = len(items) - migrated
    logger.info(f"Migrated {migrated:,} collectible images. {remaining:,} failed.")
    return int(remaining > 0)
