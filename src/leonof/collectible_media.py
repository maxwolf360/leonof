import asyncio
from functools import lru_cache
from io import BytesIO
from mimetypes import guess_extension

import discord
from PIL import Image, ImageDraw

from leonof.collectibles import (
    ARTWORK_FORMAT, DEFAULT_UNIQUE_BADGE_EMOJI, MAX_ARTWORK_PIXELS, SERIES_PREVIEW_CELL,
    card_font, collectible_id, encode_artwork, render_collectible_artwork, render_collectible_face,
    render_series_preview, shop_series_stack,
)
from leonof.media import media_path, read_media, save_media
from leonof.util import logger


# Leave room for components and multipart overhead within Discord's message limit.
COLLECTIBLE_UPLOAD_BUDGET = 24 * 1024 * 1024
IMAGE_EXTENSIONS = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp", "GIF": ".gif"}


def collectible_image_extension(data, *, zip_import=False):
    with Image.open(BytesIO(data)) as image:
        extension = IMAGE_EXTENSIONS.get(image.format)
        if extension is None and not zip_import:
            mime_type = Image.MIME.get(image.format, "")
            if mime_type.startswith("image/"):
                extension = guess_extension(mime_type)
        if not extension:
            return None
        if zip_import:
            if image.width * image.height > MAX_ARTWORK_PIXELS:
                return None
            image.load()
        else:
            image.verify()
        return extension


def save_collectible_media(media_dir, guild_id, data):
    try:
        extension = collectible_image_extension(data)
    except (OSError, SyntaxError, Image.DecompressionBombError):
        raise ValueError("The media is not a readable image.") from None
    if extension is None:
        raise ValueError("The media is not a supported image format.")
    return save_media(media_dir, guild_id, data, extension)


def collectible_owner(member):
    display_name = " ".join(member.display_name.split())
    return f"@{display_name}", member.name, f"ID {member.id}"


def artwork_options(item):
    return dict(
        name=item["title"], crop=item.get("crop_artwork", False),
        alignment=(item.get("horizontal_alignment", "center"), item.get("vertical_alignment", "center")),
        gloss=item.get("gloss", 0), tilt_x=item.get("tilt_x", 0), tilt_y=item.get("tilt_y", 0),
        drop_shadow=item.get("drop_shadow", True), rotation=item.get("rotation", 0),
    )


async def load_collectible_image(
    media_dir, guild_id, item, owner=None, *, unique=False, unique_emoji=DEFAULT_UNIQUE_BADGE_EMOJI,
    budget=COLLECTIBLE_UPLOAD_BUDGET, shop_preview=False, detail=False,
):
    if budget <= 0:
        return None

    def prepare():
        key = item["image"]
        image = read_media(media_dir, guild_id, key)
        stem = f"collectible-{item['item_id']}"
        rendered = render_collectible_artwork(
            image, collectible_id(item), owner, unique=unique, unique_emoji=unique_emoji,
            shop_preview=shop_preview, detail=detail, budget=budget, **artwork_options(item),
        )
        if rendered is not None and len(rendered) <= budget:
            return discord.File(BytesIO(rendered), filename=f"{stem}.{ARTWORK_FORMAT.lower()}")
        if owner is None and rendered is None and len(image) <= budget:
            return discord.File(BytesIO(image), filename=f"{stem}.{key.rsplit('.', 1)[1]}")
        return None

    try:
        return await asyncio.to_thread(prepare)
    except (OSError, ValueError) as error:
        logger.warning(f"Could not load image for collectible {item['item_id']} in guild {guild_id}: {error}")
        return None


def collectible_original(media_dir, guild_id, item, *, budget):
    path = media_path(media_dir, guild_id, item["image"])
    if path.stat().st_size > budget:
        raise ValueError("The original exceeds your Discord upload limit. The rendered artwork is still available.")
    filename = f"collectible-{item['item_id']}-original{path.suffix}"
    return discord.File(path, filename=filename, description=item["title"])


def composite_card(media_dir, guild_id, item, *, size, unique_emoji):
    width = min(size[0], size[1] * 5 // 7)
    image = render_collectible_face(
        read_media(media_dir, guild_id, item["image"]), collectible_id(item), item.get("owner"),
        unique=item.get("unique_series", False), unique_emoji=unique_emoji,
        size=size, portrait_size=(width, width * 7 // 5), still=True, **artwork_options(item),
    )
    if image is not None:
        image.thumbnail(size, Image.Resampling.LANCZOS)
    return image


async def load_series_preview(media_dir, guild_id, items, *, unique_emoji, budget, layout="grid"):
    def prepare():
        width, height = SERIES_PREVIEW_CELL
        thumbnails = []
        for item in items:
            try:
                image = composite_card(media_dir, guild_id, item, size=(width - 24, height - 24),
                                       unique_emoji=unique_emoji)
            except (OSError, ValueError, Image.DecompressionBombError):
                image = None
            if image is None:
                raise ValueError(f"Could not render artwork for {collectible_id(item)}.")
            thumbnails.append(image)
        return render_series_preview(thumbnails, layout=layout, budget=budget)

    preview = await asyncio.to_thread(prepare)
    if preview.getbuffer().nbytes > budget:
        preview.close()
        raise ValueError("The series preview exceeds this server’s upload limit.")
    return discord.File(preview, filename=f"series-preview.{ARTWORK_FORMAT.lower()}")


@lru_cache(maxsize=64)
def render_shop_series_preview(media_dir, guild_id, sources):
    return shop_series_stack((read_media(media_dir, guild_id, key), alignment) for key, alignment in sources).getvalue()


async def load_shop_series_preview(media_dir, guild_id, items):
    selected = sorted(items, key=lambda item: item["collectible_number"])[:3]
    if not selected:
        return None
    sources = tuple(
        (item["image"], (item["horizontal_alignment"], item["vertical_alignment"]) if item["crop_artwork"] else None)
        for item in selected
    )
    item_id = selected[0]["item_id"]
    try:
        preview = await asyncio.to_thread(render_shop_series_preview, media_dir, guild_id, sources)
    except (OSError, ValueError, Image.DecompressionBombError) as error:
        logger.warning(f"Could not load a shop series preview for collectible {item_id} in guild {guild_id}: {error}")
        return None
    return discord.File(BytesIO(preview), filename=f"series-{item_id}-preview.{ARTWORK_FORMAT.lower()}")


def render_battle_preview(images, *, budget):
    preview = Image.new("RGBA", (1116, 660))
    for face, center in zip(images, (255, 861)):
        if face is not None:
            preview.alpha_composite(face, (center - face.width // 2, (preview.height - face.height) // 2))
    font = card_font(36, 630)
    ImageDraw.Draw(preview).text((preview.width // 2, preview.height // 2), "VS.", font=font, anchor="mm",
                                 fill="white", stroke_width=3, stroke_fill="#20232c")
    return encode_artwork(preview, budget=budget)


async def load_battle_collectible(media_dir, guild_id, item, *, budget):
    return await load_collectible_image(
        media_dir, guild_id, item, owner=item.get("owner"), unique=item.get("unique_series", False),
        unique_emoji=item.get("unique_emoji", DEFAULT_UNIQUE_BADGE_EMOJI), budget=budget,
    )


async def load_battle_preview(media_dir, guild, items):
    budget = min(guild.filesize_limit, COLLECTIBLE_UPLOAD_BUDGET)

    def prepare():
        images = []
        for item in items:
            try:
                face = composite_card(media_dir, guild.id, item, size=(480, 630),
                                      unique_emoji=item.get("unique_emoji", DEFAULT_UNIQUE_BADGE_EMOJI))
            except (OSError, ValueError, Image.DecompressionBombError) as error:
                logger.warning(f"Could not load battle artwork for item {item['item_id']} in guild {guild.id}: {error}")
                face = None
            images.append(face)
        return render_battle_preview(images, budget=budget) if any(images) else None

    try:
        preview = await asyncio.to_thread(prepare)
    except (OSError, ValueError, Image.DecompressionBombError) as error:
        logger.warning(f"Could not render a battle preview in guild {guild.id}: {error}")
        return None
    if preview is None:
        return None
    if preview.getbuffer().nbytes <= budget:
        return discord.File(preview, filename=f"battle.{ARTWORK_FORMAT.lower()}")
    preview.close()
    return None
