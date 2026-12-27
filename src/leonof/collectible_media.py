import asyncio
from collections import OrderedDict
from functools import lru_cache
from heapq import nsmallest
from io import BytesIO
from mimetypes import guess_extension
from threading import Lock

import discord
from PIL import Image, ImageDraw

from leonof.collectibles import (
    ARTWORK_FORMAT, DEFAULT_UNIQUE_BADGE_EMOJI, MAX_ARTWORK_PIXELS, SERIES_PREVIEW_FACE_SIZE,
    card_font, collectible_id, encode_artwork, render_collectible_artwork, render_collectible_face,
    render_series_preview, series_fan_offsets, shop_series_stack,
)
from leonof.media import media_path, read_media, save_media
from leonof.util import logger


# Leave room for components and multipart overhead within Discord's message limit.
COLLECTIBLE_UPLOAD_BUDGET = 24 * 1024 * 1024
IMAGE_EXTENSIONS = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp", "GIF": ".gif"}


class _RenderedArtworkCache:
    def __init__(self, byte_limit=16 * 1024 * 1024, entry_limit=128):
        self.entries = OrderedDict()
        self.byte_limit = byte_limit
        self.entry_limit = entry_limit
        self.size = 0
        self.lock = Lock()

    def get(self, key):
        with self.lock:
            data = self.entries.get(key)
            if data is not None:
                self.entries.move_to_end(key)
            return data

    def put(self, key, data):
        if len(data) > self.byte_limit:
            return
        with self.lock:
            previous = self.entries.pop(key, None)
            if previous is not None:
                self.size -= len(previous)
            self.entries[key] = data
            self.size += len(data)
            while self.size > self.byte_limit or len(self.entries) > self.entry_limit:
                _, evicted = self.entries.popitem(last=False)
                self.size -= len(evicted)


_rendered_artwork = _RenderedArtworkCache()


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
    budget=COLLECTIBLE_UPLOAD_BUDGET, shop_preview=False, collection_preview=False, detail=False,
):
    if budget <= 0:
        return None

    def prepare():
        key = item["image"]
        path = media_path(media_dir, guild_id, key)
        source = path.stat()
        stem = f"collectible-{item['item_id']}"
        filename = f"{stem}.{ARTWORK_FORMAT.lower()}"
        label = collectible_id(item)
        options = artwork_options(item)
        # A tight upload budget can change the encoded image. Keep that variant separate.
        cache_key = (
            path, source.st_mtime_ns, source.st_ctime_ns, source.st_size, label, tuple(owner) if owner else None,
            unique, unique_emoji, shop_preview, collection_preview, detail, budget, tuple(options.items()),
        )
        cached = _rendered_artwork.get(cache_key)
        if cached is not None:
            return discord.File(BytesIO(cached), filename=filename)

        image = path.read_bytes()
        rendered = render_collectible_artwork(
            image, label, owner, unique=unique, unique_emoji=unique_emoji,
            shop_preview=shop_preview, collection_preview=collection_preview, detail=detail, budget=budget,
            **options,
        )
        if rendered is not None and len(rendered) <= budget:
            _rendered_artwork.put(cache_key, rendered)
            return discord.File(BytesIO(rendered), filename=filename)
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


def composite_card(media_dir, guild_id, item, *, size, unique_emoji, extra_rotation=0, fit_after_transform=True):
    width = min(size[0], size[1] * 5 // 7)
    options = artwork_options(item)
    options["rotation"] += extra_rotation
    image = render_collectible_face(
        read_media(media_dir, guild_id, item["image"]), collectible_id(item), item.get("owner"),
        unique=item.get("unique_series", False), unique_emoji=unique_emoji,
        size=size, portrait_size=(width, width * 7 // 5), still=True, **options,
    )
    if image is not None and fit_after_transform:
        image.thumbnail(size, Image.Resampling.LANCZOS)
    return image


async def load_series_preview(media_dir, guild_id, items, *, unique_emoji, budget, layout="grid"):
    def prepare():
        thumbnails = []
        fanned = layout == "fan"
        offsets = series_fan_offsets(len(items)) if fanned else (0,) * len(items)
        for item, offset in zip(items, offsets):
            try:
                image = composite_card(
                    media_dir, guild_id, item, size=SERIES_PREVIEW_FACE_SIZE, unique_emoji=unique_emoji,
                    extra_rotation=16 * offset, fit_after_transform=not fanned,
                )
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
    selected = nsmallest(3, items, key=lambda item: item["collectible_number"])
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
