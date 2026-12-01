from importlib.resources import files
from io import BytesIO

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps


INTER_FONT = files("leonof").joinpath("fonts", "Inter-VariableFont_opsz,wght.ttf")
THUMBNAIL_SIZE = (1024, 1024)
MAX_ARTWORK_PIXELS = 32_000_000


def collectible_id(item):
    name = item.get("collection_name")
    if name:
        return f"{name.replace(' ', '')}-{item['series_number']:02d}-{item['collectible_number']:02d}"
    return None


def add_badge(image, label):
    scale = min(image.size)
    margin = round(scale * 0.035)
    font_size = max(1, round(scale * 0.065))
    font_data = INTER_FONT.read_bytes()
    while True:
        font = ImageFont.truetype(BytesIO(font_data), size=font_size)
        font.set_variation_by_axes([14, 200])  # Optical size, weight
        left, top, right, bottom = font.getbbox(label)
        pad_x, pad_y = round(font_size * 0.55), round(font_size * 0.35)
        width = right - left + 2 * pad_x
        height = bottom - top + 2 * pad_y
        if width + 2 * margin <= image.width or font_size == 1:
            break
        font_size -= 1

    x = image.width - margin - width
    y = image.height - margin - height
    overlay = Image.new("RGBA", image.size)
    draw = ImageDraw.Draw(overlay)
    draw.rounded_rectangle(
        (x, y, x + width - 1, y + height - 1),
        radius=round(height * 0.3),
        fill=(12, 16, 24, 175),
    )
    draw.text((x + pad_x - left, y + pad_y - top), label, font=font, fill="white")
    return Image.alpha_composite(image, overlay)


def render_collectible_card(artwork, label=None):
    try:
        with Image.open(BytesIO(artwork)) as source:
            if getattr(source, "is_animated", False) or source.width * source.height > MAX_ARTWORK_PIXELS:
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

    if label:
        card = add_badge(card, label)

    # Draw the corner mask at 3× resolution for smooth edges.
    mask = Image.new("L", (width * 3, height * 3))
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, mask.width - 1, mask.height - 1), radius=radius * 3, fill=255,
    )
    card.putalpha(mask.resize(card.size, Image.Resampling.LANCZOS))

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
    result.save(output, format="PNG")
    return output.getvalue()
