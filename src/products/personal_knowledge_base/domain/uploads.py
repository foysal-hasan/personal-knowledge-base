"""Reads uploaded Markdown files and zip archives in memory. Nothing is written to disk, and archives are
treated as hostile: sizes are counted while reading, not taken from the archive."""

from __future__ import annotations

import io
import stat
import unicodedata
import zipfile
import zlib
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from foundation.domain.errors import InvalidInput

MAX_NOTE_BYTES = 1_000_000
MAX_TOTAL_BYTES = 20_000_000
MAX_NOTES = 1000
MAX_ENTRIES = 20_000
MAX_SKIPPED = 100
# bzip2 and LZMA can expand a few bytes to gigabytes before Python lets us count them.
SAFE_COMPRESSION = {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}
ENCRYPTED, UTF8_NAME = 0x1, 0x800
TOO_LARGE = f"These notes are larger than {MAX_TOTAL_BYTES // 1_000_000} MB when unpacked. Upload them in parts."


@dataclass
class Upload:
    notes: dict[str, str] = field(default_factory=dict)  # path to text
    skipped: dict[str, str] = field(default_factory=dict)  # path to reason
    size: int = 0

    def skip(self, path: str, reason: str) -> None:
        self.skipped.setdefault(path[:300].replace("\x00", ""), reason)


def clean_path(path: str) -> str:
    """A relative path that ends in .md. It is only a name here, but links between notes depend on it."""
    path = unicodedata.normalize("NFC", path.replace("\\", "/").strip())
    parts = PurePosixPath(path).parts
    bad = path.startswith("/") or ".." in parts or ":" in path or any(unicodedata.category(c) == "Cc" for c in path)
    clean = "/".join(p for p in parts if p != ".")
    if bad or len(clean) > 300 or not clean.lower().endswith(".md") or parts[-1].lower() == ".md":
        raise InvalidInput("The note path must be relative, such as ideas/bread.md, with up to 300 characters.")
    return clean


def read_uploads(files: Iterable[tuple[str, bytes]]) -> Upload:
    upload = Upload()
    for name, data in files:
        if name.lower().endswith(".zip"):
            _read_zip(upload, name, data)
        else:
            _add(upload, name.replace("\\", "/").rsplit("/", 1)[-1], data)
    if not upload.notes and not upload.skipped:
        raise InvalidInput("There are no Markdown (.md) files in this upload.")
    return upload


def _add(upload: Upload, name: str, data: bytes) -> None:
    upload.size += len(data)
    if upload.size > MAX_TOTAL_BYTES:
        raise InvalidInput(TOO_LARGE)
    if not name.lower().endswith(".md"):
        return upload.skip(name, "not a Markdown (.md) file")
    try:
        path = clean_path(name)
        text = data.decode("utf-8-sig")
    except InvalidInput:
        return upload.skip(name, "not a safe .md path")
    except UnicodeDecodeError:
        return upload.skip(name, "not UTF-8 text")
    if len(data) > MAX_NOTE_BYTES:
        return upload.skip(path, "larger than 1 MB")
    if "\x00" in text:
        return upload.skip(path, "not a text file")
    if path in upload.notes:
        return upload.skip(path, "appears twice, the first one was used")
    if len(upload.notes) >= MAX_NOTES:
        raise InvalidInput(f"Add at most {MAX_NOTES:,} notes at a time.")
    upload.notes[path] = text


def _read_zip(upload: Upload, name: str, data: bytes) -> None:
    broken = f"{name[:100]} is not a readable zip file."
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > MAX_ENTRIES:
                raise InvalidInput(f"The zip file has more than {MAX_ENTRIES:,} entries.")
            for path, entry in _note_entries(entries):
                if entry.flag_bits & ENCRYPTED:
                    upload.skip(path, "protected with a password")
                elif entry.compress_type not in SAFE_COMPRESSION:
                    upload.skip(path, "packed with a method that is not supported")
                else:
                    with archive.open(entry) as file:
                        _add(upload, path, file.read(MAX_NOTE_BYTES + 1))
    except (zipfile.BadZipFile, zlib.error, NotImplementedError, EOFError, ValueError, OSError) as e:
        raise InvalidInput(broken) from e


def _entry_path(entry: zipfile.ZipInfo) -> str:
    """macOS writes UTF-8 names without saying so, and Python then reads them as an old DOS alphabet."""
    if entry.flag_bits & UTF8_NAME:
        return entry.filename
    try:
        return entry.filename.encode("cp437").decode()
    except UnicodeError:
        return entry.filename


def _note_entries(entries: list[zipfile.ZipInfo]) -> Iterator[tuple[str, zipfile.ZipInfo]]:
    """Markdown files outside hidden folders."""
    for entry in entries:
        path = _entry_path(entry)
        hidden = any((p.startswith(".") and p not in (".", "..")) or p == "__MACOSX" for p in path.split("/"))
        link = stat.S_ISLNK(entry.external_attr >> 16)
        if not entry.is_dir() and not hidden and not link and path.lower().endswith(".md"):
            yield path, entry
