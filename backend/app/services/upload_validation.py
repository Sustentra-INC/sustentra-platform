"""Checks on an uploaded file that do not depend on where it will be stored (BE-6, request-reply files).

Document upload decides what may be uploaded by name and media type (``api/documents.is_readable_upload``: the files
the readers can open). A reply file adds what that check leaves to the readers: the bytes must be what the name says
(an .exe renamed .pdf is refused, 415) and the stored content type comes from the bytes, never from the client's
header. Pure functions; the routes turn ``UploadRejected`` into ``{"detail": "<code>"}``.
"""

from __future__ import annotations

import io
import re
import unicodedata
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from backend.app.services import image_pages
from backend.app.services.parser_service import (
    CSV_EXTENSIONS,
    DOC_EXTENSIONS,
    DOCX_EXTENSIONS,
    EMAIL_EXTENSIONS,
    EXCEL_EXTENSIONS,
    LEGACY_EXCEL_EXTENSIONS,
    PDF_EXTENSIONS,
    TEXT_EXTENSIONS,
    ParserService,
)

MAX_FILE_NAME = 200
_TEXT_PROBE = 8192
_OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_OUTLOOK = "application/vnd.ms-outlook"
_BAD_NAME_CHARS = re.compile(r'[\\/:*?"<>|]')
_BIDI = frozenset(chr(c) for c in (*range(0x202A, 0x202F), *range(0x2066, 0x206A), 0x200E, 0x200F, 0x061C))
# Programs: Windows (MZ), ELF, Mach-O (fat and thin, both byte orders), scripts (#!).
_BINARY_EXECUTABLE_STARTS = (b"MZ", b"\x7fELF", b"\xca\xfe\xba\xbe", b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe",
                             b"\xfe\xed\xfa\xce", b"\xfe\xed\xfa\xcf")
_EXECUTABLE_STARTS = (*_BINARY_EXECUTABLE_STARTS, b"#!")
_TEXT_TYPES = {"csv": "text/csv", "text": "text/plain", "email": "message/rfc822"}
# The extensions a stored file may carry, by reader. A file with none of them (a name ending .exe, or no extension, that a
# client called application/pdf) is refused: what a download is called says what it is.
_EXTENSIONS = {
    "pdf": PDF_EXTENSIONS, "image": {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".heic", ".heif"}, "excel": EXCEL_EXTENSIONS,
    "xls": LEGACY_EXCEL_EXTENSIONS, "docx": DOCX_EXTENSIONS, "doc": DOC_EXTENSIONS, "csv": CSV_EXTENSIONS, "text": TEXT_EXTENSIONS,
    "email": EMAIL_EXTENSIONS,
}


# Office files that carry macros (or are binary containers that can): refused from clients (BE-8).
MACRO_EXTENSIONS = frozenset({".xlsm", ".xlsb", ".xltm", ".xlam", ".docm", ".dotm", ".pptm", ".potm", ".ppam",
                              ".ppsm", ".sldm"})


def refuses_macros(file_name: str | None, content: bytes | None = None) -> bool:
    """True for a macro-enabled Office file: by its extension, or (when the bytes are given) an Office Open XML
    package that holds a ``vbaProject.bin`` whatever it is called. Same refusal as an executable:
    415 ``unsupported_type``."""

    if isinstance(file_name, str) and Path(file_name.strip().lower()).suffix in MACRO_EXTENSIONS:
        return True
    if content and content.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as package:
                return any(n.lower().endswith("vbaproject.bin") for n in package.namelist())
        except (zipfile.BadZipFile, ValueError, OSError):
            return False
    return False


class UploadRejected(Exception):
    """A file that cannot be accepted: the HTTP status and the ``detail`` code."""

    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status, self.code = status, code


@dataclass(frozen=True)
class CheckedFile:
    file_name: str  # safe for display, storage and a Content-Disposition header
    content_type: str  # from the bytes
    size_bytes: int


def safe_file_name(raw: str | None) -> str | None:
    """The name a person sees and a download carries: no folders (``../x.pdf`` is ``x.pdf``), no control, bidi or
    path-special characters, one space at most between words, NFC, at most 200 characters with the extension kept.
    Any script is fine. None when nothing is left."""

    if not isinstance(raw, str):
        return None
    try:
        raw.encode("utf-8")
    except UnicodeEncodeError:  # a lone surrogate (JSON "\ud800"): cannot be stored
        return None
    name = unicodedata.normalize("NFC", raw).replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(" " if ch.isspace() else ch for ch in name if ch not in _BIDI)
    name = "".join(ch for ch in name if not unicodedata.category(ch).startswith("C") or ch == " ")
    name = _BAD_NAME_CHARS.sub("_", name)
    name = " ".join(name.split()).strip(" .")
    if not name or set(name) <= {"_"}:
        return None
    if len(name) > MAX_FILE_NAME:
        suffix = Path(name).suffix
        suffix = suffix if 0 < len(suffix) <= 16 else ""
        name = name[: MAX_FILE_NAME - len(suffix)].rstrip(" .") + suffix
    return name


def _is_text(content: bytes) -> bool:
    head = content[:_TEXT_PROBE]
    return b"\x00" not in head and not head.startswith(_EXECUTABLE_STARTS)


def sniff_content_type(kind: str, content: bytes) -> str | None:
    """The file's media type from its bytes when they fit the reader ``kind`` its name and type select
    (``ParserService.parser_kind``); None when they do not."""

    if kind == "pdf":
        return "application/pdf" if b"%PDF-" in content[:1024] else None  # browsers accept junk before the header
    if kind == "image":
        if content.startswith(b"\x89PNG\r\n\x1a\n"):
            return "image/png"
        if content.startswith(b"\xff\xd8\xff"):
            return "image/jpeg"
        if content.startswith((b"II*\x00", b"MM\x00*")):
            return "image/tiff"
        if image_pages.sniff(content[:16]) == "heic":
            return "image/heic"
        return None
    if kind in ("excel", "docx"):
        return (_XLSX if kind == "excel" else _DOCX) if content.startswith(b"PK\x03\x04") else None
    if kind == "xls":
        return "application/vnd.ms-excel" if content.startswith(_OLE) else None
    if kind == "doc":  # Word 97-2003, or a .docx saved under the old name (the reader routes it by its bytes)
        if content.startswith(_OLE):
            return "application/msword"
        return _DOCX if content.startswith(b"PK\x03\x04") else None
    if kind in _TEXT_TYPES:
        return _TEXT_TYPES[kind] if _is_text(content) else None
    return None


def check_file(file_name: str | None, client_type: str | None, content: bytes, max_bytes: int,
               readable: Callable[[str, str | None], bool]) -> CheckedFile:
    """The file's name, size and bytes against the rules. ``readable(name, client_type)`` is document upload's own
    name-and-type check (``documents.is_readable_upload``). 422 ``invalid_file_name`` / ``empty_file``, 413
    ``file_too_large``, 415 ``unsupported_type``."""

    name = safe_file_name(file_name)
    if name is None:
        raise UploadRejected(422, "invalid_file_name")
    if not content:
        raise UploadRejected(422, "empty_file")
    if len(content) > max_bytes:
        raise UploadRejected(413, "file_too_large")
    # A program is refused whatever it is named and whatever it embeds: a "%PDF-" in its first KB must not rescue it.
    if content.startswith(_EXECUTABLE_STARTS):
        raise UploadRejected(415, "unsupported_type")
    if not readable(name, client_type):
        raise UploadRejected(415, "unsupported_type")
    kind = ParserService.parser_kind(Path(name), client_type)
    if kind is None or Path(name).suffix.lower() not in _EXTENSIONS[kind]:
        raise UploadRejected(415, "unsupported_type")
    if kind == "email" and Path(name).suffix.lower() == ".msg":  # an Outlook message is a compound file, not text
        content_type = _OUTLOOK if content.startswith(_OLE) else None
    else:
        content_type = sniff_content_type(kind, content)
    if content_type is None:
        raise UploadRejected(415, "unsupported_type")
    return CheckedFile(file_name=name, content_type=content_type, size_bytes=len(content))
