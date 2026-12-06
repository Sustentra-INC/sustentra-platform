"""Serving a stored file back to the browser: download, inline preview and page images.

One implementation for every kind of stored file (a document, a request reply's file). The caller finds the file
(and checks who may see it); this module decides how it is served: the type from the file's own bytes
(``document_file_types.served_type``), the lock-down headers, and PDF pages as PNGs. A refusal is a ``RenderError``
carrying the HTTP status and a reason key; each route words it its own way (documents: a sentence, replies: a code).
"""

from __future__ import annotations

import hashlib
import logging
import os
import tempfile
from pathlib import Path

from fastapi.responses import FileResponse, Response

from backend.app.services import image_pages
from backend.app.services.document_file_types import served_type

# Served-file headers (S1-BE-001). The API's own CSP/X-Frame-Options win over the proxy defaults
# (deploy/Caddyfile sets them with `?`), so only the preview can be framed, and only by the app itself.
NO_STORE = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}
DOWNLOAD_HEADERS = {
    **NO_STORE,
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; sandbox",
    "X-Frame-Options": "DENY",
}
PREVIEW_HEADERS = {**NO_STORE, "X-Frame-Options": "SAMEORIGIN"}
# Chrome refuses to render a PDF under a `sandbox` CSP; images get the full lockdown.
PREVIEW_CSP = {
    "application/pdf": "frame-ancestors 'self'",
    "image": "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'self'; sandbox",
}

# Page images: the source pane shows a PDF page as a picture so the extracted value can be outlined on it (a framed
# PDF cannot be drawn over). Images are served at their own size.
PAGE_ZOOM = 2.0  # about 144 dpi: sharp text without a heavy image
MAX_PAGES = 500

NOT_PREVIEWABLE = "not_previewable"
NO_PAGES = "no_pages"
PAGE_NOT_FOUND = "page_not_found"
PDF_UNREADABLE = "pdf_unreadable"
PAGE_UNRENDERABLE = "page_unrenderable"
PAGE_IMAGE_UNRENDERABLE = "page_image_unrenderable"  # a TIFF frame or HEIC photo that cannot be drawn
IMAGE_UNREADABLE = "image_unreadable"


logger = logging.getLogger("sustentra.file_renderer")

# A TIFF or HEIC page drawn for the source pane is kept on disk, by (file, page, size), so a page is decoded once
# however many reviewers open it. The folder is private to the process owner and capped; the oldest pages go first.
PAGE_CACHE_MAX_BYTES = 256 * 1024 * 1024


TMPFS_CACHE_MAX_BYTES = 48 * 1024 * 1024  # /tmp is memory in the containers: a cache kept there counts against them
DATA_VOLUME = Path("/app/data")  # the writable volume of the api and reader containers (deploy/docker-compose.prod.yml)


def _page_cache_dir() -> Path:
    """``PAGE_CACHE_DIR`` if set; else a folder on the data volume when there is one and it is writable; else under the
    system temp folder (memory-backed in the containers, so ``_page_cache_cap`` keeps it small)."""

    configured = os.environ.get("PAGE_CACHE_DIR")
    if configured:
        return Path(configured)
    if DATA_VOLUME.is_dir() and os.access(DATA_VOLUME, os.W_OK):
        return DATA_VOLUME / "page-cache"
    return Path(tempfile.gettempdir()) / "sustentra-page-cache"


def _page_cache_cap(folder: Path) -> int:
    """The full cap for a folder on disk, a small one for a folder under the temp folder."""

    try:
        resolved = folder.resolve()
        if resolved.is_relative_to(DATA_VOLUME.resolve()):
            return PAGE_CACHE_MAX_BYTES
        under_temp = resolved.is_relative_to(Path(tempfile.gettempdir()).resolve())
    except OSError:
        under_temp = False
    explicit = bool(os.environ.get("PAGE_CACHE_DIR"))
    return TMPFS_CACHE_MAX_BYTES if under_temp and not explicit else PAGE_CACHE_MAX_BYTES


def _cached_page(path: Path, page: int) -> bytes:
    """The page as a JPEG for the pane: from the cache when drawn before, else drawn (under the decode limit of
    ``image_pages``) and kept. Never fails because of the cache itself."""

    stat = path.stat()
    key = hashlib.sha256(
        f"{path.resolve()}|{stat.st_size}|{stat.st_mtime_ns}|{page}|{image_pages.PANE_LONG_SIDE}"
        f"|{image_pages.PANE_JPEG_QUALITY}".encode()).hexdigest()
    folder = _page_cache_dir()
    cached = folder / f"{key}.jpg"
    try:
        if cached.is_file():
            cached.touch()  # recently used
            return cached.read_bytes()
    except OSError:
        pass
    jpeg = image_pages.page_jpeg(path.read_bytes(), page)
    try:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        temporary = folder / f".{key}.{os.getpid()}.tmp"
        temporary.write_bytes(jpeg)
        os.replace(temporary, cached)
        _trim_page_cache(folder)
    except OSError as exc:
        logger.warning("page cache not written (%s)", type(exc).__name__)
    return jpeg


def _trim_page_cache(folder: Path, limit: int | None = None) -> None:
    limit = _page_cache_cap(folder) if limit is None else limit
    files = [(f.stat().st_mtime, f.stat().st_size, f) for f in folder.glob("*.jpg")]
    total = sum(size for _, size, _ in files)
    for _, size, file in sorted(files):
        if total <= limit:
            break
        file.unlink(missing_ok=True)
        total -= size


class RenderError(Exception):
    def __init__(self, status: int, reason: str) -> None:
        super().__init__(reason)
        self.status, self.reason = status, reason


def download_name(file_name: str | None, fallback: str) -> str:
    name = str(file_name or fallback)
    return "".join(ch for ch in name if ch.isprintable()) or fallback


def download_response(path: Path, file_name: str | None) -> FileResponse:
    return FileResponse(
        path,
        media_type=served_type(path, file_name).media_type,
        filename=download_name(file_name, path.name),
        content_disposition_type="attachment",
        headers=DOWNLOAD_HEADERS,
    )


def preview_response(path: Path, file_name: str | None) -> FileResponse:
    kind = served_type(path, file_name)
    if not kind.previewable:
        raise RenderError(415, NOT_PREVIEWABLE)
    csp = PREVIEW_CSP["application/pdf" if kind.media_type == "application/pdf" else "image"]
    return FileResponse(
        path,
        media_type=kind.media_type,
        filename=download_name(file_name, path.name),
        content_disposition_type="inline",
        headers={**PREVIEW_HEADERS, "Content-Security-Policy": csp},
    )


def pdf_page_count(path: Path) -> int:
    import fitz  # PyMuPDF, already the PDF parser

    with fitz.open(path) as pdf:
        return int(pdf.page_count)


def page_count_of(content_type: str, content: bytes) -> int | None:
    """A file's page count when it is known: a PDF's (None if it cannot be opened), an image's one page."""

    if content_type == "application/pdf":
        import fitz

        try:
            with fitz.open(stream=content, filetype="pdf") as pdf:
                return int(pdf.page_count) or None
        except Exception:
            return None
    if content_type in ("image/tiff", "image/heic", "image/heif"):  # a TIFF holds one page per frame
        try:
            prepared = image_pages.prepare(content)
        except image_pages.ImageRefused:
            return None
        return min(prepared.pages, MAX_PAGES) if prepared is not None else None
    return 1 if content_type.startswith("image/") else None


def pages(path: Path, file_name: str | None) -> dict[str, object]:
    """How many pages the source pane can show (an image is one page; a TIFF has one per frame)."""

    kind = served_type(path, file_name)
    if kind.media_type == "application/pdf":
        try:
            return {"pages": min(pdf_page_count(path), MAX_PAGES), "kind": "pdf"}
        except Exception as exc:  # unreadable PDF: the pane falls back to the snippet
            raise RenderError(422, PDF_UNREADABLE) from exc
    if kind.previewable:
        return {"pages": 1, "kind": "image"}
    if _converted_image(path):  # a TIFF or HEIC is shown as JPEG pages, never as the original bytes
        try:
            prepared = image_pages.prepare(path.read_bytes())
        except image_pages.ImageRefused as exc:
            raise RenderError(422, IMAGE_UNREADABLE) from exc
        if prepared is None:
            raise RenderError(422, IMAGE_UNREADABLE)
        return {"pages": min(prepared.pages, MAX_PAGES), "kind": "image"}
    raise RenderError(415, NO_PAGES)


def _converted_image(path: Path) -> bool:
    """A TIFF or HEIC file, by its own bytes: not shown inline by a browser, so shown page by page as JPEG."""

    with path.open("rb") as handle:
        return image_pages.sniff(handle.read(16)) in ("tiff", "heic")


def page_image_response(path: Path, file_name: str | None, page: int) -> Response:
    """One page as a PNG (PDF), or the uploaded image itself (page 1)."""

    kind = served_type(path, file_name)
    headers = {**NO_STORE, "Content-Security-Policy": PREVIEW_CSP["image"]}
    if kind.media_type != "application/pdf":
        if not kind.previewable and _converted_image(path):
            if not 1 <= page <= MAX_PAGES:
                raise RenderError(404, PAGE_NOT_FOUND)
            try:
                jpeg = _cached_page(path, page)
            except image_pages.FrameUnreadable as exc:
                raise RenderError(404 if exc.code == "page_not_found" else 422,
                                  PAGE_NOT_FOUND if exc.code == "page_not_found" else PAGE_IMAGE_UNRENDERABLE) from exc
            except image_pages.ImageRefused as exc:
                raise RenderError(422, IMAGE_UNREADABLE) from exc
            return Response(content=jpeg, media_type="image/jpeg", headers=headers)
        if not kind.previewable or page != 1:
            raise RenderError(404, PAGE_NOT_FOUND)
        return FileResponse(path, media_type=kind.media_type, headers=headers)
    import fitz

    try:
        with fitz.open(path) as pdf:
            if page < 1 or page > min(pdf.page_count, MAX_PAGES):
                raise RenderError(404, PAGE_NOT_FOUND)
            pixmap = pdf[page - 1].get_pixmap(matrix=fitz.Matrix(PAGE_ZOOM, PAGE_ZOOM), alpha=False)
            png = pixmap.tobytes("png")
    except RenderError:
        raise
    except Exception as exc:
        raise RenderError(422, PAGE_UNRENDERABLE) from exc
    return Response(content=png, media_type="image/png", headers=headers)
