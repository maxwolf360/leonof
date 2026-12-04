from functools import lru_cache
from importlib.resources import as_file, files
from io import BytesIO
from xml.sax.saxutils import escape

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps, features
from resvg_py import svg_to_bytes


INTER_FONT = files("leonof").joinpath("fonts", "Inter-VariableFont_opsz,wght.ttf")
EMOJI_FONT = files("leonof").joinpath("fonts", "Noto_Color_Emoji", "NotoColorEmoji-Regular.ttf")
DEFAULT_UNIQUE_BADGE_EMOJI = "✨"
CARD_FORMAT = "WEBP" if features.check("webp") else "PNG"
THUMBNAIL_SIZE = (1024, 1024)
PORTRAIT_SIZE = (700, 980)
HORIZONTAL_ALIGNMENT = {"left": 0.0, "center": 0.5, "right": 1.0}
VERTICAL_ALIGNMENT = {"top": 0.0, "center": 0.5, "bottom": 1.0}
MAX_ARTWORK_PIXELS = 32_000_000
SERIES_PREVIEW_LIMIT = 20
SERIES_FAN_LIMIT = 10
SERIES_PREVIEW_CELL = (384, 510)


def collectible_id(item):
    name = item.get("collection_name")
    if name:
        return f"{name.replace(' ', '')}-{item['series_number']:02d}-{item['collectible_number']:02d}"
    return None


def rounded_mask(size, radius, *, opacity=255):
    width, height = size
    # Draw at 3× resolution so the curved edges have smooth alpha transitions.
    mask = Image.new("L", (width * 3, height * 3))
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, mask.width - 1, mask.height - 1), radius=radius * 3, fill=opacity,
    )
    return mask.resize(size, Image.Resampling.LANCZOS)


@lru_cache(maxsize=128)
def badge_emoji_image(value):
    if not value:
        return None
    # This Noto font uses COLRv1. Render the glyph with resvg before compositing the card with Pillow.
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="384" height="256">'
        '<text x="16" y="176" font-family="Noto Color Emoji" font-size="128">'
        f"{escape(value)}</text></svg>"
    )
    with as_file(EMOJI_FONT) as font:
        encoded = svg_to_bytes(svg_string=svg, font_files=[str(font)], skip_system_fonts=True)
    with Image.open(BytesIO(encoded)) as image:
        bounds = image.getbbox()
        return image.crop(bounds) if bounds else None


def supports_badge_emoji(value):
    icon = badge_emoji_image(value)
    missing = badge_emoji_image("\U0010ffff")
    return icon is not None and (missing is None or (icon.size, icon.tobytes()) != (missing.size, missing.tobytes()))


def draw_badge(overlay, labels, font_size, *, top=False, left_aligned=False, area_width=None, icon=None):
    margin = round(min(overlay.size) * 0.035)
    area_width = overlay.width if area_width is None else area_width
    font_data = INTER_FONT.read_bytes()
    while True:
        rows = []
        for label, scale in zip(labels, (1, 0.72, 0.53)):
            size = max(1, int(font_size * scale))
            font = ImageFont.truetype(BytesIO(font_data), size=size)
            font.set_variation_by_axes([14, 400 if top else 200])  # Optical size, weight
            bounds = font.getbbox(label)
            rows.append((label, font, bounds))
        pad_x, pad_y = round(font_size * 0.55), round(font_size * 0.35)
        gap = round(font_size * 0.2)
        icon_width = font_size + gap if icon else 0
        text_width = max(right - left for _, _, (left, _, right, _) in rows)
        text_height = sum(bottom - upper for _, _, (_, upper, _, bottom) in rows) + gap * (len(rows) - 1)
        width = text_width + icon_width + 2 * pad_x
        height = max(text_height, font_size if icon else 0) + 2 * pad_y
        if (width + 2 * margin <= area_width and height + 2 * margin <= overlay.height) or font_size == 1:
            break
        font_size -= 1

    x = margin if left_aligned else overlay.width - margin - width
    y = margin if top else overlay.height - margin - height
    badge = Image.new("RGBA", (width, height), (12, 16, 24))
    badge.putalpha(rounded_mask(badge.size, round(height * 0.3), opacity=175))
    draw = ImageDraw.Draw(badge)
    line_y = (height - text_height) // 2
    for label, font, (_, upper, right, bottom) in rows:
        draw.text((width - pad_x - right, line_y - upper), label, font=font, fill="white")
        line_y += bottom - upper + gap
    if icon:
        symbol = icon.copy()
        symbol.thumbnail((font_size, font_size), Image.Resampling.LANCZOS)
        badge.alpha_composite(symbol, (pad_x + (font_size - symbol.width) // 2, (height - symbol.height) // 2))
    overlay.alpha_composite(badge, (x, y))
    return font_size


def render_collectible_card(artwork, label=None, owner=None, *, unique=False, unique_emoji=DEFAULT_UNIQUE_BADGE_EMOJI,
                            crop=False, alignment=("center", "center")):
    try:
        with Image.open(BytesIO(artwork)) as source:
            if source.width * source.height > MAX_ARTWORK_PIXELS:
                return None
            if not (owner or unique or crop) and getattr(source, "is_animated", False):
                return None
            if crop:
                horizontal, vertical = alignment
                card = ImageOps.fit(
                    ImageOps.exif_transpose(source).convert("RGBA"), PORTRAIT_SIZE, Image.Resampling.LANCZOS,
                    centering=(HORIZONTAL_ALIGNMENT[horizontal], VERTICAL_ALIGNMENT[vertical]),
                )
            else:
                source.thumbnail(THUMBNAIL_SIZE, Image.Resampling.LANCZOS)
                card = ImageOps.exif_transpose(source).convert("RGBA")
    except (OSError, Image.DecompressionBombError):
        return None

    width, height = card.size
    edge = min(width, height)
    radius = max(1, round(edge * 0.025))
    inset = round(edge * 0.02)
    if inset:
        edge_mask = Image.new("L", card.size, 255)
        ImageDraw.Draw(edge_mask).rounded_rectangle(
            (inset, inset, width - 1 - inset, height - 1 - inset),
            radius=max(0, radius - inset),
            fill=0,
        )
        edge_mask = edge_mask.filter(ImageFilter.GaussianBlur(inset))
        shade = Image.new("RGBA", card.size)
        shade.putalpha(edge_mask.point(lambda a: round(a * 0.4)))
        card = Image.alpha_composite(card, shade)

    if label or owner or unique:
        overlay = Image.new("RGBA", card.size)
        owner_size = max(1, round(edge * 0.029))
        if label:
            label_size = draw_badge(overlay, (label,), max(1, round(edge * 0.065)))
            owner_size = min(owner_size, max(1, int(label_size * 0.53)))
        if owner:
            owner_width = width * 3 // 4 if unique else None
            owner_size = draw_badge(overlay, owner, owner_size, top=True, area_width=owner_width)
        if unique:
            draw_badge(overlay, ("Unique",), owner_size, top=True, left_aligned=True,
                       icon=badge_emoji_image(unique_emoji))
        card = Image.alpha_composite(card, overlay)

    card.putalpha(rounded_mask(card.size, radius))

    blur = max(1, round(edge * 0.02))
    padding = 4 * blur
    size = (width + 2 * padding, height + 2 * padding)
    shadow = Image.new("L", size)
    shadow.paste(card.getchannel("A"), (padding, padding))
    shadow = shadow.filter(ImageFilter.GaussianBlur(blur)).point(lambda a: round(a * 0.35))

    result = Image.new("RGBA", size)
    result.putalpha(shadow)
    result.alpha_composite(card, (padding, padding))
    output = BytesIO()
    if CARD_FORMAT == "WEBP":
        result.save(output, format="WEBP", quality=85)
    else:
        result.save(output, format="PNG")
    return output.getvalue()


def series_preview_thumbnail(artwork):
    with Image.open(BytesIO(artwork)) as source:
        if source.width * source.height > MAX_ARTWORK_PIXELS:
            raise ValueError("Artwork is too large to preview.")
        card = ImageOps.exif_transpose(source).convert("RGBA")
    width, height = SERIES_PREVIEW_CELL
    card.thumbnail((width - 24, height - 24), Image.Resampling.LANCZOS)
    return card


def series_grid(cards):
    columns = min(4, len(cards))
    rows = (len(cards) + columns - 1) // columns
    width, height = SERIES_PREVIEW_CELL
    grid = Image.new("RGBA", (columns * width, rows * height))
    for index, card in enumerate(cards):
        row, column = divmod(index, columns)
        row_count = min(columns, len(cards) - row * columns)
        offset = (columns - row_count) * width // 2
        grid.alpha_composite(card, (offset + column * width + (width - card.width) // 2,
                                    row * height + (height - card.height) // 2))
    return grid


def series_fan(cards, remaining):
    middle = (len(cards) - 1) / 2
    step = round(max(card.width for card in cards) * (0.65 if len(cards) <= 5 else 0.46))
    layers = []
    for index, card in enumerate(cards):
        offset = (index - middle) / max(2, middle)
        angle = -16 * offset
        rotated = card.rotate(angle, Image.Resampling.BICUBIC, expand=True)
        left = index * step - rotated.width // 2
        top = round(48 * offset**2) - rotated.height // 2
        layers.append((rotated, left, top))

    if remaining:
        back = Image.new("RGBA", cards[-1].size)
        ImageDraw.Draw(back).rounded_rectangle(
            (0, 0, back.width - 1, back.height - 1), radius=18, fill="#23324a", outline="#7186a3", width=4,
        )
        back = back.rotate(-16 * middle / max(2, middle), Image.Resampling.BICUBIC, expand=True)
        _, x, y = layers[-1]
        layers[:0] = [(back, x + 13 * depth, y + 5 * depth) for depth in range(min(remaining, 4), 0, -1)]

    left = min(x for _, x, _ in layers)
    top = min(y for _, _, y in layers)
    right = max(x + card.width for card, x, _ in layers)
    bottom = max(y + card.height for card, _, y in layers)
    margin = 24
    preview = Image.new("RGBA", (right - left + 2 * margin, bottom - top + 2 * margin))
    for card, x, y in layers:
        preview.alpha_composite(card, (x - left + margin, y - top + margin))
    return preview


def add_series_counts(preview, series_total, collection_total, remaining):
    counts = f"{series_total:,} in this series  /  {collection_total:,} in the collection"
    if remaining:
        counts += f"  /  +{remaining:,} more"
    font_size = max(28, preview.width // 50)
    font = ImageFont.truetype(BytesIO(INTER_FONT.read_bytes()), size=font_size)
    badge_width = round(font.getlength(counts)) + 48
    badge_height = font_size + 26
    width = max(preview.width, badge_width + 32)
    result = Image.new("RGBA", (width, preview.height + badge_height + 24))
    result.alpha_composite(preview, ((width - preview.width) // 2, 0))
    center = width // 2
    top = preview.height + 8
    left = (width - badge_width) // 2
    draw = ImageDraw.Draw(result)
    draw.rounded_rectangle((left, top, left + badge_width, top + badge_height), radius=16, fill="#192438")
    draw.text((center, top + badge_height // 2), counts, font=font, fill="white", anchor="mm")
    return result


def render_series_preview(cards, *, layout="grid", series_total=None, collection_total=None, budget=None):
    if series_total is None:
        series_total = len(cards)
    if collection_total is None:
        collection_total = series_total
    remaining = series_total - len(cards)
    artwork = series_fan(cards, remaining) if layout == "fan" else series_grid(cards)
    preview = add_series_counts(artwork, series_total, collection_total, remaining)
    options = {"quality": 85} if CARD_FORMAT == "WEBP" else {}
    output = BytesIO()
    preview.save(output, format=CARD_FORMAT, **options)
    if budget is not None and output.tell() > budget:
        width, height = preview.size
        preview.thumbnail((width * 2 // 3, height * 2 // 3), Image.Resampling.LANCZOS)
        output.seek(0)
        output.truncate()
        preview.save(output, format=CARD_FORMAT, **options)
    output.seek(0)
    return output
