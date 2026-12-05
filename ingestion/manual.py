from datetime import datetime, timezone
import json
import os
from pathlib import Path
import stat
from urllib.parse import urlsplit

from ingestion.domain import Document
from ingestion.files import MAX_FILE_BYTES, manual_original


def filenames(inbox: Path) -> list[str]:
    return sorted(
        entry.name for entry in inbox.iterdir()
        if not entry.name.startswith(".")
        and not entry.name.lower().endswith((".part", ".tmp", ".json"))
        and (entry.is_symlink() or not entry.is_dir())
    )


def read_regular(path: Path, limit: int) -> bytes:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or before.st_size > limit:
            raise ValueError(f"Oversized or non-regular file: {path.name}")
        data = stream.read(limit + 1)
        after = os.fstat(fd)
        if len(data) != before.st_size or after.st_mtime_ns != before.st_mtime_ns:
            raise ValueError(f"File changed during import: {path.name}")
        return data


def metadata(path: Path) -> dict[str, str]:
    try:
        raw = read_regular(path, 16384)
    except FileNotFoundError:
        return {}
    values = json.loads(raw.decode("utf-8-sig"))
    allowed = {"number", "title", "source_url", "downloaded_at"}
    if not isinstance(values, dict) or values.keys() - allowed:
        raise ValueError(f"Unexpected metadata fields in {path.name}")
    if any(not isinstance(value, str) or not value.strip() for value in values.values()):
        raise ValueError(f"Expected nonempty metadata strings in {path.name}")
    values = {key: value.strip() for key, value in values.items()}
    if "source_url" in values:
        url = urlsplit(values["source_url"])
        if url.scheme not in ("https", "http") or not url.hostname or url.username or url.password:
            raise ValueError(f"Invalid source_url in {path.name}")
    if "downloaded_at" in values:
        timestamp = datetime.fromisoformat(values["downloaded_at"])
        if timestamp.utcoffset() is None:
            raise ValueError(f"downloaded_at needs a UTC offset in {path.name}")
        values["downloaded_at"] = timestamp.astimezone(timezone.utc).isoformat()
    return values


def read_document(inbox: Path, filename: str) -> Document:
    if not filename or filename.startswith(".") or Path(filename).name != filename:
        raise ValueError("Expected a visible filename in the manual inbox")
    path = inbox / filename
    original = manual_original(read_regular(path, MAX_FILE_BYTES), path.suffix[1:].lower())
    info = metadata(inbox / f"{filename}.json")
    return Document(
        source="rosaviatsiya-manual", reference=filename, filename=filename, file=original,
        number=info.get("number"), title=info.get("title"), file_url=info.get("source_url"),
        downloaded_at=info.get("downloaded_at"),
    )
