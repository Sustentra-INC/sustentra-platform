"""Zip bombs: small on disk, huge once inflated. The Word and Excel readers refuse them unread."""

from __future__ import annotations

import io
import tracemalloc
import zipfile
from pathlib import Path

import pytest

from backend.app.adapters.parsers.docx_parser import DocxError, DocxParser, docx_text
from backend.app.adapters.parsers.excel_parser import ExcelParser
from backend.app.services.document_content_service import UnreadableContent, document_content
from backend.app.services.parser_service import ParserService
from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService

NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
MIB = 1024 * 1024


def _part(size: int) -> str:
    """A header part of about ``size`` bytes of text (it deflates a thousand-fold)."""

    filler = "A" * 1000
    runs = f"<w:p><w:r><w:t>{filler}</w:t></w:r></w:p>" * max(1, size // (len(filler) + 30))
    return f"<w:hdr {NS}>{runs}</w:hdr>"


def _bomb(tmp_path: Path, headers: int, size: int, name: str = "bomb.docx") -> Path:
    path = tmp_path / name
    part = _part(size)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        archive.writestr("word/document.xml", f"<w:document {NS}><w:body><w:p><w:r><w:t>Bill</w:t></w:r></w:p></w:body></w:document>")
        for index in range(headers):
            archive.writestr(f"word/header{index + 1}.xml", part)
    return path


def test_docx_with_many_large_headers_is_refused_without_inflating_them(tmp_path: Path) -> None:
    path = _bomb(tmp_path, headers=48, size=6 * MIB)  # ~290 MiB once inflated
    assert path.stat().st_size < 2 * MIB
    tracemalloc.start()
    try:
        with pytest.raises(DocxError, match="too large"):
            docx_text(path)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 100 * MIB


def test_docx_total_budget_counts_parts_each_under_the_part_cap(tmp_path: Path) -> None:
    path = _bomb(tmp_path, headers=4, size=3 * MIB)  # 12 MiB of headers > 10 MiB total
    with pytest.raises(DocxError, match="too large"):
        docx_text(path)


def test_docx_single_oversize_part_is_refused(tmp_path: Path) -> None:
    path = _bomb(tmp_path, headers=1, size=9 * MIB)
    with pytest.raises(DocxError, match="too large"):
        docx_text(path)


def test_docx_with_too_many_header_parts_is_refused(tmp_path: Path) -> None:
    path = _bomb(tmp_path, headers=40, size=1000)
    with pytest.raises(DocxError, match="too large"):
        docx_text(path)


def test_docx_with_an_understated_header_cannot_slip_past(tmp_path: Path) -> None:
    path = _bomb(tmp_path, headers=1, size=2 * MIB)
    raw = bytearray(path.read_bytes())
    # Patch the central directory's declared size of the header (the last entry) down to 100 bytes.
    marker = b"word/header1.xml"
    central = raw.rindex(marker) - 46
    assert raw[central:central + 4] == b"PK\x01\x02"
    raw[central + 24:central + 28] = (100).to_bytes(4, "little")
    path.write_bytes(bytes(raw))
    try:
        text = docx_text(path)
    except (DocxError, zipfile.BadZipFile):
        return
    assert len(text) < 2 * MIB  # truncated at the declared size, never the inflated size


def test_a_normal_docx_still_reads(tmp_path: Path) -> None:
    path = _bomb(tmp_path, headers=3, size=2000)
    assert docx_text(path).splitlines()[-1] == "Bill" or "Bill" in docx_text(path)


def test_oversize_docx_parser_output_fails_and_halts_as_unreadable(tmp_path: Path) -> None:
    path = _bomb(tmp_path, headers=48, size=6 * MIB)
    output = DocxParser().parse(path, "DOC-1", "RUN-1")
    assert output["status"] == "failed"
    assert output["warnings"][0]["code"] == "unreadable_docx"
    assert "too large" in output["warnings"][0]["message"]
    assert PipelineOrchestrationService._unreadable_halt(output)["code"] == "unreadable_document"
    via_service = ParserService().parse_document(path, "DOC-1", "RUN-1")
    assert via_service["status"] == "failed"


def test_document_viewer_refuses_the_bomb_with_a_readable_message(tmp_path: Path) -> None:
    path = _bomb(tmp_path, headers=48, size=6 * MIB)
    with pytest.raises(UnreadableContent, match="too large"):
        document_content(path)


def _xlsx_bomb(tmp_path: Path, shared_strings_bytes: int = 0, sheets: int = 0, sheet_bytes: int = 0, name: str = "bomb.xlsx") -> Path:
    path = tmp_path / name
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("xl/workbook.xml", "<workbook/>")
        if shared_strings_bytes:
            archive.writestr("xl/sharedStrings.xml", "<sst>" + "<si><t>AAAAAAAAAA</t></si>" * (shared_strings_bytes // 25) + "</sst>")
        for index in range(sheets):
            archive.writestr(f"xl/worksheets/sheet{index + 1}.xml", "<worksheet>" + "<row/>" * (sheet_bytes // 6) + "</worksheet>")
    return path


def test_xlsx_with_a_huge_shared_strings_part_fails_as_too_large(tmp_path: Path) -> None:
    path = _xlsx_bomb(tmp_path, shared_strings_bytes=60 * MIB)
    assert path.stat().st_size < 2 * MIB
    output = ExcelParser().parse(path, "DOC-1", "RUN-1")
    assert output["status"] == "failed"
    assert output["warnings"][0]["code"] == "workbook_too_large"
    assert PipelineOrchestrationService._unreadable_halt(output)["code"] == "unreadable_document"


def test_xlsx_with_sheets_over_the_total_budget_fails_as_too_large(tmp_path: Path) -> None:
    path = _xlsx_bomb(tmp_path, sheets=6, sheet_bytes=50 * MIB)  # 300 MiB of sheet XML
    assert ExcelParser().parse(path, "DOC-1", "RUN-1")["warnings"][0]["code"] == "workbook_too_large"
    with pytest.raises(UnreadableContent, match="too large"):
        document_content(path, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def test_a_normal_xlsx_still_opens_and_a_non_zip_still_fails_as_before(tmp_path: Path) -> None:
    openpyxl = pytest.importorskip("openpyxl")
    workbook = openpyxl.Workbook()
    workbook.active.append(["Metric", "Value"])
    good = tmp_path / "good.xlsx"
    workbook.save(good)
    assert ExcelParser().parse(good, "DOC-1", "RUN-1")["status"] == "parsed"
    junk = tmp_path / "junk.xlsx"
    junk.write_bytes(b"not a zip")
    assert ExcelParser().parse(junk, "DOC-1", "RUN-1")["warnings"][0]["code"] == "workbook_load_failed"


def test_archive_with_too_many_entries_is_refused(tmp_path: Path) -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml", f"<w:document {NS}><w:body/></w:document>")
        for index in range(5_001):
            archive.writestr(f"word/media/{index}.bin", b"")
    path = tmp_path / "many.docx"
    path.write_bytes(buffer.getvalue())
    with pytest.raises(DocxError, match="too large"):
        docx_text(path)
