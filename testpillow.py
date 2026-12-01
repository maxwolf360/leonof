import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

COLLECTIBLE_ID = "DreamGirls-01-01"
CORNER = ("right", "bottom")  # left/right, top/bottom
BADGE_COLOR = (12, 16, 24, 175)  # Red, green, blue, opacity (0–255)
TEXT_COLOR = (255, 255, 255, 255)
FONT_PATH = Path(__file__).resolve().parent / "src/leonof/fonts/Inter-VariableFont_opsz,wght.ttf"
FONT_WEIGHT = 200  # 100–900
FONT_OPTICAL_SIZE = 14  # 14–32
TEXT_SCALE = 0.065
MARGIN_SCALE = 0.035
ROUNDNESS = 0.3  # Relative to the badge height
VIGNETTE_WIDTH = 0.02  # Relative to the shorter side of the image
VIGNETTE_OPACITY = 0.4  # Use 0 to turn it off
VIGNETTE_SOFTNESS = 1.0  # Blur radius relative to the vignette width

input_path, output_path = sys.argv[1:3]
with Image.open(input_path) as source:
    image = ImageOps.exif_transpose(source).convert("RGBA")

scale = min(image.size)
margin = round(scale * MARGIN_SCALE)
font_size = max(1, round(scale * TEXT_SCALE))

while True:
    font = ImageFont.truetype(FONT_PATH, size=font_size)
    font.set_variation_by_axes([FONT_OPTICAL_SIZE, FONT_WEIGHT])
    left, top, right, bottom = font.getbbox(COLLECTIBLE_ID)
    pad_x, pad_y = round(font_size * 0.55), round(font_size * 0.35)
    width = right - left + 2 * pad_x
    height = bottom - top + 2 * pad_y
    if width + 2 * margin <= image.width or font_size == 1:
        break
    font_size -= 1

x = margin if CORNER[0] == "left" else image.width - margin - width
y = margin if CORNER[1] == "top" else image.height - margin - height

overlay = Image.new("RGBA", image.size)
draw = ImageDraw.Draw(overlay)
draw.rounded_rectangle(
    (x, y, x + width - 1, y + height - 1),
    radius=round(height * ROUNDNESS),
    fill=BADGE_COLOR,
)
draw.text((x + pad_x - left, y + pad_y - top), COLLECTIBLE_ID, font=font, fill=TEXT_COLOR)

width, height = image.size
radius = max(1, round(min(width, height) * 0.025))
inset = round(min(width, height) * VIGNETTE_WIDTH)
if inset and VIGNETTE_OPACITY:
    edge_mask = Image.new("L", image.size, 255)
    ImageDraw.Draw(edge_mask).rounded_rectangle(
        (inset, inset, width - 1 - inset, height - 1 - inset),
        radius=max(0, radius - inset),
        fill=0,
    )
    edge_mask = edge_mask.filter(ImageFilter.GaussianBlur(inset * VIGNETTE_SOFTNESS))
    shade = Image.new("RGBA", image.size)
    shade.putalpha(edge_mask.point(lambda a: round(a * VIGNETTE_OPACITY)))
    image = Image.alpha_composite(image, shade)

card = Image.alpha_composite(image, overlay)

# Draw the mask at 3× resolution for smooth edges.
scale = 3
mask = Image.new("L", (width * scale, height * scale), 0)
ImageDraw.Draw(mask).rounded_rectangle(
    (0, 0, mask.width - 1, mask.height - 1),
    radius=radius * scale,
    fill=255,
)

card.putalpha(mask.resize(card.size, Image.Resampling.LANCZOS))

blur = max(1, round(min(card.size) * 0.02))
offset_y = 0
padding = 4 * blur + abs(offset_y)
size = (card.width + 2 * padding, card.height + 2 * padding)

shadow_alpha = Image.new("L", size)
shadow_alpha.paste(card.getchannel("A"), (padding, padding + offset_y))
shadow_alpha = shadow_alpha.filter(ImageFilter.GaussianBlur(blur))
shadow_alpha = shadow_alpha.point(lambda a: round(a * 0.35))

result = Image.new("RGBA", size, (0, 0, 0, 0))
result.putalpha(shadow_alpha)
result.alpha_composite(card, (padding, padding))
result.save(output_path)
