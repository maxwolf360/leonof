from importlib.resources import files
from io import BytesIO

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps, features


INTER_FONT = files("leonof").joinpath("fonts", "Inter-VariableFont_opsz,wght.ttf")
CARD_FORMAT = "WEBP" if features.check("webp") else "PNG"
THUMBNAIL_SIZE = (1024, 1024)
MAX_ARTWORK_PIXELS = 32_000_000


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


def draw_badge(overlay, labels, font_size, *, top=False, left_aligned=False, area_width=None):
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
        width = max(right - left for _, _, (left, _, right, _) in rows) + 2 * pad_x
        height = sum(bottom - upper for _, _, (_, upper, _, bottom) in rows) + gap * (len(rows) - 1) + 2 * pad_y
        if (width + 2 * margin <= area_width and height + 2 * margin <= overlay.height) or font_size == 1:
            break
        font_size -= 1

    x = margin if left_aligned else overlay.width - margin - width
    y = margin if top else overlay.height - margin - height
    badge = Image.new("RGBA", (width, height), (12, 16, 24))
    badge.putalpha(rounded_mask(badge.size, round(height * 0.3), opacity=175))
    draw = ImageDraw.Draw(badge)
    line_y = pad_y
    for label, font, (_, upper, right, bottom) in rows:
        draw.text((width - pad_x - right, line_y - upper), label, font=font, fill="white")
        line_y += bottom - upper + gap
    overlay.alpha_composite(badge, (x, y))
    return font_size


def render_collectible_card(artwork, label=None, owner=None, *, unique=False):
    try:
        with Image.open(BytesIO(artwork)) as source:
            if (not owner and getattr(source, "is_animated", False)) or source.width * source.height > MAX_ARTWORK_PIXELS:
                return None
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

    if label or owner:
        overlay = Image.new("RGBA", card.size)
        owner_size = max(1, round(edge * 0.029))
        if label:
            label_size = draw_badge(overlay, (label,), max(1, round(edge * 0.065)))
            owner_size = min(owner_size, max(1, int(label_size * 0.53)))
        if owner:
            owner_width = width * 3 // 4 if unique else None
            owner_size = draw_badge(overlay, owner, owner_size, top=True, area_width=owner_width)
            if unique:
                draw_badge(overlay, ("✨ Unique",), owner_size, top=True, left_aligned=True)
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
