"""An email's attachments are read as documents of their own (B7).

A client emails a spreadsheet and says in the message what it is. The email is the context; the attachment is the
evidence. Each attachment the readers support (csv, Excel, PDF, Word, a photo or scan) becomes a child document of the
email (``parent_document_id``, no ``parent_pages``), classified and read like any upload. The email's own read stops
with the halt ``split_into_documents`` (the same one a split PDF gets), so it counts nothing and shows no empty record:
the children count, never the email and its attachments both.

An email with no such attachment is read as before (its text). This module is the pure part: choosing the attachments
and wording the email's message. It reads no store.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from backend.app.adapters.parsers.email_parser import read_email_file
from backend.app.adapters.parsers.email_reader import EmailError
from backend.app.services.parser_service import ParserService
from backend.app.services.upload_validation import MACRO_EXTENSIONS, UploadRejected, check_file, safe_file_name

MAX_ATTACHMENTS = 50
MAX_ATTACHMENT_BYTES = 25 * 1024 * 1024
_KINDS = frozenset({"csv", "excel", "xls", "pdf", "docx", "doc", "image"})


@dataclass(frozen=True)
class Attachment:
    file_name: str
    content: bytes
    mime_type: str


def is_email(file_name: str | None, mime_type: str | None) -> bool:
    return ParserService.parser_kind(Path(file_name or ""), mime_type) == "email"


def readable_attachments(path: Path) -> list[Attachment]:
    """The attachments of the email file (and of the messages forwarded in it) that are read as documents, in order:
    a supported type, not shown inline in the message, not a macro file, whose bytes fit their name. A message that
    cannot be opened has none (the email read then says why)."""

    try:
        package = read_email_file(Path(path))
    except EmailError:
        return []
    found: list[Attachment] = []
    for part in package.all_attachments():
        if part.inline or part.note or not part.data:
            continue
        name = safe_file_name(part.name)
        if name is None or Path(name.lower()).suffix in MACRO_EXTENSIONS:
            continue
        if ParserService.parser_kind(Path(name), None) not in _KINDS:
            continue
        try:
            checked = check_file(name, None, part.data, MAX_ATTACHMENT_BYTES,
                                 lambda n, t: ParserService.parser_kind(Path(n), t) is not None)
        except UploadRejected:
            continue
        found.append(Attachment(checked.file_name, part.data, checked.content_type))
        if len(found) == MAX_ATTACHMENTS:
            break
    return found


def message(names: list[str]) -> str:
    count = len(names)
    if count == 1:
        return f"This email has an attachment, added as a document of its own: {names[0]}. The email itself counts nothing."
    return (f"This email has {count} attachments, each added as a document of its own: {', '.join(names)}. "
            "The email itself counts nothing.")
