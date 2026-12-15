import os
import re

from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile


def save_media(directory, guild_id, data, extension):
    key = f"{guild_id}/{sha256(data).hexdigest()}{extension}"
    path = media_path(directory, guild_id, key)
    path.parent.mkdir(mode=0o700, exist_ok=True)
    temporary = NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with temporary:
            temporary.write(data)
            temporary.flush()
            os.fsync(temporary.fileno())
        os.replace(temporary.name, path)
    finally:
        Path(temporary.name).unlink(missing_ok=True)
    return key


def read_media(directory, guild_id, key):
    return media_path(directory, guild_id, key).read_bytes()


def delete_media(directory, guild_id, key):
    media_path(directory, guild_id, key).unlink(missing_ok=True)


def media_path(directory, guild_id, key):
    if not re.fullmatch(rf"{guild_id}/[0-9a-f]{{64}}\.[a-z0-9]+", key):
        raise ValueError("Invalid media reference.")
    return directory / key
