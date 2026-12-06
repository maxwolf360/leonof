import csv
import io
import zipfile
import zlib
from dataclasses import dataclass

from PIL import Image

from leonof.collectibles import HORIZONTAL_ALIGNMENT, MAX_ARTWORK_PIXELS, VERTICAL_ALIGNMENT


MAX_IMPORT_BYTES = 32 * 1024 * 1024
MAX_IMPORT_ITEMS = 50
CSV_FIELDS = {"number", "title", "price", "image"}
OPTIONAL_FIELDS = {"description", "horizontal_alignment", "vertical_alignment"}
IMAGE_EXTENSIONS = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp", "GIF": ".gif"}


@dataclass(frozen=True)
class ImportItem:
    number: int
    title: str
    description: str
    price: int
    extension: str
    artwork: bytes
    horizontal_alignment: str = "center"
    vertical_alignment: str = "center"


def read_collectible_zip(data, image_limit):
    if len(data) > MAX_IMPORT_BYTES:
        raise ValueError("Split the import into ZIP files of at most 32 MiB each.")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return read_items(archive, image_limit)
    except (zipfile.BadZipFile, EOFError, OSError, RuntimeError, zlib.error):
        raise ValueError("Upload a readable ZIP file without a password.") from None
    except (UnicodeDecodeError, csv.Error):
        raise ValueError("Save the CSV as a UTF-8 file with correctly quoted cells.") from None


def read_items(archive, image_limit):
    files = {}
    for entry in archive.infolist():
        name = entry.filename
        # Finder stores file metadata as ._ sidecars under __MACOSX.
        if entry.is_dir() or (name.startswith("__MACOSX/") and name.rsplit("/", 1)[-1].startswith("._")):
            continue
        if name in files:
            raise ValueError("The ZIP contains duplicate filenames.")
        files[name] = entry
    manifests = [entry for name, entry in files.items() if name.lower().endswith(".csv")]
    if not manifests:
        raise ValueError("Include a CSV file in the ZIP.")
    if len(manifests) > 1:
        raise ValueError("The ZIP contains multiple CSV files. Include exactly one CSV file.")
    manifest = manifests[0]
    if manifest.file_size > 256 * 1024:
        raise ValueError("The CSV must be at most 256 KiB.")
    reader = csv.DictReader(io.StringIO(archive.read(manifest).decode("utf-8-sig"), newline=""), strict=True)
    columns = ["_".join(column.casefold().split()) for column in reader.fieldnames or []]
    names = set(columns)
    if len(columns) != len(names):
        raise ValueError("The CSV has duplicate column names after normalizing capitalization and spaces.")
    errors = []
    if missing := CSV_FIELDS - names:
        errors.append(f"Missing CSV columns {', '.join(sorted(missing))}.")
    if extra := names - CSV_FIELDS - OPTIONAL_FIELDS:
        errors.append(f"Unrecognized CSV column {ascii(min(extra)[:60])}.")
    if errors:
        raise ValueError(" ".join(errors))
    reader.fieldnames = columns

    items, numbers = [], set()
    total = 0
    for row in reader:
        label = f"CSV line {reader.line_num}"
        if len(items) == MAX_IMPORT_ITEMS:
            raise ValueError(f"Import up to {MAX_IMPORT_ITEMS} items per ZIP.")
        if None in row or any(value is None or "\x00" in value for value in row.values()):
            raise ValueError(f"{label} needs one valid cell per column.")
        try:
            number, price = int(row["number"]), int(row["price"])
        except ValueError:
            raise ValueError(f"{label} needs a whole collectible number and price.") from None
        if not (0 < number < 2**31 and 0 < price < 2**31):
            raise ValueError(f"{label} needs a positive collectible number and price within the shop limits.")
        if number in numbers:
            raise ValueError(f"{label} repeats collectible number {number}.")
        title = row["title"].strip()
        description = row.get("description", "").strip()
        if not 0 < len(title) <= 100:
            raise ValueError(f"{label} needs a title of 1–100 characters.")
        if len(description) > 1000:
            raise ValueError(f"{label} needs a description of at most 1,000 characters.")

        horizontal = row.get("horizontal_alignment", "").strip().lower() or "center"
        vertical = row.get("vertical_alignment", "").strip().lower() or "center"
        if horizontal not in HORIZONTAL_ALIGNMENT:
            raise ValueError(f"{label} needs horizontal_alignment set to left, center, or right.")
        if vertical not in VERTICAL_ALIGNMENT:
            raise ValueError(f"{label} needs vertical_alignment set to top, center, or bottom.")

        entry = files.get(row["image"].strip())
        if entry is None:
            raise ValueError(f"{label} names an image missing from the ZIP.")
        total += entry.file_size
        if total > MAX_IMPORT_BYTES or entry.file_size > image_limit:
            raise ValueError(f"{label} exceeds the artwork upload limit. Resize the images or split the batch.")
        artwork = archive.read(entry)
        try:
            with Image.open(io.BytesIO(artwork)) as image:
                extension = IMAGE_EXTENSIONS.get(image.format)
                if not extension or image.width * image.height > MAX_ARTWORK_PIXELS:
                    raise ValueError(f"{label} needs a JPEG, PNG, WebP, or GIF within the artwork size limit.")
                image.load()
        except (OSError, SyntaxError, Image.DecompressionBombError):
            raise ValueError(f"{label} has unreadable artwork.") from None
        items.append(ImportItem(number, title, description, price, extension, artwork, horizontal, vertical))
        numbers.add(number)
    if not items:
        raise ValueError("Add at least one collectible to the CSV.")
    return items
