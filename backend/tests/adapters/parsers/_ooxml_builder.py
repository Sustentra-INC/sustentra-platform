"""Office packages for the zip-bomb tests.

Crafted workbooks start from a real openpyxl-saved workbook and then replace, add, move or re-declare parts, so
each one is a file openpyxl would really open (a bare ``<Types/>`` skeleton has no workbook part, and openpyxl
opens nothing in it). Large parts are written in chunks straight into the zip, so a bomb never sits in memory.
"""

from __future__ import annotations

import io
import zipfile
from collections.abc import Iterable, Iterator
from pathlib import Path

MIB = 1024 * 1024
MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
SHARED_STRINGS_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"
WORKBOOK_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"
STYLES_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"
CORE_TYPE = "application/vnd.openxmlformats-package.core-properties+xml"
SHEET_OPEN = f'<worksheet xmlns="{MAIN_NS}">'

Part = bytes | str | Iterable[str] | None  # None drops the entry


def repeat(head: str, unit: str, count: int, tail: str) -> Iterator[str]:
    """``head`` + ``unit`` * ``count`` + ``tail``, in chunks of 65,536 units."""

    yield head
    block = unit * 65_536
    full, rest = divmod(count, 65_536)
    for _ in range(full):
        yield block
    yield unit * rest
    yield tail


def png(size: int = 4) -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (size, size), "red").save(buffer, "PNG")
    return buffer.getvalue()


def _write(archive: zipfile.ZipFile, name: str, part: bytes | str | Iterable[str]) -> None:
    if isinstance(part, bytes):
        archive.writestr(name, part)
    elif isinstance(part, str):
        archive.writestr(name, part.encode())
    else:
        with archive.open(name, "w", force_zip64=True) as handle:
            for chunk in part:
                handle.write(chunk.encode())


def rebuild(source: Path, target: Path, *, parts: dict[str, Part] | None = None,
            subs: dict[str, list[tuple[str, str]]] | None = None, types: str = "", workbook_rels: str = "") -> Path:
    """Copy ``source`` to ``target``. ``parts`` replaces, adds (or with None drops) entries; ``subs`` applies text
    replacements to an entry; ``types`` is added to ``[Content_Types].xml`` and ``workbook_rels`` to
    ``xl/_rels/workbook.xml.rels``."""

    parts = dict(parts or {})
    subs = subs or {}
    with zipfile.ZipFile(source) as src, zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as out:
        for info in src.infolist():
            name = info.filename
            if name in parts:
                part = parts.pop(name)
                if part is not None:
                    _write(out, name, part)
                continue
            raw = src.read(name)
            if name not in subs and name not in ("[Content_Types].xml", "xl/_rels/workbook.xml.rels"):
                out.writestr(name, raw)
                continue
            data = raw.decode()
            for old, new in subs.get(name, []):
                assert old in data, (name, old)
                data = data.replace(old, new)
            if name == "[Content_Types].xml" and types:
                data = data.replace("</Types>", types + "</Types>")
            if name == "xl/_rels/workbook.xml.rels" and workbook_rels:
                data = data.replace("</Relationships>", workbook_rels + "</Relationships>")
            out.writestr(name, data.encode())
        for name, part in parts.items():
            if part is not None:
                _write(out, name, part)
    return target


def override(part_name: str, content_type: str) -> str:
    return f'<Override PartName="{part_name}" ContentType="{content_type}"/>'


def relationship(rel_id: str, rel_type: str, target: str, external: bool = False) -> str:
    mode = ' TargetMode="External"' if external else ""
    return f'<Relationship Id="{rel_id}" Type="{REL_NS}/{rel_type}" Target="{target}"{mode}/>'


def base_workbook(path: Path, *, chartsheet: bool = False, rich: bool = False) -> Path:
    """A real workbook: a data sheet (and with ``chartsheet`` a chartsheet). With ``rich`` the data sheet also has
    a comment (so legacy VML), an image, a chart and a table."""

    from openpyxl import Workbook
    from openpyxl.chart import BarChart, Reference

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Data"
    sheet.append(["Metric", "Value"])
    for index in range(5):
        sheet.append([f"m{index}", index])
    if rich:
        from openpyxl.comments import Comment
        from openpyxl.drawing.image import Image
        from openpyxl.worksheet.table import Table

        sheet["A1"].comment = Comment("Checked against the bill", "Reviewer")
        sheet.add_image(Image(io.BytesIO(png())), "D2")
        chart = BarChart()
        chart.add_data(Reference(sheet, min_col=2, min_row=1, max_row=6), titles_from_data=True)
        sheet.add_chart(chart, "F2")
        sheet.add_table(Table(ref="A1:B6", displayName="Usage"))
        sheet.merge_cells("D10:E10")
    if chartsheet:
        chart = BarChart()
        chart.add_data(Reference(sheet, min_col=2, min_row=1, max_row=6), titles_from_data=True)
        workbook.create_chartsheet("Chart").add_chart(chart)
    workbook.save(path)
    return path


def workbook_bytes() -> bytes:
    from openpyxl import Workbook

    workbook = Workbook()
    workbook.active.append(["Embedded", 1])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


DOCUMENT_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"


def docx(path: Path, body: str = "Bill", *, parts: dict[str, Part] | None = None, types: str = "",
         document_rels: str = "", document_type: str = DOCUMENT_TYPE) -> Path:
    """A minimal Word package with a body paragraph, plus any extra ``parts``."""

    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml",
                         f'<Types xmlns="{CT_NS}"><Default Extension="rels" '
                         'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                         '<Default Extension="xml" ContentType="application/xml"/>'
                         f'<Override PartName="/word/document.xml" ContentType="{document_type}"/>{types}</Types>')
        archive.writestr("_rels/.rels", f'<Relationships xmlns="{PKG_REL_NS}">'
                         + relationship("rId1", "officeDocument", "word/document.xml") + "</Relationships>")
        archive.writestr("word/_rels/document.xml.rels",
                         f'<Relationships xmlns="{PKG_REL_NS}">{document_rels}</Relationships>')
        for name, part in (parts or {}).items():
            if part is not None:
                _write(archive, name, part)
        if "word/document.xml" not in (parts or {}):
            archive.writestr("word/document.xml",
                             f'<w:document xmlns:w="{W_NS}"><w:body><w:p><w:r><w:t>{body}</w:t></w:r></w:p>'
                             "</w:body></w:document>")
    return path
