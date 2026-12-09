"""An email's attachments are read as documents of their own (B7).

A client emails a spreadsheet and says in the message what it is. The email is the context; the attachment is the
evidence. Each attachment the readers support (csv, Excel, PDF, Word, a photo or scan) becomes a child document of the
email (``parent_document_id``, no ``parent_pages``), classified and read like any upload. The email's own read stops
with the halt ``split_into_documents`` (the same one a split PDF gets), so it counts nothing and shows no empty record:
the children count, never the email and its attachments both.

An email with no such attachment is read as before (its text). This module is the pure part: choosing the attachments,
telling each one apart (``key``) and wording the email's message. It reads no store.

Not an attachment: an inline image the message body shows (a signature logo, ``cid:`` in the HTML, or marked inline),
a small image typical of a signature, a macro file, a program, a file whose bytes do not fit its name, a type no reader
supports (a zip). Past ``MAX_ATTACHMENTS`` the rest are not added and the email's message says how many.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

from backend.app.adapters.parsers.email_parser import read_email_file
from backend.app.adapters.parsers.email_reader import EmailError, EmailPackage, EmailPart
from backend.app.core.config import get_settings
from backend.app.services.parser_service import ParserService
from backend.app.services.upload_validation import UploadRejected, check_file, refuses_macros, safe_file_name

MAX_ATTACHMENTS = 50
SMALL_IMAGE_BYTES = 20 * 1024  # a logo, a badge or a social icon; a photo of a bill is far larger
_KINDS = frozenset({"csv", "excel", "xls", "pdf", "docx", "doc", "image"})
_CID = re.compile(r"""cid:\s*([^"'\s>)]+)""", re.IGNORECASE)
_SIGNATURE_NAME = re.compile(r"^(?:image\d{3}|outlook-[\w.-]*|logo|signature|banner|icon|spacer|pixel)\b", re.IGNORECASE)
# A number with a unit of energy, fuel, mass or volume: "7,503 gallons", "29990 kWh", "12.5 therms".
_QUANTITY = re.compile(
    r"\d[\d,]*(?:\.\d+)?\s*(?:kwh|mwh|gwh|gal(?:lons?)?|therms?|ccf|mcf|scf|mmbtu|dth|litres?|liters?|lbs?|pounds?|kg|"
    r"kilograms?|tonnes?|tons?|cubic\s+(?:feet|meters?))\b", re.IGNORECASE)
BODY_QUANTITIES_NOTE = "The email's text also mentions quantities; check them."


@dataclass(frozen=True)
class Attachment:
    file_name: str
    content: bytes
    mime_type: str
    key: str  # ``<position in the email>:<sha256 of the bytes>``: what makes it this attachment, whatever it is called


@dataclass
class Found:
    attachments: list[Attachment] = field(default_factory=list)
    not_added: int = 0  # readable attachments past the limit
    body_has_quantities: bool = False
    skipped_images: list[str] = field(default_factory=list)  # images left out as signature or inline images


def is_email(file_name: str | None, mime_type: str | None) -> bool:
    return ParserService.parser_kind(Path(file_name or ""), mime_type) == "email"


def _walk(package: EmailPackage) -> list[tuple[EmailPart, set[str]]]:
    """Each attachment, in ``all_attachments`` order, with the Content-IDs its own message's HTML shows."""

    own = {m.group(1).strip("<>").lower() for m in _CID.finditer(package.body_html or "")}
    found = [(part, own) for part in package.attachments]
    for nested in package.nested:
        found += _walk(nested)
    return found


def _bodies(package: EmailPackage) -> str:
    return "\n".join([package.body_text or "", *(_bodies(n) for n in package.nested)])


def _is_signature_image(part: EmailPart, shown: set[str], kind: str | None) -> bool:
    if part.inline:
        return True
    if part.content_id and part.content_id.lower() in shown:
        return True
    if kind != "image":
        return False
    return part.size < SMALL_IMAGE_BYTES or bool(_SIGNATURE_NAME.match(Path(part.name).stem))


def find(path: Path) -> Found:
    """What is read of the email file (and of the messages forwarded in it); nothing for a message that cannot be
    opened (the email read then says why)."""

    try:
        package = read_email_file(Path(path))
    except EmailError:
        return Found()
    found = Found(body_has_quantities=bool(_QUANTITY.search(_bodies(package))))
    max_bytes = get_settings().max_upload_bytes
    for position, (part, shown) in enumerate(_walk(package)):
        if part.note or not part.data:
            continue
        name = safe_file_name(part.name)
        if name is None or refuses_macros(name, part.data):
            continue
        kind = ParserService.parser_kind(Path(name), None)
        if kind not in _KINDS:
            continue
        if _is_signature_image(part, shown, kind):
            found.skipped_images.append(name)
            continue
        try:
            checked = check_file(name, None, part.data, max_bytes,
                                 lambda n, t: ParserService.parser_kind(Path(n), t) is not None)
        except UploadRejected:
            continue
        if len(found.attachments) == MAX_ATTACHMENTS:
            found.not_added += 1
            continue
        key = f"{position}:{hashlib.sha256(part.data).hexdigest()}"
        found.attachments.append(Attachment(checked.file_name, part.data, checked.content_type, key))
    return found


def message(found: Found) -> str:
    names = [a.file_name for a in found.attachments]
    if len(names) == 1:
        text = f"This email has an attachment, added as a document of its own: {names[0]}. The email itself counts nothing."
    else:
        text = (f"This email has {len(names)} attachments, each added as a document of its own: {', '.join(names)}. "
                "The email itself counts nothing.")
    if found.not_added:
        text += (f" {found.not_added} more attachment{'s were' if found.not_added != 1 else ' was'} not added "
                 f"(at most {MAX_ATTACHMENTS} are).")
    if found.skipped_images:
        shown = ", ".join(found.skipped_images[:5])
        more = len(found.skipped_images) - 5
        text += (f" {len(found.skipped_images)} image{'s were' if len(found.skipped_images) != 1 else ' was'} not added "
                 f"(they look like signature or inline images): {shown}{f' +{more}' if more > 0 else ''}.")
    if found.body_has_quantities:
        text += f" {BODY_QUANTITIES_NOTE}"
    return text
