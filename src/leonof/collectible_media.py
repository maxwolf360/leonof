import asyncio
from io import BytesIO
from mimetypes import guess_extension, guess_type
from urllib.parse import urlsplit

import discord
from aiohttp import ClientError
from PIL import Image

from leonof.collectibles import (
    ARTWORK_FORMAT, DEFAULT_UNIQUE_BADGE_EMOJI, collectible_id, render_collectible_artwork, render_series_preview,
    series_preview_thumbnail,
)
from leonof.messages import message_from_link
from leonof.util import logger


# Leave room for components and multipart overhead within Discord's message limit.
COLLECTIBLE_UPLOAD_BUDGET = 24 * 1024 * 1024


def collectible_image_filename(filename, content_type, *, stem="collectible-image"):
    content_type = (content_type or "").partition(";")[0].strip().lower()
    if content_type in ("", "application/octet-stream"):
        content_type = guess_type(filename)[0] or ""
    if not content_type.startswith("image/"):
        raise ValueError("Upload an image file.")
    return f"{stem}{guess_extension(content_type) or ''}"


def stored_collectible_media(message):
    # Discord returns component media separately from the message's attachments.
    for component in message.components:
        if not isinstance(component, discord.Container):
            continue
        for child in component.children:
            if isinstance(child, discord.MediaGalleryComponent) and child.items:
                return child.items[0].media
    return None


def collectible_owner(member):
    display_name = " ".join(member.display_name.split())
    return f"@{display_name}", member.name, f"ID {member.id}"


async def load_collectible_image(bot, guild, item, owner=None, *, unique=False, unique_emoji=DEFAULT_UNIQUE_BADGE_EMOJI,
                                 budget=COLLECTIBLE_UPLOAD_BUDGET):
    link = item["image"]
    if not link.startswith("https://discord.com/channels/"):
        return None
    try:
        post = await message_from_link(guild, link)
        media = stored_collectible_media(post)
        if (post.author.id != bot.user.id or media is None or media.attachment_id is None
                or not media.url.startswith("https://")):
            raise ValueError("The storage message has no Leonof gallery image.")
        stem = f"collectible-{item['item_id']}"
        filename = collectible_image_filename(urlsplit(media.url).path, media.content_type, stem=stem)
        # discord.py does not bind a connection state to media parsed from message components.
        image = await bot.http.get_from_cdn(media.url)
        rendered = await asyncio.to_thread(
            render_collectible_artwork, image, collectible_id(item), owner, unique=unique, unique_emoji=unique_emoji,
            crop=item.get("crop_artwork", False),
            alignment=(item.get("horizontal_alignment", "center"), item.get("vertical_alignment", "center")),
            gloss=item.get("gloss", False), tilt_x=item.get("tilt_x", 0), tilt_y=item.get("tilt_y", 0),
            diffuse_shadow=item.get("diffuse_shadow", False), rotation=item.get("rotation", 0),
        )
        if rendered is not None:
            image = rendered
            filename = f"{stem}.{ARTWORK_FORMAT.lower()}"
        if (owner and rendered is None) or len(image) > budget:
            return media.url
        return discord.File(BytesIO(image), filename=filename)
    except (ValueError, discord.DiscordException, ClientError, TimeoutError) as error:
        logger.warning(f"Could not load collectible image at {link}: {error}")
        return None


async def load_series_preview(bot, guild, items, *, unique_emoji, budget, layout="grid", series_total=None):
    thumbnails = []
    for item in items:
        image = await load_collectible_image(bot, guild, item, unique=item["unique_series"], unique_emoji=unique_emoji)
        if not isinstance(image, discord.File):
            raise ValueError(f"Could not load artwork for {collectible_id(item)}.")
        try:
            thumbnails.append(await asyncio.to_thread(series_preview_thumbnail, image.fp.read()))
        except (OSError, ValueError, Image.DecompressionBombError):
            raise ValueError(f"Could not render artwork for {collectible_id(item)}.") from None
        finally:
            image.close()
    preview = await asyncio.to_thread(
        render_series_preview, thumbnails, layout=layout, series_total=series_total, budget=budget,
    )
    if preview.getbuffer().nbytes > budget:
        raise ValueError("The series preview exceeds this server’s upload limit.")
    return discord.File(preview, filename=f"series-preview.{ARTWORK_FORMAT.lower()}")
