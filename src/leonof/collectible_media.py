import asyncio
from io import BytesIO
from mimetypes import guess_extension, guess_type
from urllib.parse import urlsplit

import discord
from aiohttp import ClientError

from leonof.collectibles import CARD_FORMAT, DEFAULT_UNIQUE_BADGE_EMOJI, collectible_id, render_collectible_card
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
        card = await asyncio.to_thread(
            render_collectible_card, image, collectible_id(item), owner, unique=unique, unique_emoji=unique_emoji,
            crop=item.get("crop_artwork", False),
            alignment=(item.get("horizontal_alignment", "center"), item.get("vertical_alignment", "center")),
        )
        if card is not None:
            image = card
            filename = f"{stem}.{CARD_FORMAT.lower()}"
        if (owner and card is None) or len(image) > budget:
            return media.url
        return discord.File(BytesIO(image), filename=filename)
    except (ValueError, discord.DiscordException, ClientError, TimeoutError) as error:
        logger.warning(f"Could not load collectible image at {link}: {error}")
        return None
