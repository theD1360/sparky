"""Original files of uploaded documents, kept on disk next to the database rows.

Content-addressed per user: ``<store dir>/<user_id>/<sha256>``. A path is built ONLY from a
validated user id (``^[A-Za-z0-9_-]{1,64}$``) and a 64-hex content hash, never from a
filename, so an upload cannot name a path. Writes are atomic (temp file in the same
directory, then ``os.replace``). The store dir is ``SPARKY_DOCUMENT_STORE_DIR`` (default
``<agent>/uploads/documents``). Everything here is synchronous; call it with
``asyncio.to_thread``.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Iterable, Optional

logger = logging.getLogger(__name__)

_USER = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_HASH = re.compile(r"^[0-9a-f]{64}$")

MIME_TYPES = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".epub": "application/epub+zip",
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/plain; charset=utf-8",
    ".markdown": "text/plain; charset=utf-8",
    ".rst": "text/plain; charset=utf-8",
    ".csv": "text/plain; charset=utf-8",
}
EXTRA_TEXT_EXTENSIONS = (
    ".json", ".xml", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".log", ".py", ".js",
    ".ts", ".java", ".c", ".cpp", ".h", ".hpp", ".go", ".rs", ".rb", ".php", ".sh", ".sql",
    ".html", ".css",
)
IMAGE_MIME_TYPES = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".gif": "image/gif", ".webp": "image/webp", ".bmp": "image/bmp",
}
# Code and markup attachments are plain text for us: html and css are NEVER served as html.
MIME_TYPES.update({e: "text/plain; charset=utf-8" for e in EXTRA_TEXT_EXTENSIONS})
MIME_TYPES.update(IMAGE_MIME_TYPES)
INLINE_EXTENSIONS = (
    ".pdf", ".txt", ".md", ".markdown", ".rst", ".csv", *EXTRA_TEXT_EXTENSIONS, *IMAGE_MIME_TYPES
)


def mime_for(ext: str) -> str:
    return MIME_TYPES.get((ext or "").lower(), "application/octet-stream")


def store_dir() -> Path:
    env = (os.getenv("SPARKY_DOCUMENT_STORE_DIR") or "").strip()
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[2] / "uploads" / "documents"


def _user_dir(user_id: str) -> Path:
    if not isinstance(user_id, str) or not _USER.match(user_id):
        raise ValueError("user id is not safe to use as a directory name")
    return store_dir() / user_id


def original_path(user_id: str, doc_hash: str) -> Path:
    if not isinstance(doc_hash, str) or not _HASH.match(doc_hash):
        raise ValueError("not a sha256 content hash")
    return _user_dir(user_id) / doc_hash


def write_original(user_id: str, doc_hash: str, data: bytes) -> None:
    """Store the bytes (atomic; a second write of the same hash is a no-op)."""
    path = original_path(user_id, doc_hash)
    if path.is_file():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def has_original(user_id: str, doc_hash: str) -> bool:
    try:
        return original_path(user_id, doc_hash).is_file()
    except ValueError:
        return False


def read_original(user_id: str, doc_hash: str) -> Optional[bytes]:
    try:
        return original_path(user_id, doc_hash).read_bytes()
    except (ValueError, OSError):
        return None


def delete_original(user_id: str, doc_hash: str) -> bool:
    try:
        original_path(user_id, doc_hash).unlink()
        return True
    except (ValueError, OSError):
        return False


def delete_user_files(user_id: str, keep: Iterable[str] = ()) -> int:
    """Remove the user's store directory; returns how many files it held. Originals whose hash
    is in ``keep`` (documents they shared with a team, which the team keeps) stay in place, so
    team downloads keep resolving."""
    try:
        path = _user_dir(user_id)
    except ValueError:
        return 0
    if not path.is_dir():
        return 0
    kept = {h for h in keep or () if isinstance(h, str)}
    files = [p for p in path.iterdir() if p.is_file() and not p.name.startswith(".tmp-")]
    if not kept:
        shutil.rmtree(path, ignore_errors=True)
        return len(files)
    removed = 0
    for p in path.iterdir():
        if p.name in kept:
            continue
        try:
            if p.is_dir():
                shutil.rmtree(p, ignore_errors=True)
            else:
                p.unlink()
                removed += 1 if not p.name.startswith(".tmp-") else 0
        except OSError:
            pass
    return removed
