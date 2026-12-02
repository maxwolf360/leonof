import csv
import io
import zipfile
import zlib
from dataclasses import dataclass

from PIL import Image

from leonof.collectibles import MAX_ARTWORK_PIXELS


MAX_IMPORT_BYTES = 32 * 1024 * 1024
MAX_IMPORT_CARDS = 50
CSV_FIELDS = {"number", "title", "description", "price", "image"}
IMAGE_EXTENSIONS = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp", "GIF": ".gif"}


@dataclass(frozen=True)
class ImportCard:
    number: int
    title: str
    description: str
    price: int
    extension: str
    artwork: bytes


def read_collectible_zip(data, image_limit):
    if len(data) > MAX_IMPORT_BYTES:
        raise ValueError("Split the import into ZIP files of at most 32 MiB each.")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return read_cards(archive, image_limit)
    except (zipfile.BadZipFile, EOFError, OSError, RuntimeError, zlib.error):
        raise ValueError("Upload a readable ZIP file without a password.") from None
    except (UnicodeDecodeError, csv.Error):
        raise ValueError("Save collectibles.csv as a UTF-8 CSV file with correctly quoted cells.") from None


def read_cards(archive, image_limit):
    files = {}
    for entry in archive.infolist():
        if entry.is_dir():
            continue
        if entry.filename in files:
            raise ValueError("The ZIP contains duplicate filenames.")
        files[entry.filename] = entry
    manifest = files.get("collectibles.csv")
    if manifest is None or manifest.file_size > 256 * 1024:
        raise ValueError("Include collectibles.csv at the root of the ZIP, up to 256 KiB.")
    reader = csv.DictReader(io.StringIO(archive.read(manifest).decode("utf-8-sig"), newline=""), strict=True)
    columns = reader.fieldnames or []
    if len(columns) != len(CSV_FIELDS) or set(columns) != CSV_FIELDS:
        raise ValueError("Use the CSV columns number, title, description, price, and image.")

    cards, numbers = [], set()
    total = 0
    for row in reader:
        label = f"CSV line {reader.line_num}"
        if len(cards) == MAX_IMPORT_CARDS:
            raise ValueError(f"Import up to {MAX_IMPORT_CARDS} cards per ZIP.")
        if None in row or any(value is None or "\x00" in value for value in row.values()):
            raise ValueError(f"{label} must contain five valid cells.")
        try:
            number, price = int(row["number"]), int(row["price"])
        except ValueError:
            raise ValueError(f"{label} needs a whole card number and price.") from None
        if not (0 < number < 2**31 and 0 < price < 2**31):
            raise ValueError(f"{label} needs a positive card number and price within the shop limits.")
        if number in numbers:
            raise ValueError(f"{label} repeats card number {number}.")
        title, description = row["title"].strip(), row["description"].strip()
        if not 0 < len(title) <= 100 or not 0 < len(description) <= 1000:
            raise ValueError(f"{label} needs a title of 1–100 characters and a description of 1–1,000 characters.")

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
                    raise ValueError(f"{label} needs a JPEG, PNG, WebP, or GIF within the card size limit.")
                image.load()
        except (OSError, SyntaxError, Image.DecompressionBombError):
            raise ValueError(f"{label} has unreadable artwork.") from None
        cards.append(ImportCard(number, title, description, price, extension, artwork))
        numbers.add(number)
    if not cards:
        raise ValueError("Add at least one card to collectibles.csv.")
    return cards
