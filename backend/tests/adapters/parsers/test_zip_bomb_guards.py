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
    path = _bomb(tmp_path, headers=250, size=1000)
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


def _sheet_xlsx(tmp_path: Path, sheet_xml_chunks, name: str = "sheet.xlsx") -> Path:
    path = tmp_path / name
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("xl/workbook.xml", "<workbook/>")
        with archive.open("xl/worksheets/sheet1.xml", "w", force_zip64=True) as handle:
            for chunk in sheet_xml_chunks:
                handle.write(chunk.encode())
    return path


def _one_huge_row(megabytes: int):
    yield '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row r="1">'
    block = "<c><v>1</v></c>" * 65_536
    for _ in range(megabytes * 1024 * 1024 // len(block) + 1):
        yield block
    yield "</row></sheetData></worksheet>"


def test_xlsx_with_one_enormous_row_is_refused_with_bounded_memory(tmp_path: Path) -> None:
    path = _sheet_xlsx(tmp_path, _one_huge_row(30))  # about 30 MiB of cells in one row, tiny on disk
    assert path.stat().st_size < 200 * 1024
    tracemalloc.start()
    try:
        output = ExcelParser().parse(path, "DOC-1", "RUN-1")
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert output["status"] == "failed" and output["warnings"][0]["code"] == "workbook_too_large"
    assert peak < 200 * MIB
    assert PipelineOrchestrationService._unreadable_halt(output)["code"] == "unreadable_document"
    with pytest.raises(UnreadableContent, match="too large"):
        document_content(path, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def test_xlsx_with_one_enormous_cell_or_shared_string_is_refused(tmp_path: Path) -> None:
    head = '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row r="1"><c t="inlineStr"><is><t>'
    cell = _sheet_xlsx(tmp_path, [head, "A" * 100_000, "</t></is></c></row></sheetData></worksheet>"], "cell.xlsx")
    assert ExcelParser().parse(cell, "DOC-1", "RUN-1")["warnings"][0]["code"] == "workbook_too_large"
    shared = _xlsx_bomb(tmp_path, name="shared.xlsx")
    with zipfile.ZipFile(shared, "a") as archive:
        archive.writestr("xl/sharedStrings.xml", "<sst><si><t>" + "B" * 40_000 + "</t></si></sst>")
    assert ExcelParser().parse(shared, "DOC-1", "RUN-1")["warnings"][0]["code"] == "workbook_too_large"


def test_xlsx_at_excels_own_limits_still_parses(tmp_path: Path) -> None:
    cells = "".join(f'<c r="A{i}"><v>1</v></c>' for i in range(1, 16_385))
    ok_text = "x" * 32_767
    sheet = ('<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
             f'<row r="1">{cells}</row><row r="2"><c t="inlineStr"><is><t>{ok_text}</t></is></c></row>'
             "</sheetData></worksheet>")
    path = _sheet_xlsx(tmp_path, [sheet], "limits.xlsx")
    from backend.app.adapters.parsers.excel_parser import _check_workbook_budget

    _check_workbook_budget(path.read_bytes())  # no refusal at exactly the limits


def test_a_pivot_cache_does_not_count_against_the_support_budget(tmp_path: Path) -> None:
    path = _xlsx_bomb(tmp_path, name="pivot.xlsx")
    with zipfile.ZipFile(path, "a", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/pivotCache/pivotCacheRecords1.xml", "<r>" + "<x/>" * (15 * MIB) + "</r>")  # 60 MiB, unread
    from backend.app.adapters.parsers.excel_parser import _check_workbook_budget

    _check_workbook_budget(path.read_bytes())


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


# --- what openpyxl keeps whole, and what expat buffers, in the pre-scan itself ----------------------------

_SHEET_OPEN = '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'


def _unknown_elements(count: int):
    yield _SHEET_OPEN + "<sheetPr>"
    block = "<b/>" * 65_536
    for _ in range(count // 65_536 + 1):
        yield block
    yield "</sheetPr><sheetData/></worksheet>"


def _huge_attribute(megabytes: int):
    yield _SHEET_OPEN + '<sheetPr x="'
    block = "A" * (1024 * 1024)
    for _ in range(megabytes):
        yield block
    yield '"/><sheetData/></worksheet>'


_PEAK_SCRIPT = """
import resource, sys
from pathlib import Path
from backend.app.adapters.parsers.excel_parser import ExcelParser
before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
out = ExcelParser().parse(Path(sys.argv[1]), "DOC-1", "RUN-1")
after = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
scale = 1 if sys.platform == "darwin" else 1024
print(out["status"], out["warnings"][0]["code"], (after - before) // scale)
"""


def _parse_in_subprocess(path: Path) -> tuple[str, str, int]:
    """(status, warning code, growth of the process's peak memory in bytes): a real process, so memory held
    inside expat or openpyxl (which tracemalloc cannot see) counts."""

    import subprocess
    import sys

    root = Path(__file__).resolve().parents[4]
    done = subprocess.run([sys.executable, "-c", _PEAK_SCRIPT, str(path)], cwd=root, capture_output=True,
                          text=True, env={"PYTHONPATH": str(root), "PATH": ""}, timeout=300)
    assert done.returncode == 0, done.stderr[-2000:]
    status, code, peak = done.stdout.split()
    return status, code, int(peak)


def test_twenty_million_empty_elements_in_sheetpr_are_refused_with_bounded_memory(tmp_path: Path) -> None:
    path = _sheet_xlsx(tmp_path, _unknown_elements(20_000_000), "elements.xlsx")
    assert path.stat().st_size < 200 * 1024
    status, code, growth = _parse_in_subprocess(path)
    assert (status, code) == ("failed", "workbook_too_large")
    assert growth < 200 * MIB


def test_a_190_mib_attribute_is_refused_before_expat_buffers_it(tmp_path: Path) -> None:
    path = _sheet_xlsx(tmp_path, _huge_attribute(190), "attribute.xlsx")
    assert path.stat().st_size < 400 * 1024
    status, code, growth = _parse_in_subprocess(path)
    assert (status, code) == ("failed", "workbook_too_large")
    assert growth < 200 * MIB


def test_a_doctype_is_refused_as_unsafe_not_as_too_large(tmp_path: Path) -> None:
    path = _sheet_xlsx(tmp_path, ['<!DOCTYPE x [<!ENTITY a "a">]>' + _SHEET_OPEN + "<sheetData/></worksheet>"], "doctype.xlsx")
    output = ExcelParser().parse(path, "DOC-1", "RUN-1")
    assert output["status"] == "failed" and output["warnings"][0]["code"] == "workbook_unsafe"
    assert "large" not in output["warnings"][0]["message"]
    assert "safely" in output["warnings"][0]["message"]
    with pytest.raises(UnreadableContent, match="safely"):
        document_content(path, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def test_a_pretty_printed_real_sheet_with_many_known_elements_still_parses(tmp_path: Path) -> None:
    rows = "\n  ".join(f'<row r="{r}">\n    <c r="A{r}" t="inlineStr"><is><t>v{r}</t></is></c>\n  </row>' for r in range(1, 3001))
    merges = "".join(f'<mergeCell ref="C{r}:D{r}"/>' for r in range(1, 3001))
    sheet = f'{_SHEET_OPEN}<sheetPr><tabColor rgb="FF0000"/></sheetPr><sheetData>\n  {rows}\n</sheetData><mergeCells>{merges}</mergeCells></worksheet>'
    path = _sheet_xlsx(tmp_path, [sheet], "pretty.xlsx")
    from backend.app.adapters.parsers.excel_parser import _check_workbook_budget

    _check_workbook_budget(path.read_bytes())


# --- every entry is scanned, whatever it is called ------------------------------------------------------------

def _xlsx_with_parts(tmp_path: Path, parts: dict, name: str) -> Path:
    path = tmp_path / name
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("xl/workbook.xml", "<workbook/>")
        for part, chunks in parts.items():
            with archive.open(part, "w", force_zip64=True) as handle:
                for chunk in chunks:
                    handle.write(chunk.encode())
    return path


def _repeat(head: str, unit: str, count: int, tail: str):
    yield head
    block = unit * 65_536
    for _ in range(count // 65_536 + 1):
        yield block
    yield tail


def test_ten_million_empty_shared_strings_are_refused(tmp_path: Path) -> None:
    path = _xlsx_with_parts(tmp_path, {"xl/sharedStrings.xml": _repeat("<sst>", "<si/>", 10_400_000, "</sst>")}, "si.xlsx")
    status, code, growth = _parse_in_subprocess(path)
    assert (status, code) == ("failed", "workbook_too_large") and growth < 200 * MIB


def test_a_styles_part_full_of_unknown_elements_is_refused(tmp_path: Path) -> None:
    path = _xlsx_with_parts(tmp_path, {"xl/styles.xml": _repeat("<styleSheet>", "<b/>", 12_900_000, "</styleSheet>")}, "styles.xlsx")
    assert path.stat().st_size < 200 * 1024
    status, code, growth = _parse_in_subprocess(path)
    assert (status, code) == ("failed", "workbook_too_large") and growth < 200 * MIB


def test_a_chartsheet_with_sixty_million_elements_is_refused(tmp_path: Path) -> None:
    path = _xlsx_with_parts(
        tmp_path, {"xl/chartsheets/sheet1.xml": _repeat("<chartsheet>", "<b/>", 60_000_000, "</chartsheet>")}, "chart.xlsx")
    status, code, growth = _parse_in_subprocess(path)
    assert (status, code) == ("failed", "workbook_too_large") and growth < 200 * MIB


def test_every_xml_part_gets_the_same_scan(tmp_path: Path) -> None:
    from backend.app.adapters.parsers.excel_parser import WorkbookUnsafe, _check_workbook_budget

    for part in ("[Content_Types].xml", "xl/_rels/workbook.xml.rels", "xl/drawings/drawing1.xml", "xl/theme/theme1.xml",
                 "docProps/core.xml", "xl/externalLinks/externalLink1.xml"):
        path = _xlsx_with_parts(tmp_path, {part: ['<!DOCTYPE x [<!ENTITY a "a">]><r/>']}, "p.xlsx")
        with pytest.raises(WorkbookUnsafe):
            _check_workbook_budget(path.read_bytes())
    path = _xlsx_with_parts(tmp_path, {"xl/drawings/drawing1.xml": _repeat("<d>", "<x/>", 1_200_000, "</d>")}, "d.xlsx")
    from backend.app.adapters.parsers.excel_parser import WorkbookTooLarge

    with pytest.raises(WorkbookTooLarge):  # over the 4 MiB budget for an ordinary part
        _check_workbook_budget(path.read_bytes())


def test_docx_with_millions_of_empty_runs_is_refused_with_bounded_memory(tmp_path: Path) -> None:
    path = tmp_path / "runs.docx"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        with archive.open("word/document.xml", "w", force_zip64=True) as handle:
            for chunk in _repeat(f"<w:document {NS}><w:body><w:p>", "<w:r/>", 2_000_000, "</w:p></w:body></w:document>"):
                handle.write(chunk.encode())  # 12 MiB: first over the byte budget, then (at 1.5M) the element cap
    tracemalloc.start()
    try:
        with pytest.raises(DocxError):
            docx_text(path)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 200 * MIB
    small = tmp_path / "small.docx"
    with zipfile.ZipFile(small, "w") as archive:
        archive.writestr("word/document.xml", f"<w:document {NS}><w:body><w:p>" + "<w:r/>" * 1_200_000 + "</w:p></w:body></w:document>")
    with pytest.raises(DocxError, match="too large"):  # under the byte budget, over the element cap
        docx_text(small)


def _rename_sheet(tmp_path: Path, new_name: str, name: str, extra_content_types: str = "") -> Path:
    """A real workbook whose worksheet part is replaced by the one-huge-row bomb under ``new_name``; the workbook
    relationships point at ``new_name`` as the worksheet."""

    openpyxl = pytest.importorskip("openpyxl")
    base = tmp_path / f"base-{name}"
    workbook = openpyxl.Workbook()
    workbook.active.append(["a", 1])
    workbook.save(base)
    path = tmp_path / name
    with zipfile.ZipFile(base) as source, zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as target:
        for info in source.infolist():
            data = source.read(info)
            if info.filename == "xl/worksheets/sheet1.xml":
                continue
            if info.filename == "xl/_rels/workbook.xml.rels":
                data = data.replace(b"/xl/worksheets/sheet1.xml", f"/{new_name}".encode()).replace(
                    b"worksheets/sheet1.xml", new_name.removeprefix("xl/").encode())
            if info.filename == "[Content_Types].xml" and extra_content_types:
                data = data.replace(b"</Types>", extra_content_types.encode() + b"</Types>")
            target.writestr(info.filename, data)
        with target.open(new_name, "w", force_zip64=True) as handle:
            for chunk in _one_huge_row(30):
                handle.write(chunk.encode())
    return path


@pytest.mark.parametrize("new_name,extra", [
    ("xl/worksheets/sheet1.dat", ""),
    ("xl/worksheets/sheet1", ""),
    ("xl/pivotCache/pivotCacheRecords9.xml", ""),
    ("xl/media/sheet1.png", '<Default Extension="png" ContentType="image/png"/>'),
])
def test_a_renamed_worksheet_is_still_scanned_as_one(tmp_path: Path, new_name: str, extra: str) -> None:
    path = _rename_sheet(tmp_path, new_name, "renamed.xlsx", extra)
    assert path.stat().st_size < 400 * 1024
    output = ExcelParser().parse(path, "DOC-1", "RUN-1")
    assert output["status"] == "failed" and output["warnings"][0]["code"] == "workbook_too_large"
    with pytest.raises(UnreadableContent, match="too large"):  # the /content viewer runs the same scan
        document_content(path, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def test_an_unreferenced_entry_with_any_name_is_scanned_too(tmp_path: Path) -> None:
    from backend.app.adapters.parsers.excel_parser import WorkbookTooLarge, WorkbookUnsafe, _check_workbook_budget

    bomb = _xlsx_with_parts(tmp_path, {"customXml/item1.dat": _repeat("<a>", "<b/>", 2_000_000, "</a>")}, "u.xlsx")
    with pytest.raises(WorkbookTooLarge):
        _check_workbook_budget(bomb.read_bytes())
    junk = _xlsx_with_parts(tmp_path, {"xl/worksheets/sheet9.xml": ["\x00\x01 not xml at all"]}, "j.xlsx")
    with pytest.raises(WorkbookUnsafe):
        _check_workbook_budget(junk.read_bytes())
    disguised = tmp_path / "d.xlsx"  # image content type on an entry that is really XML text, never referenced
    with zipfile.ZipFile(disguised, "w") as archive:
        archive.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="png" ContentType="image/png"/></Types>')
        archive.writestr("xl/media/x.png", "<a>" + "<b/>" * 1_200_000 + "</a>")
    _check_workbook_budget(disguised.read_bytes())  # exempt as media: sized, not scanned, and never read as a part


def test_real_binary_entries_and_workbooks_with_extras_still_pass(tmp_path: Path) -> None:
    from backend.app.adapters.parsers.excel_parser import _check_workbook_budget

    path = tmp_path / "extras.xlsx"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("[Content_Types].xml",
                         '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="png" ContentType="image/png"/>'
                         '<Default Extension="jpeg" ContentType="image/jpeg"/><Default Extension="bin" '
                         'ContentType="application/vnd.ms-office.vbaProject"/></Types>')
        archive.writestr("xl/workbook.xml", "<workbook/>")
        archive.writestr("xl/media/image1.png", b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 400)
        archive.writestr("docProps/thumbnail.jpeg", b"\xff\xd8\xff" + bytes(range(256)) * 50)
        archive.writestr("xl/vbaProject.bin", bytes(range(256)) * 1000)
        archive.writestr("xl/printerSettings/printerSettings1.bin", b"\x00\x01\x02" * 100)
    _check_workbook_budget(path.read_bytes())


def test_a_relationship_cannot_turn_an_exempt_binary_into_a_part_openpyxl_reads(tmp_path: Path) -> None:
    from backend.app.adapters.parsers.excel_parser import WorkbookUnsafe, _check_workbook_budget

    path = tmp_path / "rel.xlsx"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="bin" ContentType="application/octet-stream"/></Types>')
        archive.writestr("xl/_rels/workbook.xml.rels",
                         '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                         '<Relationship Id="r1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
                         'Target="worksheets/sheet1.bin"/></Relationships>')
        archive.writestr("xl/worksheets/sheet1.bin", b"\x00\x01\x02 not xml")
    with pytest.raises(WorkbookUnsafe):  # a .bin named as a worksheet is not exempt: it is scanned, and is not XML
        _check_workbook_budget(path.read_bytes())


def test_docx_every_entry_is_scanned_not_only_the_parts_read(tmp_path: Path) -> None:
    path = tmp_path / "extra.docx"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", f"<w:document {NS}><w:body><w:p><w:r><w:t>Bill</w:t></w:r></w:p></w:body></w:document>")
        archive.writestr("customXml/item1.dat", "<a>" + "<b/>" * 1_200_000 + "</a>")
    with pytest.raises(DocxError, match="too large"):
        docx_text(path)
    ok = tmp_path / "ok.docx"
    with zipfile.ZipFile(ok, "w") as archive:
        archive.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="png" ContentType="image/png"/></Types>')
        archive.writestr("word/document.xml", f"<w:document {NS}><w:body><w:p><w:r><w:t>Bill</w:t></w:r></w:p></w:body></w:document>")
        archive.writestr("word/media/image1.png", b"\x89PNG" + bytes(range(256)) * 100)
        archive.writestr("word/embeddings/oleObject1.bin", b"\x00\x01" * 1000)
    assert docx_text(ok) == "Bill"
