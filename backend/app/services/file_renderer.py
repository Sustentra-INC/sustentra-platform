"""Serving a stored file back to the browser: download, inline preview and page images.

One implementation for every kind of stored file (a document, a request reply's file). The caller finds the file
(and checks who may see it); this module decides how it is served: the type from the file's own bytes
(``document_file_types.served_type``), the lock-down headers, and PDF pages as PNGs. A refusal is a ``RenderError``
carrying the HTTP status and a reason key; each route words it its own way (documents: a sentence, replies: a code).
"""

from __future__ import annotations

from pathlib import Path

from fastapi.responses import FileResponse, Response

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
    return 1 if content_type.startswith("image/") else None


def pages(path: Path, file_name: str | None) -> dict[str, object]:
    """How many pages the source pane can show (an image is one page)."""

    kind = served_type(path, file_name)
    if kind.media_type == "application/pdf":
        try:
            return {"pages": min(pdf_page_count(path), MAX_PAGES), "kind": "pdf"}
        except Exception as exc:  # unreadable PDF: the pane falls back to the snippet
            raise RenderError(422, PDF_UNREADABLE) from exc
    if kind.previewable:
        return {"pages": 1, "kind": "image"}
    raise RenderError(415, NO_PAGES)


def page_image_response(path: Path, file_name: str | None, page: int) -> Response:
    """One page as a PNG (PDF), or the uploaded image itself (page 1)."""

    kind = served_type(path, file_name)
    headers = {**NO_STORE, "Content-Security-Policy": PREVIEW_CSP["image"]}
    if kind.media_type != "application/pdf":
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
