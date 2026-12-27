from functools import lru_cache
from importlib.resources import as_file, files
from io import BytesIO
from math import ceil, cos, exp, floor, pi, radians, sin
from xml.sax.saxutils import escape

from emoji import emoji_list
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps, features
from resvg_py import svg_to_bytes


INTER_FONT = files("leonof").joinpath("fonts", "Inter-VariableFont_opsz,wght.ttf")
EMOJI_FONT = files("leonof").joinpath("fonts", "Noto_Color_Emoji", "NotoColorEmoji-Regular.ttf")
DEFAULT_UNIQUE_BADGE_EMOJI = "✨"
ARTWORK_FORMAT = "WEBP" if features.check("webp") else "PNG"
THUMBNAIL_SIZE = (1024, 1024)
PORTRAIT_SIZE = (700, 980)
SHOP_THUMBNAIL_SIZE = (768, 768)
SHOP_PORTRAIT_SIZE = (550, 770)
COLLECTION_THUMBNAIL_SIZE = (1280, 1280)
COLLECTION_PORTRAIT_SIZE = (850, 1190)
DETAIL_SIZE = (2400, 2400)
DETAIL_PORTRAIT_SIZE = (1500, 2100)
HORIZONTAL_ALIGNMENT = {"left": 0.0, "center": 0.5, "right": 1.0}
VERTICAL_ALIGNMENT = {"top": 0.0, "center": 0.5, "bottom": 1.0}
MAX_ARTWORK_PIXELS = 32_000_000
MAX_GLOSS_INTENSITY = 100
MAX_TILT_DEGREES = 25
MAX_ROTATION_DEGREES = 180
SERIES_PREVIEW_LIMIT = 20
SERIES_FAN_LIMIT = 10
SERIES_PREVIEW_CELL = (384, 510)
SERIES_PREVIEW_FACE_SIZE = (360, 486)


def collectible_id(item):
    name = item.get("collection_name")
    if name:
        return f"{name.replace(' ', '')}-{item['series_number']:02d}-{item['collectible_number']:02d}"
    return None


@lru_cache(maxsize=64)
def rounded_corners(radius):
    # Only the curved corners need supersampling.
    circle = Image.new("L", (6 * radius, 6 * radius))
    ImageDraw.Draw(circle).ellipse((0, 0, circle.width - 1, circle.height - 1), fill=255)
    circle = circle.resize((2 * radius, 2 * radius), Image.Resampling.LANCZOS)
    return tuple(circle.crop((x, y, x + radius, y + radius)) for y in (0, radius) for x in (0, radius))


def rounded_mask(size, radius):
    width, height = size
    mask = Image.new("L", size, 255)
    radius = min(radius, width // 2, height // 2)
    if radius:
        positions = ((0, 0), (width - radius, 0), (0, height - radius), (width - radius, height - radius))
        for corner, position in zip(rounded_corners(radius), positions):
            mask.paste(corner, position)
    return mask


def inset_round_mask(size, radius, inset):
    mask = Image.new("L", size)
    if min(size) > 2 * inset:
        inner = tuple(length - 2 * inset for length in size)
        mask.paste(rounded_mask(inner, max(0, radius - inset)), (inset, inset))
    return mask


@lru_cache(maxsize=1)
def inter_font_data():
    return INTER_FONT.read_bytes()


def card_font(size, weight):
    font = ImageFont.truetype(BytesIO(inter_font_data()), size=max(1, round(size)))
    font.set_variation_by_axes([14, weight])  # Optical size, weight
    return font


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


@lru_cache(maxsize=128)
def supports_badge_emoji(value):
    icon = badge_emoji_image(value)
    missing = badge_emoji_image("\U0010ffff")
    return icon is not None and (missing is None or (icon.size, icon.tobytes()) != (missing.size, missing.tobytes()))


@lru_cache(maxsize=256)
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
    return tuple(parts)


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


def text_line(text, font):
    runs, (left, top, right, bottom) = layout_badge_row(badge_text_parts(text), font, font.size)
    return font, runs, left, top, right - left, bottom - top


def draw_line(image, draw, row, x, y, color):
    font, runs, left, top, _, _ = row
    for part, dx, dy in runs:
        position = (x + dx - left, y + dy - top)
        if isinstance(part, str):
            draw.text(position, part, font=font, anchor="ls", fill=color)
        else:
            image.alpha_composite(part, position)


def draw_badge(art, labels, styles, *, max_width, right=False, icon=None):
    edge = min(art.size)
    margin = round(edge * .053)
    pad_x, pad_y = round(edge * .0265), round(edge * .0155)
    gap = max(1, round(edge * .006))
    if icon:
        icon = icon.copy()
        icon.thumbnail((max(1, round(edge * .0435)),) * 2, Image.Resampling.LANCZOS)
    icon_width = icon.width + 2 * gap if icon else 0
    rows = [text_line(label, card_font(edge * size, weight)) for label, (size, weight) in zip(labels, styles)]
    text_width = max(row[-2] for row in rows)
    if text_width + 2 * pad_x + icon_width > max_width:
        scale = max(1, max_width - 2 * pad_x - icon_width) / max(1, text_width)
        rows = [
            text_line(label, card_font(edge * size * scale, weight))
            for label, (size, weight) in zip(labels, styles)
        ]
        text_width = max(row[-2] for row in rows)
    text_height = sum(row[-1] for row in rows) + gap * (len(rows) - 1)
    width = max(1, text_width + 2 * pad_x + icon_width)
    height = max(1, max(text_height, icon.height if icon else 0) + 2 * pad_y)
    radius = round(edge * .0335)
    mask = rounded_mask((width, height), radius)
    badge = Image.new("RGBA", mask.size, (25, 21, 29, 232))
    inner = inset_round_mask(badge.size, radius, max(1, round(edge * .0025)))
    badge.paste((95, 84, 79, 239), (0, 0), ImageChops.subtract(mask, inner))
    badge.putalpha(ImageChops.multiply(badge.getchannel("A"), mask))
    draw = ImageDraw.Draw(badge)
    y = (height - text_height) // 2
    for row in rows:
        x = width - pad_x - row[-2] if right else pad_x + icon_width
        draw_line(badge, draw, row, x, y, "white" if right else "#f9ecd1")
        y += row[-1] + gap
    if icon:
        badge.alpha_composite(icon, (pad_x, (height - icon.height) // 2))
    art.alpha_composite(badge, (art.width - margin - width if right else margin, margin))
    return width


def caption_rows(name, label, edge, max_width):
    rows = []
    if name:
        font = card_font(edge * .076, 630)
        title = text_line(name, font)
        if title[-2] <= max_width:
            rows.append(title)
        else:
            words = name.split()
            current, remaining = words[0], words[1:]
            for index, word in enumerate(words[1:], 1):
                candidate = f"{current} {word}"
                if text_line(candidate, font)[-2] > max_width:
                    break
                current, remaining = candidate, words[index + 1:]
            rows.append(fit_caption(current, font, max_width))
            if remaining:
                rows.append(fit_caption(" ".join(remaining), font, max_width))
    if label:
        rows.append(fit_caption(label, card_font(edge * .0345, 560), max_width))
    return rows


def fit_caption(text, font, max_width):
    row = text_line(text, font)
    if row[-2] <= max_width:
        return row
    # Cut between emoji runs, without splitting joined emoji into separate glyphs.
    boundaries = list(range(len(text)))
    for match in reversed(emoji_list(text)):
        del boundaries[match["match_start"] + 1:match["match_end"]]
    low, high = 0, len(boundaries) - 1
    row = text_line("…", font)
    while low <= high:
        middle = (low + high) // 2
        candidate = text_line(text[:boundaries[middle]].rstrip() + "…", font)
        if candidate[-2] <= max_width:
            row, low = candidate, middle + 1
        else:
            high = middle - 1
    return row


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


def projected_round_mask(size, source_size, project, radius, *, inset=0):
    width, height = source_size
    arc = max(0, radius - inset)
    corners = (
        (width - inset - arc, inset + arc, -pi / 2),
        (width - inset - arc, height - inset - arc, 0),
        (inset + arc, height - inset - arc, pi / 2),
        (inset + arc, inset + arc, pi),
    )
    # Supersample the coverage mask rather than a full-size RGBA warp.
    samples = 4 if max(size) <= 1600 else 3
    points = []
    for x, y, start in corners:
        for step in range(25):
            angle = start + step * pi / 48
            a, b = project(x + arc * cos(angle), y + arc * sin(angle))
            points.append((a * samples, b * samples))
    mask = Image.new("L", (size[0] * samples, size[1] * samples))
    ImageDraw.Draw(mask).polygon(points, fill=255)
    return mask.reduce(samples)


def pad_artwork_edges(image, padding):
    # Bicubic samples at the silhouette need valid colors on both sides of the edge.
    width, height = image.size
    expanded = ImageOps.expand(image, border=padding)
    for source_x, target_x in ((0, 0), (width - 1, width + padding)):
        strip = image.crop((source_x, 0, source_x + 1, height))
        expanded.paste(strip.resize((padding, height), Image.Resampling.NEAREST), (target_x, padding))
    for source_y, target_y in ((padding, 0), (height + padding - 1, height + padding)):
        strip = expanded.crop((0, source_y, expanded.width, source_y + 1))
        expanded.paste(strip.resize((expanded.width, padding), Image.Resampling.NEAREST), (0, target_y))
    return expanded


def tilt_artwork(image, tilt_x, tilt_y, *, rotation=0):
    width, height = image.size
    pitch, yaw = radians(tilt_x), radians(tilt_y)
    cos_pitch, sin_pitch = cos(pitch), sin(pitch)
    cos_yaw, sin_yaw = cos(yaw), sin(yaw)
    cosine, sine = cos(radians(rotation)), sin(radians(rotation))
    camera_distance = max(image.size) * 1.21
    corners = ((0, 0), (width, 0), (width, height), (0, height))

    def project(x, y):
        x -= width / 2
        y -= height / 2
        horizontal = x * cos_yaw
        depth = -x * sin_yaw
        vertical = y * cos_pitch - depth * sin_pitch
        depth = y * sin_pitch + depth * cos_pitch
        scale = camera_distance / (camera_distance + depth)
        return ((horizontal * cosine - vertical * sine) * scale,
                (horizontal * sine + vertical * cosine) * scale)

    projected = [project(x, y) for x, y in corners]
    x_coords, y_coords = zip(*projected)
    padding = 3
    left, top = floor(min(x_coords)) - padding, floor(min(y_coords)) - padding
    size = ceil(max(x_coords)) - left + padding, ceil(max(y_coords)) - top + padding

    def output_point(x, y):
        a, b = project(x, y)
        return a - left, b - top

    output_corners = [(x - left, y - top) for x, y in projected]
    padded_corners = [(x + padding, y + padding) for x, y in corners]
    coefficients = perspective_coefficients(output_corners, padded_corners)
    transform = Image.Transform.PERSPECTIVE if tilt_x or tilt_y else Image.Transform.AFFINE
    if transform == Image.Transform.AFFINE:
        coefficients = coefficients[:6]
    opaque = image.getchannel("A").getextrema()[0] == 255
    texture = pad_artwork_edges(image.convert("RGB") if opaque else image, padding)
    transformed = texture.transform(size, transform, coefficients, Image.Resampling.BICUBIC)
    del texture
    if opaque:
        transformed = transformed.convert("RGBA")
    # Draw the curves in the transformed coordinate space so their edges are sampled once.
    radius, inset = card_frame_dimensions(image.size)
    outer = projected_round_mask(size, image.size, output_point, radius)
    inner = None
    if min(image.size) > 2 * inset:
        inner = projected_round_mask(size, image.size, output_point, radius, inset=inset)
    return apply_card_frame(transformed, outer, inner, opaque=opaque)


def resize_artwork(source, size, *, alignment=None, upscale=False, detail=False):
    # Preserve the requested bounds on EXIF-rotated photos and let JPEGs decode smaller when possible.
    rotated = source.getexif().get(274) in (5, 6, 7, 8)
    if alignment is None:
        source.thumbnail(size[::-1] if rotated else size, Image.Resampling.LANCZOS,
                         reducing_gap=3.0 if detail else 2.0)
        ImageOps.exif_transpose(source, in_place=True)
        return source.convert("RGBA")

    width, height = source.size[::-1] if rotated else source.size
    scale = max(size[0] / width, size[1] / height)
    if scale > 1 and not upscale:
        size = tuple(max(1, floor(value / scale)) for value in size)
    else:
        decode_scale = scale * (2 if detail else 1)
        if decode_scale < 1:
            source.draft("RGB", tuple(ceil(value * decode_scale) for value in source.size))
    horizontal, vertical = alignment
    ImageOps.exif_transpose(source, in_place=True)
    return ImageOps.fit(
        source.convert("RGBA"), size, Image.Resampling.LANCZOS,
        centering=(HORIZONTAL_ALIGNMENT[horizontal], VERTICAL_ALIGNMENT[vertical]),
    )


@lru_cache(maxsize=2)
def vignette_gradient(top):
    levels = ((82, 56, 0), 0.52) if top else ((0, 168, 245), 0.48)
    (first, middle, last), turn = levels
    mask = Image.new("L", (1, 256))
    opacity = []
    for step in range(256):
        progress = step / 255
        value = (first + (middle - first) * progress / turn if progress < turn
                 else middle + (last - middle) * (progress - turn) / (1 - turn))
        opacity.append(round(value))
    mask.putdata(opacity)
    return mask


def shade_edge(image, height, *, top):
    height = min(image.height, max(1, height))
    y = 0 if top else image.height - height
    ramp = vignette_gradient(top).resize((1, height), Image.Resampling.BILINEAR)
    mask = ramp.resize((image.width, height), Image.Resampling.NEAREST)
    image.paste((16, 16, 23, 255), (0, y, image.width, y + height), mask)


def card_frame_dimensions(size):
    edge = min(size)
    return round(edge * .052), max(1, round(edge * .007))


def apply_card_frame(image, outer, inner, *, opaque=False):
    image.putalpha(outer if opaque else ImageChops.multiply(image.getchannel("A"), outer))
    if inner is not None:
        rim = ImageChops.subtract(outer, inner).point(lambda value: value * 52 // 255)
        border = Image.new("RGBA", image.size, (234, 225, 210))
        border.putalpha(rim)
        image.alpha_composite(border)
    return image


def frame_card(image, *, opaque=False):
    radius, inset = card_frame_dimensions(image.size)
    outer = rounded_mask(image.size, radius)
    inner = None
    if min(image.size) > 2 * inset:
        inner = inset_round_mask(image.size, radius, inset)
    return apply_card_frame(image, outer, inner, opaque=opaque)


def card_shadow(image, blur, *, opacity=89):
    padding = 4 * blur
    size = image.width + 2 * padding, image.height + 2 * padding
    shadow = Image.new("L", size)
    shadow.paste(image.getchannel("A"), (padding, padding))
    shadow = shadow.filter(ImageFilter.GaussianBlur(blur)).point(lambda alpha: alpha * opacity // 255)
    result = Image.new("RGBA", size)
    result.putalpha(shadow)
    result.alpha_composite(image, (padding, padding))
    return result


def render_collectible_face(
    artwork, label=None, owner=None, *, name=None, unique=False, unique_emoji=DEFAULT_UNIQUE_BADGE_EMOJI,
    crop=False, alignment=("center", "center"), gloss=0, tilt_x=0, tilt_y=0, drop_shadow=True, rotation=0,
    size=THUMBNAIL_SIZE, portrait_size=PORTRAIT_SIZE, still=False, upscale_crop=True, detail=False,
):
    try:
        with Image.open(BytesIO(artwork)) as source:
            if source.width * source.height > MAX_ARTWORK_PIXELS:
                return None
            needs_still = still or owner or unique or crop or gloss or tilt_x or tilt_y or rotation
            if not needs_still and getattr(source, "is_animated", False):
                return None
            image = resize_artwork(
                source, portrait_size if crop else size, alignment=alignment if crop else None,
                upscale=upscale_crop, detail=detail,
            )
    except (OSError, Image.DecompressionBombError):
        return None

    edge = min(image.size)
    art_alpha = image.getchannel("A")
    opaque = art_alpha.getextrema()[0] == 255
    shade_edge(image, round(edge * .33), top=True)
    margin = round(edge * .064)
    name = " ".join(name.split()) if name else None
    rows = caption_rows(name, label, edge, max(1, image.width - 2 * margin))
    gap = max(1, round(edge * .02))
    caption_height = sum(row[-1] for row in rows) + gap * max(0, len(rows) - 1)
    shade_edge(image, caption_height + margin + round(edge * .16), top=False)
    if gloss:
        reflection = Image.new("RGBA", image.size, (234, 243, 255))
        opacity = gloss_mask().resize(image.size, Image.Resampling.BILINEAR)
        reflection.putalpha(opacity.point(lambda value: round(value * gloss / MAX_GLOSS_INTENSITY)))
        image.alpha_composite(reflection)
    if not opaque:
        image.putalpha(art_alpha)

    if rows:
        y = image.height - margin - caption_height
        draw = ImageDraw.Draw(image)
        for row in rows:
            draw_line(image, draw, row, margin, y, "white")
            y += row[-1] + gap
    badge_width = 0
    if unique:
        badge_width = draw_badge(
            image, ("Unique",), ((.0335, 630),), max_width=image.width // 3, icon=badge_emoji_image(unique_emoji),
        )
    if owner:
        draw_badge(
            image, owner, ((.0322, 700), (.0302, 450), (.029, 450)),
            max_width=image.width - badge_width - round(edge * .16), right=True,
        )

    if tilt_x or tilt_y or rotation:
        image = tilt_artwork(image, tilt_x, tilt_y, rotation=rotation)
    else:
        frame_card(image, opaque=opaque)
    return card_shadow(image, max(1, round(edge * .018))) if drop_shadow else image


def encode_artwork(image, *, quality=85, method=3, budget=None):
    output = BytesIO()
    options = {"quality": quality, "method": method} if ARTWORK_FORMAT == "WEBP" else {"compress_level": 4}
    image.save(output, format=ARTWORK_FORMAT, **options)
    if budget is not None and output.tell() > budget and quality > 85 and ARTWORK_FORMAT == "WEBP":
        output.seek(0)
        output.truncate()
        options["quality"] = 85
        image.save(output, format=ARTWORK_FORMAT, **options)
    if budget is not None and output.tell() > budget and min(image.size) >= 3:
        smaller = image.resize(tuple(length * 2 // 3 for length in image.size), Image.Resampling.LANCZOS)
        output.seek(0)
        output.truncate()
        smaller.save(output, format=ARTWORK_FORMAT, **options)
    output.seek(0)
    return output


def render_collectible_artwork(artwork, label=None, owner=None, *, shop_preview=False, collection_preview=False,
                               detail=False, budget=None, **effects):
    quality, method = 85, 3
    if detail:
        sizes = {"size": DETAIL_SIZE, "portrait_size": DETAIL_PORTRAIT_SIZE, "still": True, "upscale_crop": False}
        quality = 94
    elif collection_preview:
        sizes = {"size": COLLECTION_THUMBNAIL_SIZE, "portrait_size": COLLECTION_PORTRAIT_SIZE, "upscale_crop": False}
        quality, method = 88, 1
    elif shop_preview:
        sizes = {"size": SHOP_THUMBNAIL_SIZE, "portrait_size": SHOP_PORTRAIT_SIZE}
    else:
        sizes = {}
    image = render_collectible_face(artwork, label, owner, detail=detail, **sizes, **effects)
    if image is None:
        return None
    return encode_artwork(image, quality=quality, method=method, budget=budget).getvalue()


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


def series_fan_offsets(count):
    middle = (count - 1) / 2
    return tuple((index - middle) / max(2, middle) for index in range(count))


def series_fan(thumbnails):
    tight_spread = len(thumbnails) > 5
    spacing = 0.46 if tight_spread else 0.65
    face_width = min(SERIES_PREVIEW_FACE_SIZE[0], max(image.width for image in thumbnails))
    step = round(face_width * spacing)
    layers = []
    for index, (image, offset) in enumerate(zip(thumbnails, series_fan_offsets(len(thumbnails)))):
        left = index * step - image.width // 2
        drop = 42 * offset**2
        anchor = image.height // 2
        if tight_spread:
            # Align the visible top on a deeper arc so neighboring cards expose their upper corners.
            drop += 32 * offset**4
            face = image.getchannel("A").point(lambda alpha: 255 if alpha >= 128 else 0).getbbox()
            anchor = face[1] if face else 0
        top = round(drop) - anchor
        layers.append((image, left, top))

    left = min(x for _, x, _ in layers)
    top = min(y for _, _, y in layers)
    right = max(x + image.width for image, x, _ in layers)
    bottom = max(y + image.height for image, _, y in layers)
    margin = 18
    preview = Image.new("RGBA", (right - left + 2 * margin, bottom - top + 2 * margin))
    for image, x, y in reversed(layers):
        preview.alpha_composite(image, (x - left + margin, y - top + margin))
    return preview


def render_series_preview(thumbnails, *, layout="grid", budget=None):
    preview = series_fan(thumbnails) if layout == "fan" else series_grid(thumbnails)
    return encode_artwork(preview, budget=budget)


def shop_series_stack(sources):
    cards = []
    size = (286, 400)
    for artwork, alignment in sources:
        with Image.open(BytesIO(artwork)) as source:
            if source.width * source.height > MAX_ARTWORK_PIXELS:
                raise ValueError("Artwork is too large to preview.")
            picture = resize_artwork(source, size, alignment=alignment, upscale=True)
        card = Image.new("RGBA", size, "#24232d")
        card.alpha_composite(picture, ((card.width - picture.width) // 2, (card.height - picture.height) // 2))
        cards.append(card)
    canvas = Image.new("RGBA", (560, 560))
    # Keep the first collectible at the front, with one or two offset faces behind it.
    placements = {
        1: ((0, 280, 280, 0),),
        2: ((1, 357, 272, -10), (0, 236, 287, 0)),
        3: ((1, 205, 285, 11), (2, 355, 285, -11), (0, 280, 261, 0)),
    }
    for index, x, y, angle in placements[len(cards)]:
        card = cards[index]
        card = tilt_artwork(card, 0, 0, rotation=-angle) if angle else frame_card(card, opaque=True)
        card = card_shadow(card, 5 if index else 7, opacity=130)
        canvas.alpha_composite(card, (x - card.width // 2, y - card.height // 2))
    return encode_artwork(canvas, quality=83)
