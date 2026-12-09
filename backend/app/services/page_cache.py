"""A TIFF or HEIC page drawn for the source pane, kept on disk so it is decoded once however many reviewers open it.

This is client data on the host's disk: each entry is a JPEG of a page of an uploaded file (at most 2,500 px long),
named by the SHA-256 of the file's bytes, the page and the drawing settings (``<sha256>-p<page>-<settings>.jpg``), in a
folder private to the process owner (mode 0700), capped in total size (oldest entry first). When a stored file is
deleted or discarded its pages are deleted with it (``forget``, called by the storage services' ``delete_upload``).
A cache that cannot be read or written is skipped, never an error.

Folder: ``PAGE_CACHE_DIR`` if set (always the full cap, whatever the folder); otherwise ``page-cache`` on the data
volume (``/app/data``) when it is writable; otherwise a folder under the system temp folder, which is memory in the
api and reader containers, so it is kept to ``TMPFS_CACHE_MAX_BYTES``.
"""

from __future__ import annotations

import hashlib
import logging
import os
import tempfile
from pathlib import Path

logger = logging.getLogger("sustentra.page_cache")

PAGE_CACHE_MAX_BYTES = 256 * 1024 * 1024
TMPFS_CACHE_MAX_BYTES = 48 * 1024 * 1024
DATA_VOLUME = Path("/app/data")  # the writable volume of the api and reader containers (deploy/docker-compose.prod.yml)


def cache_dir() -> Path:
    configured = os.environ.get("PAGE_CACHE_DIR")
    if configured:
        return Path(configured)
    if DATA_VOLUME.is_dir() and os.access(DATA_VOLUME, os.W_OK):
        return DATA_VOLUME / "page-cache"
    return Path(tempfile.gettempdir()) / "sustentra-page-cache"


def cache_cap(folder: Path) -> int:
    if os.environ.get("PAGE_CACHE_DIR"):
        return PAGE_CACHE_MAX_BYTES  # the operator's choice, whatever the folder is
    try:
        resolved = folder.resolve()
        if resolved.is_relative_to(DATA_VOLUME.resolve()):
            return PAGE_CACHE_MAX_BYTES
        if resolved.is_relative_to(Path(tempfile.gettempdir()).resolve()):
            return TMPFS_CACHE_MAX_BYTES
    except OSError:
        pass
    return PAGE_CACHE_MAX_BYTES


def sha256_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _name(sha256: str, page: int, settings: str) -> str:
    return f"{sha256}-p{page}-{hashlib.sha256(settings.encode()).hexdigest()[:8]}.jpg"


def get(sha256: str, page: int, settings: str) -> bytes | None:
    entry = cache_dir() / _name(sha256, page, settings)
    try:
        if entry.is_file():
            entry.touch()  # recently used
            return entry.read_bytes()
    except OSError:
        pass
    return None


def put(sha256: str, page: int, settings: str, jpeg: bytes) -> None:
    folder = cache_dir()
    try:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        name = _name(sha256, page, settings)
        temporary = folder / f".{name}.{os.getpid()}.tmp"
        temporary.write_bytes(jpeg)
        os.replace(temporary, folder / name)
        trim(folder)
    except OSError as exc:
        logger.warning("page cache not written (%s)", type(exc).__name__)


def trim(folder: Path, limit: int | None = None) -> None:
    """Delete the oldest entries until the folder is within ``limit`` (default: its cap)."""

    limit = cache_cap(folder) if limit is None else limit
    try:
        files = [(f.stat().st_mtime, f.stat().st_size, f) for f in folder.glob("*.jpg")]
    except OSError:
        return
    total = sum(size for _, size, _ in files)
    for _, size, file in sorted(files):
        if total <= limit:
            break
        file.unlink(missing_ok=True)
        total -= size


def forget(sha256: str) -> int:
    """Delete every cached page of the file with this SHA-256. Returns how many were deleted; never raises."""

    deleted = 0
    try:
        for entry in cache_dir().glob(f"{sha256}-p*.jpg"):
            entry.unlink(missing_ok=True)
            deleted += 1
    except OSError as exc:
        logger.warning("page cache not cleared (%s)", type(exc).__name__)
    return deleted


def forget_file(path: Path) -> int:
    """``forget`` for a stored file, found by its path. Only a TIFF or HEIC has cached pages, so any other file (and a
    file that cannot be read) costs one read of its first bytes at most."""

    try:
        with path.open("rb") as handle:
            head = handle.read(16)
        from backend.app.services import image_pages

        if image_pages.sniff(head) not in ("tiff", "heic"):
            return 0
        return forget(sha256_of(path.read_bytes()))
    except OSError:
        return 0
