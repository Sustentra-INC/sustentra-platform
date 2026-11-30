"""Zip bombs: small on disk, huge once inflated. The Word and Excel readers refuse them unread."""

from __future__ import annotations

import io
import time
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


# --- every part is scanned, and a hard-limited child process is the backstop ---------------------------------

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


def test_the_child_process_backstop_stops_a_parse_the_scan_would_have_refused(tmp_path: Path, monkeypatch) -> None:
    """Switch the scan off: openpyxl now really tries to load 12.9M unknown elements in the child, which dies at its
    memory limit (Linux, RLIMIT_AS) or at the wall-clock limit (elsewhere) and is answered as too large."""

    import sys

    from backend.app.adapters.parsers import excel_parser

    openpyxl = pytest.importorskip("openpyxl")
    real = tmp_path / "base.xlsx"
    workbook = openpyxl.Workbook()
    workbook.active.append(["a", 1])
    workbook.save(real)
    path = tmp_path / "backstop.xlsx"  # a real workbook whose styles part is swapped for the bomb
    with zipfile.ZipFile(real) as source, zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as target:
        for info in source.infolist():
            if info.filename != "xl/styles.xml":
                target.writestr(info.filename, source.read(info))
        with target.open("xl/styles.xml", "w", force_zip64=True) as handle:
            for chunk in _repeat('<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><fonts count="1"><font>',
                                 "<b/>", 12_900_000, "</font></fonts></styleSheet>"):
                handle.write(chunk.encode())
    monkeypatch.setattr(excel_parser, "_check_workbook_budget", lambda data: None)
    if sys.platform != "linux":
        monkeypatch.setattr(excel_parser, "CHILD_TIMEOUT_SECONDS", 3)  # RLIMIT_AS is not enforced here
    started = time.perf_counter()
    output = ExcelParser().parse(path, "DOC-1", "RUN-1")
    elapsed = time.perf_counter() - started
    assert output["status"] == "failed" and output["warnings"][0]["code"] == "workbook_too_large"
    assert elapsed < 30


def test_a_real_workbook_goes_through_the_child_and_comes_back_whole(tmp_path: Path) -> None:
    openpyxl = pytest.importorskip("openpyxl")
    workbook = openpyxl.Workbook()
    workbook.active.title = "Bills"
    workbook.active.append(["Fuel", "Quantity"])
    workbook.active.append(["Natural gas", 28100.5])
    path = tmp_path / "real.xlsx"
    workbook.save(path)
    via_child = ExcelParser().parse(path, "DOC-1", "RUN-1")
    in_process = ExcelParser().parse_in_process(path, "DOC-1", "RUN-1")
    assert via_child["status"] == "parsed"
    assert {**via_child, "created_at": None} == {**in_process, "created_at": None}


def test_the_child_adds_a_fraction_of_a_second_per_workbook(tmp_path: Path) -> None:
    openpyxl = pytest.importorskip("openpyxl")
    workbook = openpyxl.Workbook()
    workbook.active.append(["a", 1])
    path = tmp_path / "small.xlsx"
    workbook.save(path)
    ExcelParser().parse(path, "DOC-1", "RUN-1")  # warm the file cache
    started = time.perf_counter()
    ExcelParser().parse(path, "DOC-1", "RUN-1")
    isolated = time.perf_counter() - started
    started = time.perf_counter()
    ExcelParser().parse_in_process(path, "DOC-1", "RUN-1")
    in_process = time.perf_counter() - started
    print(f"child adds {isolated - in_process:.2f}s")
    assert isolated - in_process < 3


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
