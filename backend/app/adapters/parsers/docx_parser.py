"""Word (.docx) parser adapter.

A .docx file is a zip of XML parts; the body text lives in ``word/document.xml``.
Paragraphs become lines and each table row becomes one tab-separated line, in the
order they appear, so the layout-aware extractors read Word bills the way they read
tab-separated text (label/value pairs and usage tables). Headers and footers are
read too (utility names and account numbers often sit there).

Only the standard library is used. The XML is refused if it declares a DOCTYPE
(no entity tricks). The parts read are capped in size, in number and together (a
header-part zip bomb is small on disk and huge once inflated), and refused unread.
"""

from __future__ import annotations

import zipfile
from pathlib import Path
from xml.etree import ElementTree

from backend.app.adapters.parsers.base import build_failed_parser_output, build_warning
from backend.app.adapters.parsers.zip_budget import (
    ArchiveTooLarge,
    ArchiveUnsafe,
    PackageMap,
    check_budget,
    read_bounded,
    scan_part,
)
from backend.app.adapters.parsers.text_parser import TextParser

PARSER_NAME = "docx_parser"
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_MAX_PART_BYTES = 8 * 1024 * 1024
MAX_DOCX_TEXT_BYTES = 10 * 1024 * 1024  # uncompressed body, header and footer parts together
_MAX_XML_TOTAL_BYTES = 64 * 1024 * 1024  # every XML entry together, read or not
_MAX_BINARY_PART_BYTES = 25 * 1024 * 1024
_MAX_BINARY_TOTAL_BYTES = 128 * 1024 * 1024
_MAX_ELEMENTS = 1_000_000  # per part: about 100 MB once ElementTree holds them
_MAX_HEADER_FOOTER_PARTS = 200  # three of each per section; the byte budget is what stops a bomb


class DocxError(ValueError):
    pass


def _is_read_part(name: str) -> bool:
    return name == "word/document.xml" or (name.startswith(("word/header", "word/footer")) and name.endswith(".xml"))


def _scan_every_entry(archive: zipfile.ZipFile) -> None:
    """Every entry, whatever its name, is size-budgeted and scanned as XML (ElementTree keeps every element, so
    their number is bounded first); only clearly binary entries (media, fonts, .bin) are budgeted by size alone."""

    package = PackageMap(archive)
    xml_total = 0
    binary_total = 0
    for info in archive.infolist():
        name = info.filename
        if info.is_dir() or name == "[Content_Types].xml" or name.endswith(".rels"):
            continue
        if package.exempt(name):
            binary_total += info.file_size
            if info.file_size > _MAX_BINARY_PART_BYTES or binary_total > _MAX_BINARY_TOTAL_BYTES:
                raise ArchiveTooLarge("A part of the file is too large to read.")
            continue
        xml_total += info.file_size
        if info.file_size > _MAX_PART_BYTES or xml_total > _MAX_XML_TOTAL_BYTES:
            raise ArchiveTooLarge("A part of the file is too large to read.")
        with archive.open(info) as stream:
            scan_part(stream, max_elements=_MAX_ELEMENTS, strict=True)


def _read_part(archive: zipfile.ZipFile, name: str) -> bytes | None:
    try:
        info = archive.getinfo(name)
    except KeyError:
        return None
    data = read_bounded(archive, info, _MAX_PART_BYTES)
    if b"<!DOCTYPE" in data[:4096].upper():
        raise DocxError("The Word document declares a DOCTYPE, which is not accepted.")
    return data


def _paragraph_text(paragraph: ElementTree.Element) -> str:
    parts: list[str] = []
    for node in paragraph.iter():
        if node.tag == f"{_W}t" and node.text:
            parts.append(node.text)
        elif node.tag == f"{_W}tab":
            parts.append("\t")
        elif node.tag in (f"{_W}br", f"{_W}cr"):
            parts.append("\n")
    return "".join(parts)


def _lines(xml: bytes) -> list[str]:
    root = ElementTree.fromstring(xml)
    body = root.find(f"{_W}body")
    container = body if body is not None else root
    lines: list[str] = []
    for child in container:
        if child.tag == f"{_W}p":
            lines.extend(_paragraph_text(child).split("\n"))
        elif child.tag == f"{_W}tbl":
            for row in child.iter(f"{_W}tr"):
                cells = [
                    " ".join(t for t in (_paragraph_text(p).strip() for p in cell.iter(f"{_W}p")) if t)
                    for cell in row.findall(f"{_W}tc")
                ]
                if any(cells):
                    lines.append("\t".join(cells))
    return lines


def docx_text(path: Path) -> str:
    """The document as text: header lines, then the body, then footer lines."""

    try:
        with zipfile.ZipFile(path) as archive:
            check_budget(
                archive,
                max_part_bytes=_MAX_PART_BYTES,
                max_total_bytes=MAX_DOCX_TEXT_BYTES,
                counted=_is_read_part,
                max_parts=_MAX_HEADER_FOOTER_PARTS + 1,
            )
            _scan_every_entry(archive)
            names = archive.namelist()
            body = _read_part(archive, "word/document.xml")
            if body is None:
                raise DocxError("This is not a Word document (word/document.xml is missing).")
            headers = sorted(n for n in names if n.startswith("word/header") and n.endswith(".xml"))
            footers = sorted(n for n in names if n.startswith("word/footer") and n.endswith(".xml"))
            lines: list[str] = []
            for name in headers:
                part = _read_part(archive, name)
                if part:
                    lines.extend(_lines(part))
            lines.extend(_lines(body))
            for name in footers:
                part = _read_part(archive, name)
                if part:
                    lines.extend(_lines(part))
    except ArchiveUnsafe as exc:
        raise DocxError("The Word document contains content that can't be read safely (for example a DOCTYPE).") from exc
    except ArchiveTooLarge as exc:
        raise DocxError("The Word document is too large to read.") from exc
    except zipfile.BadZipFile as exc:
        raise DocxError("The file is not a valid .docx (it could not be opened).") from exc
    except ElementTree.ParseError as exc:
        raise DocxError("The Word document's text could not be read.") from exc
    return "\n".join(lines)


class DocxParser(TextParser):
    """Adapter that normalizes .docx files into ``parser_output`` dicts."""

    parser_name = PARSER_NAME

    def parse(self, file_path: str | Path, document_id: str, processing_run_id: str) -> dict:
        try:
            text = docx_text(Path(file_path))
        except DocxError as exc:
            return build_failed_parser_output(
                document_id=document_id,
                processing_run_id=processing_run_id,
                parser_name=self.parser_name,
                warnings=[build_warning("unreadable_docx", str(exc), severity="error")],
            )
        return self.parse_text(text, document_id, processing_run_id, [])
