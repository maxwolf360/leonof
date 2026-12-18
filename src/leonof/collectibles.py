from functools import lru_cache
from importlib.resources import as_file, files
from io import BytesIO
from math import ceil, cos, exp, floor, pi, radians, sin
from xml.sax.saxutils import escape

from emoji import emoji_list
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps, features
from resvg_py import svg_to_bytes


INTER_FONT = files("leonof").joinpath("fonts", "Inter-VariableFont_opsz,wght.ttf")
EMOJI_FONT = files("leonof").joinpath("fonts", "Noto_Color_Emoji", "NotoColorEmoji-Regular.ttf")
DEFAULT_UNIQUE_BADGE_EMOJI = "✨"
ARTWORK_FORMAT = "WEBP" if features.check("webp") else "PNG"
THUMBNAIL_SIZE = (1024, 1024)
PORTRAIT_SIZE = (700, 980)
SHOP_THUMBNAIL_SIZE = (768, 768)
SHOP_PORTRAIT_SIZE = (550, 770)
HORIZONTAL_ALIGNMENT = {"left": 0.0, "center": 0.5, "right": 1.0}
VERTICAL_ALIGNMENT = {"top": 0.0, "center": 0.5, "bottom": 1.0}
MAX_ARTWORK_PIXELS = 32_000_000
MAX_GLOSS_INTENSITY = 100
MAX_TILT_DEGREES = 25
MAX_ROTATION_DEGREES = 180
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
    # This Noto font uses COLRv1. Render the glyph with resvg before compositing the artwork with Pillow.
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


def badge_text_parts(label):
    parts = []
    offset = 0
    for match in emoji_list(label):
        start, end = match["match_start"], match["match_end"]
        if label[end:end + 1] == "\ufe0e":
            continue
        if label[end:end + 1] == "\ufe0f":
            end += 1
        if offset < start:
            parts.append(label[offset:start])
        value = label[start:end]
        parts.append(badge_emoji_image(value) if supports_badge_emoji(value) else "?")
        offset = end
    if offset < len(label) or not parts:
        parts.append(label[offset:])
    return parts


def layout_badge_row(parts, font, size):
    runs, bounds = [], []
    advance = 0
    for part in parts:
        x = round(advance)
        if isinstance(part, str):
            y = 0
            left, top, right, bottom = font.getbbox(part, anchor="ls")
            advance += font.getlength(part)
        else:
            part = part.copy()
            part.thumbnail((size, size), Image.Resampling.LANCZOS)
            y = (font.getbbox("H", anchor="ls")[1] - part.height) // 2
            left, top, right, bottom = 0, y, part.width, y + part.height
            advance += part.width
        runs.append((part, x, y))
        bounds.append((x + left, top, x + right, bottom))
    left, top, right, bottom = zip(*bounds)
    return runs, (min(left), min(top), max(right), max(bottom))


def draw_badge(overlay, labels, font_size, *, top=False, left_aligned=False, area_width=None, icon=None,
               subtitle_size=None):
    margin = round(min(overlay.size) * 0.035)
    area_width = overlay.width if area_width is None else area_width
    font_data = INTER_FONT.read_bytes()
    lines = [badge_text_parts(label) for label in labels]
    while True:
        rows = []
        sizes = (font_size, int(font_size * 0.72), int(font_size * 0.53))
        if subtitle_size is not None:
            sizes = (font_size, min(subtitle_size, font_size - 1))
        for parts, size in zip(lines, sizes):
            size = max(1, size)
            font = ImageFont.truetype(BytesIO(font_data), size=size)
            font.set_variation_by_axes([14, 400 if top else 200])  # Optical size, weight
            runs, bounds = layout_badge_row(parts, font, size)
            rows.append((runs, font, bounds))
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
    for runs, font, (_, upper, right, bottom) in rows:
        for part, x_offset, y_offset in runs:
            position = (width - pad_x - right + x_offset, line_y - upper + y_offset)
            if isinstance(part, str):
                draw.text(position, part, font=font, anchor="ls", fill="white")
            else:
                badge.alpha_composite(part, position)
        line_y += bottom - upper + gap
    if icon:
        symbol = icon.copy()
        symbol.thumbnail((font_size, font_size), Image.Resampling.LANCZOS)
        badge.alpha_composite(symbol, (pad_x + (font_size - symbol.width) // 2, (height - symbol.height) // 2))
    overlay.alpha_composite(badge, (x, y))
    return font_size


@lru_cache(maxsize=1)
def gloss_mask():
    size = 128
    opacity = []
    for y in range(size):
        for x in range(size):
            across = x / size
            offset = y / size - (0.16 + 0.54 * across)
            reflection = 64 * exp(-(offset / 0.085) ** 2 / 2)
            highlight = 26 * exp(-((offset + 0.071) / 0.013) ** 2 / 2)
            opacity.append(round((reflection + highlight) * (0.55 + 0.45 * sin(across * pi))))
    mask = Image.new("L", (size, size))
    mask.putdata(opacity)
    return mask


def perspective_coefficients(output_corners, input_corners):
    # Pillow maps output pixels back to the source. Solve the eight corner equations for that inverse transform.
    equations = []
    for (x, y), (a, b) in zip(output_corners, input_corners):
        equations.extend(([x, y, 1, 0, 0, 0, -a * x, -a * y, a], [0, 0, 0, x, y, 1, -b * x, -b * y, b]))
    for column in range(8):
        pivot = max(range(column, 8), key=lambda row: abs(equations[row][column]))
        equations[column], equations[pivot] = equations[pivot], equations[column]
        divisor = equations[column][column]
        equations[column] = [value / divisor for value in equations[column]]
        for row in range(8):
            if row != column:
                multiplier = equations[row][column]
                equations[row] = [value - multiplier * pivot_value
                                  for value, pivot_value in zip(equations[row], equations[column])]
    return tuple(equation[-1] for equation in equations)


def tilt_artwork(image, tilt_x, tilt_y, *, rotation=0):
    width, height = image.size
    pitch, yaw = radians(tilt_x), radians(tilt_y)
    camera_distance = max(image.size) * 1.21
    corners = ((0, 0), (width, 0), (width, height), (0, height))
    projected = []
    for x, y in corners:
        x -= width / 2
        y -= height / 2
        horizontal = x * cos(yaw)
        depth = -x * sin(yaw)
        vertical = y * cos(pitch) - depth * sin(pitch)
        depth = y * sin(pitch) + depth * cos(pitch)
        scale = camera_distance / (camera_distance + depth)
        projected.append((horizontal * scale, vertical * scale))

    x_coords, y_coords = zip(*projected)
    # Leave space for the filter at the edges and downsample after all transforms.
    padding, samples = 3, 3
    left, top = floor(min(x_coords)) - padding, floor(min(y_coords)) - padding
    width = ceil(max(x_coords)) - left + padding
    height = ceil(max(y_coords)) - top + padding
    scaled_corners = [((x - left) * samples, (y - top) * samples) for x, y in projected]
    coefficients = perspective_coefficients(scaled_corners, corners)
    tilted = image.transform((width * samples, height * samples), Image.Transform.PERSPECTIVE, coefficients,
                             Image.Resampling.BICUBIC, fillcolor=(0, 0, 0, 0))
    if rotation:
        tilted = tilted.rotate(-rotation, Image.Resampling.BICUBIC, expand=True)
    return tilted.resize((ceil(tilted.width / samples), ceil(tilted.height / samples)), Image.Resampling.LANCZOS)


def render_collectible_artwork(
    artwork, label=None, owner=None, *, name=None, unique=False, unique_emoji=DEFAULT_UNIQUE_BADGE_EMOJI,
    crop=False, alignment=("center", "center"), gloss=0, tilt_x=0, tilt_y=0, drop_shadow=True, rotation=0,
    shop_preview=False,
):
    try:
        with Image.open(BytesIO(artwork)) as source:
            if source.width * source.height > MAX_ARTWORK_PIXELS:
                return None
            needs_still = owner or unique or crop or gloss or tilt_x or tilt_y or rotation
            if not needs_still and getattr(source, "is_animated", False):
                return None
            if crop:
                horizontal, vertical = alignment
                size = SHOP_PORTRAIT_SIZE if shop_preview else PORTRAIT_SIZE
                image = ImageOps.fit(
                    ImageOps.exif_transpose(source).convert("RGBA"), size, Image.Resampling.LANCZOS,
                    centering=(HORIZONTAL_ALIGNMENT[horizontal], VERTICAL_ALIGNMENT[vertical]),
                )
            else:
                source.thumbnail(SHOP_THUMBNAIL_SIZE if shop_preview else THUMBNAIL_SIZE, Image.Resampling.LANCZOS)
                image = ImageOps.exif_transpose(source).convert("RGBA")
    except (OSError, Image.DecompressionBombError):
        return None

    width, height = image.size
    edge = min(width, height)
    radius = max(1, round(edge * 0.025))
    inset = round(edge * 0.02)
    if inset:
        edge_mask = Image.new("L", image.size, 255)
        ImageDraw.Draw(edge_mask).rounded_rectangle(
            (inset, inset, width - 1 - inset, height - 1 - inset),
            radius=max(0, radius - inset),
            fill=0,
        )
        edge_mask = edge_mask.filter(ImageFilter.GaussianBlur(inset))
        shade = Image.new("RGBA", image.size)
        shade.putalpha(edge_mask.point(lambda a: round(a * 0.4)))
        image = Image.alpha_composite(image, shade)

    if gloss:
        reflection = Image.new("RGBA", image.size, (234, 243, 255))
        opacity = gloss_mask().resize(image.size, Image.Resampling.BICUBIC)
        reflection.putalpha(opacity.point(lambda value: round(value * gloss / MAX_GLOSS_INTENSITY)))
        image = Image.alpha_composite(image, reflection)

    name = " ".join(name.split()) if name else None
    labels = tuple(part for part in (name, label) if part)
    if labels or owner or unique:
        overlay = Image.new("RGBA", image.size)
        owner_size = max(1, round(edge * 0.029))
        if owner:
            owner_width = width * 3 // 4 if unique else None
            owner_size = draw_badge(overlay, owner, owner_size, top=True, area_width=owner_width)
        if labels:
            draw_badge(overlay, labels, max(1, round(edge * 0.065)), subtitle_size=owner_size)
        if unique:
            draw_badge(overlay, ("Unique",), owner_size, top=True, left_aligned=True,
                       icon=badge_emoji_image(unique_emoji))
        image = Image.alpha_composite(image, overlay)

    image.putalpha(rounded_mask(image.size, radius))
    if tilt_x or tilt_y:
        image = tilt_artwork(image, tilt_x, tilt_y, rotation=rotation)
    elif rotation:
        image = image.rotate(-rotation, Image.Resampling.BICUBIC, expand=True)

    result = image
    if drop_shadow:
        blur = max(1, round(edge * 0.02))
        padding = 4 * blur
        size = image.width + 2 * padding, image.height + 2 * padding
        shadow = Image.new("L", size)
        shadow.paste(image.getchannel("A"), (padding, padding))
        shadow = shadow.filter(ImageFilter.GaussianBlur(blur)).point(lambda a: round(a * 0.35))
        result = Image.new("RGBA", size)
        result.putalpha(shadow)
        result.alpha_composite(image, (padding, padding))
    output = BytesIO()
    if ARTWORK_FORMAT == "WEBP":
        result.save(output, format="WEBP", quality=85)
    else:
        result.save(output, format="PNG")
    return output.getvalue()


def series_preview_thumbnail(artwork, *, size=None, alignment=None):
    with Image.open(BytesIO(artwork)) as source:
        if source.width * source.height > MAX_ARTWORK_PIXELS:
            raise ValueError("Artwork is too large to preview.")
        image = ImageOps.exif_transpose(source)
    if image.mode not in ("RGB", "RGBA"):
        image = image.convert("RGBA")
    if size is None:
        width, height = SERIES_PREVIEW_CELL
        size = (width - 24, height - 24)
    if alignment is not None:
        horizontal, vertical = alignment
        image = ImageOps.fit(
            image, size, Image.Resampling.LANCZOS,
            centering=(HORIZONTAL_ALIGNMENT[horizontal], VERTICAL_ALIGNMENT[vertical]),
        )
    else:
        image.thumbnail(size, Image.Resampling.LANCZOS)
    return image.convert("RGBA")


def series_grid(thumbnails):
    columns = min(5, len(thumbnails))
    rows = (len(thumbnails) + columns - 1) // columns
    width, height = SERIES_PREVIEW_CELL
    grid = Image.new("RGBA", (columns * width, rows * height))
    for index, image in enumerate(thumbnails):
        row, column = divmod(index, columns)
        row_count = min(columns, len(thumbnails) - row * columns)
        offset = (columns - row_count) * width // 2
        grid.alpha_composite(image, (offset + column * width + (width - image.width) // 2,
                                    row * height + (height - image.height) // 2))
    return grid


def series_fan(thumbnails, remaining, *, spacing=None):
    middle = (len(thumbnails) - 1) / 2
    tight_spread = len(thumbnails) > 5
    spacing = spacing if spacing is not None else (0.46 if tight_spread else 0.65)
    # Rotate and composite at 2×, then downsample to smooth the edges.
    samples = 2
    step = round(max(image.width for image in thumbnails) * spacing * samples)
    layers = []
    for index, image in enumerate(thumbnails):
        offset = (index - middle) / max(2, middle)
        angle = -16 * offset
        image = image.resize((image.width * samples, image.height * samples), Image.Resampling.BICUBIC)
        rotated = image.rotate(angle, Image.Resampling.BICUBIC, expand=True)
        face = rotated.getchannel("A").point(lambda alpha: 255 if alpha >= 128 else 0).getbbox()
        left = index * step - rotated.width // 2
        # Overlap exposes the raised inner corners on a tighter fan.
        drop = 42 * offset**2 + (32 * offset**4 if tight_spread else 0)
        top = round(drop * samples) - (face[1] if face else 0)
        layers.append((rotated, left, top))

    # Draw from right to left so each collectible overlaps the one to its right.
    layers.reverse()
    if remaining:
        image, x, y = layers[0]
        face = image.getchannel("A")
        back = Image.new("RGBA", image.size, "#596c88")
        back.paste("#23324a", mask=face.filter(ImageFilter.MinFilter(4 * samples + 1)))
        back.putalpha(face)
        layers[:0] = [
            (back, x + 8 * samples * depth, y + 9 * samples * depth) for depth in range(min(remaining, 3), 0, -1)
        ]

    left = min(x for _, x, _ in layers)
    top = min(y for _, _, y in layers)
    right = max(x + image.width for image, x, _ in layers)
    bottom = max(y + image.height for image, _, y in layers)
    margin = 24 * samples
    preview = Image.new("RGBA", (right - left + 2 * margin, bottom - top + 2 * margin))
    for image, x, y in layers:
        preview.alpha_composite(image, (x - left + margin, y - top + margin))
    return preview.resize((ceil(preview.width / samples), ceil(preview.height / samples)), Image.Resampling.BOX)


def render_series_preview(
    thumbnails, *, layout="grid", series_total=None, budget=None, max_size=None, fan_spacing=None, lossless=False,
):
    remaining = (series_total or len(thumbnails)) - len(thumbnails)
    preview = series_fan(thumbnails, remaining, spacing=fan_spacing) if layout == "fan" else series_grid(thumbnails)
    if max_size is not None:
        preview.thumbnail(max_size, Image.Resampling.LANCZOS)
    options = {"quality": 85, "lossless": lossless} if ARTWORK_FORMAT == "WEBP" else {}
    output = BytesIO()
    preview.save(output, format=ARTWORK_FORMAT, **options)
    if budget is not None and output.tell() > budget:
        width, height = preview.size
        preview.thumbnail((width * 2 // 3, height * 2 // 3), Image.Resampling.LANCZOS)
        output.seek(0)
        output.truncate()
        preview.save(output, format=ARTWORK_FORMAT, **options)
    output.seek(0)
    return output
