import asyncio
from functools import lru_cache
from io import BytesIO
from mimetypes import guess_extension

import discord
from PIL import Image, ImageDraw, ImageFont

from leonof.collectibles import (
    ARTWORK_FORMAT, DEFAULT_UNIQUE_BADGE_EMOJI, INTER_FONT, MAX_ARTWORK_PIXELS, collectible_id,
    render_collectible_artwork, render_series_preview, series_preview_thumbnail,
)
from leonof.media import read_media, save_media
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


async def load_collectible_image(
    media_dir, guild_id, item, owner=None, *, unique=False, unique_emoji=DEFAULT_UNIQUE_BADGE_EMOJI,
    budget=COLLECTIBLE_UPLOAD_BUDGET, shop_preview=False,
):
    def prepare():
        key = item["image"]
        image = read_media(media_dir, guild_id, key)
        stem = f"collectible-{item['item_id']}"
        rendered = render_collectible_artwork(
            image, collectible_id(item), owner, name=item["title"], unique=unique, unique_emoji=unique_emoji,
            crop=item.get("crop_artwork", False),
            alignment=(item.get("horizontal_alignment", "center"), item.get("vertical_alignment", "center")),
            gloss=item.get("gloss", 0), tilt_x=item.get("tilt_x", 0), tilt_y=item.get("tilt_y", 0),
            drop_shadow=item.get("drop_shadow", True), rotation=item.get("rotation", 0),
            shop_preview=shop_preview,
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


async def load_series_preview(media_dir, guild_id, items, *, unique_emoji, budget, layout="grid", series_total=None):
    thumbnails = []
    for item in items:
        image = await load_collectible_image(
            media_dir, guild_id, item, unique=item["unique_series"], unique_emoji=unique_emoji,
        )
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


@lru_cache(maxsize=64)
def render_shop_series_preview(media_dir, guild_id, sources, series_total):
    thumbnails = [
        series_preview_thumbnail(
            read_media(media_dir, guild_id, key), size=(300, 420) if alignment else (330, 420), alignment=alignment,
        )
        for key, alignment in sources
    ]
    return render_series_preview(
        thumbnails, layout="fan", series_total=series_total, max_size=(640, 640), fan_spacing=0.26, lossless=True,
    ).getvalue()


async def load_shop_series_preview(media_dir, guild_id, items):
    selected = sorted(items, key=lambda item: item["collectible_number"])[:3]
    sources = tuple(
        (item["image"], (item["horizontal_alignment"], item["vertical_alignment"]) if item["crop_artwork"] else None)
        for item in selected
    )
    item_id = selected[0]["item_id"]
    try:
        preview = await asyncio.to_thread(render_shop_series_preview, media_dir, guild_id, sources, len(items))
    except (OSError, ValueError, Image.DecompressionBombError) as error:
        logger.warning(f"Could not load a shop series preview for collectible {item_id} in guild {guild_id}: {error}")
        return None
    return discord.File(BytesIO(preview), filename=f"series-{item_id}-preview.{ARTWORK_FORMAT.lower()}")


def render_battle_preview(images):
    preview = Image.new("RGBA", (1116, 660))
    for data, center in zip(images, (255, 861)):
        if data is not None:
            face = series_preview_thumbnail(data, size=(480, 630))
            preview.alpha_composite(face, (center - face.width // 2, (preview.height - face.height) // 2))
    font = ImageFont.truetype(BytesIO(INTER_FONT.read_bytes()), 36)
    ImageDraw.Draw(preview).text((preview.width // 2, preview.height // 2), "VS.", font=font, anchor="mm",
                                 fill="white", stroke_width=3, stroke_fill="#20232c")
    output = BytesIO()
    options = {"quality": 85} if ARTWORK_FORMAT == "WEBP" else {}
    preview.save(output, format=ARTWORK_FORMAT, **options)
    output.seek(0)
    return output


async def load_battle_collectible(media_dir, guild_id, item, *, budget):
    return await load_collectible_image(
        media_dir, guild_id, item, owner=item.get("owner"), unique=item.get("unique_series", False),
        unique_emoji=item.get("unique_emoji", DEFAULT_UNIQUE_BADGE_EMOJI), budget=budget,
    )


async def load_battle_preview(media_dir, guild, items):
    images = []
    budget = min(guild.filesize_limit, COLLECTIBLE_UPLOAD_BUDGET)
    for item in items:
        file = await load_battle_collectible(media_dir, guild.id, item, budget=budget)
        try:
            images.append(file.fp.getvalue() if file is not None else None)
        finally:
            if file is not None:
                file.close()
    if not any(images):
        return None
    try:
        preview = await asyncio.to_thread(render_battle_preview, images)
    except (OSError, ValueError, Image.DecompressionBombError) as error:
        logger.warning(f"Could not render a battle preview in guild {guild.id}: {error}")
        return None
    if preview.getbuffer().nbytes <= budget:
        return discord.File(preview, filename=f"battle.{ARTWORK_FORMAT.lower()}")
    preview.close()
    return None
