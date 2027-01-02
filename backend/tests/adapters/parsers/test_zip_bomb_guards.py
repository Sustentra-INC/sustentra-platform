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
from backend.tests.adapters.parsers import _ooxml_builder as b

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
    extra = {f"xl/media/{index}.bin": b"" for index in range(5_001)}
    workbook = b.rebuild(b.base_workbook(tmp_path / "base.xlsx"), tmp_path / "many.xlsx", parts=extra)
    assert ExcelParser().parse(workbook, "DOC-1", "RUN-1")["warnings"][0]["code"] == "workbook_too_large"


def test_docx_with_millions_of_empty_runs_is_refused_with_bounded_memory(tmp_path: Path) -> None:
    path = tmp_path / "runs.docx"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        with archive.open("word/document.xml", "w", force_zip64=True) as handle:
            for chunk in b.repeat(f"<w:document {NS}><w:body><w:p>", "<w:r/>", 2_000_000, "</w:p></w:body></w:document>"):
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


# --- .xlsx: what openpyxl opens as XML is scanned, whatever it is called; the rest is size only -------------

_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_SHEET = "xl/worksheets/sheet1.xml"


def _parts(path: Path) -> dict[str, set[str]]:
    """What openpyxl will open in ``path``, and how (the pre-check's replay of openpyxl's reader)."""

    from backend.app.adapters.parsers.excel_parser import _openpyxl_parts

    with zipfile.ZipFile(path) as archive:
        return _openpyxl_parts(archive)


def _check(path: Path) -> frozenset[str]:
    from backend.app.adapters.parsers.excel_parser import _check_workbook_budget

    return _check_workbook_budget(path.read_bytes())


def _one_huge_row(megabytes: int):
    return b.repeat(b.SHEET_OPEN + '<sheetData><row r="1">', "<c><v>1</v></c>", megabytes * MIB // 15, "</row></sheetData></worksheet>")


def _sheet_bomb(chunks):
    """A crafted worksheet in place of a real workbook's first sheet."""

    def build(tmp_path: Path, bomb: bool) -> Path:
        base = b.base_workbook(tmp_path / "base.xlsx")
        sheet = chunks() if bomb else [b.SHEET_OPEN + '<sheetData><row r="1"><c t="inlineStr"><is><t>ok</t></is></c></row></sheetData></worksheet>']
        return b.rebuild(base, tmp_path / "crafted.xlsx", parts={_SHEET: sheet})
    return build, _SHEET, "sheet"


def _moved_sheet(new_name: str, types: str = ""):
    """Round 4: the worksheet stored under another name; the workbook's relationship points at it."""

    def build(tmp_path: Path, bomb: bool) -> Path:
        base = b.base_workbook(tmp_path / "base.xlsx")
        with zipfile.ZipFile(base) as archive:
            real = archive.read(_SHEET).decode()
        return b.rebuild(base, tmp_path / "crafted.xlsx", parts={_SHEET: None, new_name: _one_huge_row(30) if bomb else real},
                         subs={"xl/_rels/workbook.xml.rels": [(f'"/{_SHEET}"', f'"/{new_name}"')]}, types=types)
    return build, new_name, "sheet"


def _shared_strings(part_name: str, count: int):
    """Shared strings found by content type, wherever they are stored (rounds 3, 4 and 5)."""

    def build(tmp_path: Path, bomb: bool) -> Path:
        base = b.base_workbook(tmp_path / "base.xlsx")
        strings = b.repeat("<sst>", "<si/>", count, "</sst>") if bomb else f'<sst xmlns="{b.MAIN_NS}"><si><t>a</t></si></sst>'
        return b.rebuild(base, tmp_path / "crafted.xlsx", parts={part_name: strings},
                         types=b.override(f"/{part_name}", b.SHARED_STRINGS_TYPE))
    return build, part_name, "strings"


def _whole_part(part_name: str, root: str, count: int, *, subs=None, types: str = "", chartsheet: bool = False,
                unit: str = "<b/>"):
    """A part openpyxl parses whole, filled with ``count`` units: elements or blank text."""

    def build(tmp_path: Path, bomb: bool) -> Path:
        base = b.base_workbook(tmp_path / "base.xlsx", chartsheet=chartsheet)
        with zipfile.ZipFile(base) as archive:
            real = archive.read(part_name).decode()
        part = b.repeat(f"<{root}>", unit, count, f"</{root}>") if bomb else real
        return b.rebuild(base, tmp_path / "crafted.xlsx", parts={part_name: part}, subs=subs, types=types)
    return build, part_name, "xml"


def _workbook_as_bin():
    """Round 5: the workbook part stored as ``xl/wb.bin``, found by its content type alone."""

    def build(tmp_path: Path, bomb: bool) -> Path:
        base = b.base_workbook(tmp_path / "base.xlsx")
        with zipfile.ZipFile(base) as archive:
            real = archive.read("xl/workbook.xml").decode()
            rels = archive.read("xl/_rels/workbook.xml.rels")
        part = b.repeat("<workbook>", "<b/>", 6_000_000, "</workbook>") if bomb else real
        return b.rebuild(base, tmp_path / "crafted.xlsx",
                         parts={"xl/workbook.xml": None, "xl/wb.bin": part, "_rels/.rels": "<Relationships/>",
                                "xl/_rels/workbook.xml.rels": None, "xl/_rels/wb.bin.rels": rels},
                         subs={"[Content_Types].xml": [('PartName="/xl/workbook.xml"', 'PartName="/xl/wb.bin"')]})
    return build, "xl/wb.bin", "xml"


_BILLION_LAUGHS = ('<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol">'
                   + "".join(f'<!ENTITY lol{i} "{("&lol" + str(i - 1) + ";") * 10 if i > 1 else "&lol;" * 10}">' for i in range(1, 10))
                   + f']>{b.SHEET_OPEN}<sheetData><row r="1"><c t="inlineStr"><is><t>&lol9;</t></is></c></row></sheetData></worksheet>')
_XXE = f'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]>{b.SHEET_OPEN}<sheetData><row r="1"><c t="inlineStr"><is><t>&e;</t></is></c></row></sheetData></worksheet>'

# Every crafted workbook from review rounds 1 to 5: (builder, the part openpyxl opens, how it opens it).
_XLSX_BOMBS = {
    "r1-one-huge-row": _sheet_bomb(lambda: _one_huge_row(30)),
    "r2-twenty-million-elements-in-sheetPr": _sheet_bomb(lambda: b.repeat(b.SHEET_OPEN + "<sheetPr>", "<b/>", 20_000_000, "</sheetPr><sheetData/></worksheet>")),
    "r2-190-mib-text-outside-cells": _sheet_bomb(lambda: b.repeat(b.SHEET_OPEN + "<sheetPr>", "A" * 1024, 190 * 1024, "</sheetPr><sheetData/></worksheet>")),
    "r2-row-of-7000-cells-of-32000-chars": _sheet_bomb(lambda: b.repeat(b.SHEET_OPEN + '<sheetData><row r="1">', '<c t="inlineStr"><is><t>' + "A" * 32_000 + "</t></is></c>", 7_000, "</row></sheetData></worksheet>")),
    "r2-190-mib-attribute": _sheet_bomb(lambda: b.repeat(b.SHEET_OPEN + '<sheetData><row r="1" x="', "A" * 1024, 190 * 1024, '"/></sheetData></worksheet>')),
    "r2-billion-laughs": _sheet_bomb(lambda: [_BILLION_LAUGHS]),
    "r2-external-entity": _sheet_bomb(lambda: [_XXE]),
    "r3-ten-million-empty-shared-strings": _shared_strings("xl/sharedStrings.xml", 10_400_000),
    "r3-styles-of-12.9m-elements": _whole_part("xl/styles.xml", "styleSheet", 12_900_000),
    "r3-chartsheet-of-60m-elements": _whole_part("xl/chartsheets/sheet1.xml", "chartsheet", 60_000_000, chartsheet=True),
    "r3-chartsheet-of-572-mib-whitespace": _whole_part("xl/chartsheets/sheet1.xml", "chartsheet", 572 * 1024, chartsheet=True, unit=" " * 1024),
    "r4-sheet-as-dat": _moved_sheet("xl/worksheets/sheet1.dat"),
    "r4-sheet-without-extension": _moved_sheet("xl/worksheets/sheet1"),
    "r4-sheet-as-pivot-cache-records": _moved_sheet("xl/pivotCache/pivotCacheRecords1.xml"),
    "r4-sheet-as-png": _moved_sheet("xl/media/sheet1.png", '<Default Extension="png" ContentType="image/png"/>'),
    "r6-sheet-stored-as-a-directory-entry": _moved_sheet("xl/worksheets/sheet1/"),
    "r4-shared-strings-as-pivot-cache-records": _shared_strings("xl/pivotCache/pivotCacheRecords9.xml", 10_400_000),
    "r5-styles-declared-image-png": _whole_part(
        "xl/styles.xml", "styleSheet", 6_000_000,
        subs={"[Content_Types].xml": [(f'PartName="/xl/styles.xml" ContentType="{b.STYLES_TYPE}"', 'PartName="/xl/styles.xml" ContentType="image/png"')]}),
    "r5-styles-declared-image-png-under-the-size-cap": _whole_part(
        "xl/styles.xml", "styleSheet", 900_000,
        subs={"[Content_Types].xml": [(f'PartName="/xl/styles.xml" ContentType="{b.STYLES_TYPE}"', 'PartName="/xl/styles.xml" ContentType="image/png"')]}),
    "r5-shared-strings-as-strings-bin": _shared_strings("xl/strings.bin", 4_800_000),
    "r5-workbook-as-wb-bin": _workbook_as_bin(),
    "r5-core-properties-declared-image-jpeg": _whole_part(
        "docProps/core.xml", "coreProperties", 6_000_000,
        subs={"[Content_Types].xml": [(f'PartName="/docProps/core.xml" ContentType="{b.CORE_TYPE}"', 'PartName="/docProps/core.xml" ContentType="image/jpeg"')]}),
}


_PEAK_SCRIPT = """
import json, resource, sys
from pathlib import Path
before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
from backend.app.adapters.parsers.docx_parser import DocxParser
from backend.app.adapters.parsers.excel_parser import ExcelParser
from backend.app.services.document_content_service import UnreadableContent, document_content
path, kind = Path(sys.argv[1]), sys.argv[2]
parser = ExcelParser() if kind == "xlsx" else DocxParser()
out = parser.parse(path, "DOC-1", "RUN-1")
media = {"xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
         "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}[kind]
try:
    document_content(path, media)
    viewer = "shown"
except UnreadableContent as exc:
    viewer = str(exc)
after = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
scale = 1 if sys.platform == "darwin" else 1024
print(json.dumps({"status": out["status"], "code": (out["warnings"] or [{}])[0].get("code"), "viewer": viewer,
                  "growth": (after - before) * scale}))
"""


def _parse_in_subprocess(path: Path, kind: str = "xlsx") -> dict:
    """The pipeline parser and then the /content viewer on ``path``, in a fresh process. ``growth`` is how far the
    process's peak RSS rose in bytes (imports included): memory held inside expat, lxml or openpyxl, which
    tracemalloc cannot see, counts."""

    import json
    import subprocess
    import sys

    root = Path(__file__).resolve().parents[4]
    done = subprocess.run([sys.executable, "-c", _PEAK_SCRIPT, str(path), kind], cwd=root, capture_output=True,
                          text=True, env={"PYTHONPATH": str(root), "PATH": ""}, timeout=300)
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize("name", list(_XLSX_BOMBS))
def test_every_crafted_workbook_targets_a_part_openpyxl_really_opens(tmp_path: Path, name: str) -> None:
    build, part, role = _XLSX_BOMBS[name]
    benign = build(tmp_path, bomb=False)
    assert role in _parts(benign).get(part, set())  # so the bomb below is one openpyxl would read
    assert ExcelParser().parse(benign, "DOC-1", "RUN-1")["status"] == "parsed"


@pytest.mark.parametrize("name", list(_XLSX_BOMBS))
def test_every_crafted_workbook_is_refused_with_bounded_memory(tmp_path: Path, name: str) -> None:
    build, _, _ = _XLSX_BOMBS[name]
    path = build(tmp_path, bomb=True)
    assert path.stat().st_size < 2 * MIB
    result = _parse_in_subprocess(path)
    assert result["status"] == "failed"
    assert result["code"] in ("workbook_too_large", "workbook_unsafe")
    assert result["viewer"] != "shown"  # the /content viewer refuses it too
    assert result["growth"] < 200 * MIB, result


def test_refusals_halt_the_pipeline_and_explain_themselves(tmp_path: Path) -> None:
    path = _XLSX_BOMBS["r1-one-huge-row"][0](tmp_path, True)
    output = ExcelParser().parse(path, "DOC-1", "RUN-1")
    assert output["warnings"][0]["code"] == "workbook_too_large"
    assert PipelineOrchestrationService._unreadable_halt(output)["code"] == "unreadable_document"
    with pytest.raises(UnreadableContent, match="too large"):
        document_content(path, _XLSX)
    laughs = _XLSX_BOMBS["r2-billion-laughs"][0](tmp_path, True)
    output = ExcelParser().parse(laughs, "DOC-1", "RUN-1")
    assert output["warnings"][0]["code"] == "workbook_unsafe" and "safely" in output["warnings"][0]["message"]
    with pytest.raises(UnreadableContent, match="safely"):
        document_content(laughs, _XLSX)


def test_a_part_openpyxl_reads_as_xml_is_refused_when_it_is_not_xml(tmp_path: Path) -> None:
    base = b.base_workbook(tmp_path / "base.xlsx")
    junk = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 10
    for name in ("xl/styles.xml", "docProps/core.xml", _SHEET):
        path = b.rebuild(base, tmp_path / "junk.xlsx", parts={name: junk})
        assert ExcelParser().parse(path, "DOC-1", "RUN-1")["warnings"][0]["code"] == "workbook_unsafe", name
    path = b.rebuild(base, tmp_path / "bin.xlsx", parts={"xl/strings.bin": junk},
                     types=b.override("/xl/strings.bin", b.SHARED_STRINGS_TYPE))
    assert ExcelParser().parse(path, "DOC-1", "RUN-1")["warnings"][0]["code"] == "workbook_unsafe"


def test_xlsx_at_excels_own_limits_still_parses(tmp_path: Path) -> None:
    cells = "".join(f'<c r="{_column(i)}1"><v>1</v></c>' for i in range(1, 16_385))
    ok_text = "x" * 32_767
    sheet = (f'{b.SHEET_OPEN}<sheetData><row r="1">{cells}</row>'
             f'<row r="2"><c r="A2" t="inlineStr"><is><t>{ok_text}</t></is></c></row></sheetData></worksheet>')
    base = b.base_workbook(tmp_path / "base.xlsx")
    path = b.rebuild(base, tmp_path / "limits.xlsx", parts={_SHEET: sheet})
    _check(path)  # no refusal at exactly the limits
    assert ExcelParser().parse(path, "DOC-1", "RUN-1")["status"] in ("parsed", "partial")


def _column(index: int) -> str:
    from openpyxl.utils import get_column_letter

    return get_column_letter(index)


def test_a_pretty_printed_3000_row_sheet_still_parses(tmp_path: Path) -> None:
    rows = "\n  ".join(f'<row r="{r}">\n    <c r="A{r}" t="inlineStr"><is><t>v{r}</t></is></c>\n  </row>' for r in range(1, 3001))
    merges = "".join(f'<mergeCell ref="C{r}:D{r}"/>' for r in range(1, 3001))
    sheet = (f'{b.SHEET_OPEN}\n<sheetPr><tabColor rgb="FF0000"/></sheetPr>\n<sheetData>\n  {rows}\n</sheetData>\n'
             f"<mergeCells>{merges}</mergeCells>\n</worksheet>")
    path = b.rebuild(b.base_workbook(tmp_path / "base.xlsx"), tmp_path / "pretty.xlsx", parts={_SHEET: sheet})
    output = ExcelParser().parse(path, "DOC-1", "RUN-1")
    assert output["status"] == "parsed"
    assert len(output["text_blocks"]) == 3000


def test_sheets_over_the_total_budget_are_refused(tmp_path: Path) -> None:
    base = b.base_workbook(tmp_path / "base.xlsx")
    sheet = lambda: b.repeat(b.SHEET_OPEN + "<sheetData>", '<row r="1"/>', 50 * MIB // 12, "</sheetData></worksheet>")  # noqa: E731
    extra = {f"xl/worksheets/extra{i}.xml": sheet() for i in range(6)}  # 300 MiB of sheet XML
    rels = "".join(b.relationship(f"rX{i}", "worksheet", f"worksheets/extra{i}.xml") for i in range(6))
    sheets = "".join(f'<sheet name="X{i}" sheetId="{10 + i}" r:id="rX{i}"/>' for i in range(6))
    path = b.rebuild(base, tmp_path / "many.xlsx", parts=extra, workbook_rels=rels,
                     subs={"xl/workbook.xml": [("</sheets>", sheets.replace("r:id", f'xmlns:r="{b.REL_NS}" r:id') + "</sheets>")]})
    output = ExcelParser().parse(path, "DOC-1", "RUN-1")
    assert output["warnings"][0]["code"] == "workbook_too_large"
    with pytest.raises(UnreadableContent, match="too large"):
        document_content(path, _XLSX)


def test_openpyxl_is_held_to_the_checked_parts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """If the replay of openpyxl's reader ever missed a part, openpyxl could not open it: the read fails closed."""

    from backend.app.adapters.parsers import excel_parser

    path = b.base_workbook(tmp_path / "base.xlsx")
    real = excel_parser._openpyxl_parts

    def missing_styles(archive: zipfile.ZipFile) -> dict[str, set[str]]:
        roles = real(archive)
        roles.pop("xl/styles.xml")
        return roles

    monkeypatch.setattr(excel_parser, "_openpyxl_parts", missing_styles)
    # Its own memory of checked files: the next test can make the same bytes, and must not get this broken answer.
    monkeypatch.setattr(excel_parser, "_CHECKED", type(excel_parser._CHECKED)())
    output = ExcelParser().parse(path, "DOC-1", "RUN-1")
    assert output["status"] == "failed" and output["warnings"][0]["code"] == "workbook_unsafe"


def test_the_read_set_was_derived_from_openpyxl_3_1() -> None:
    """``_openpyxl_parts`` replays openpyxl 3.1's ``ExcelReader.read``; a new openpyxl must be checked again."""

    import openpyxl

    assert openpyxl.__version__.startswith("3.1."), "re-derive excel_parser._openpyxl_parts for this openpyxl"


# --- real files and real structures still pass --------------------------------------------------------------

_EPA = Path(__file__).resolve().parents[4] / "reference-data/emission-factors/source/power_profiler_zipcode_tool_v14.2.xlsx"


def test_the_epa_power_profiler_workbook_still_parses() -> None:
    assert _EPA.exists()
    with zipfile.ZipFile(_EPA) as archive:
        assert "[trash]/0000.dat" in archive.namelist()  # Mac Excel's trash entry: not XML, never opened
    assert "[trash]/0000.dat" not in _check(_EPA)
    output = ExcelParser().parse(_EPA, "DOC-1", "RUN-1")
    assert output["status"] == "parsed"
    assert len(output["text_blocks"]) > 100_000


_LEGACY_VML = ('<xml xmlns:v="urn:schemas-microsoft-com:vml" xmlns:o="urn:schemas-microsoft-com:office:office">'
               '<o:shapelayout v:ext="edit"><o:idmap v:ext="edit" data="1"/></o:shapelayout>'
               '<v:shape id="_x0000_s1025" type="#_x0000_t202"><v:fill color2="#ffffe1"><br></v:shape></xml>')  # Excel's VML is not always well-formed


def _everything_workbook(tmp_path: Path) -> Path:
    """A workbook with comments and VML, an image, a chart, a table and merged cells on its sheet, a chartsheet
    whose drawing has a chart and an image, a pivot table with 60 MiB of cache records, an external link, embedded
    documents, a macro project, printer settings, a thumbnail, customXml and Mac Excel's ``[trash]``."""

    base = b.base_workbook(tmp_path / "base.xlsx", chartsheet=True, rich=True)
    with zipfile.ZipFile(base) as archive:
        names = archive.namelist()
        vml = next(n for n in names if n.endswith(".vml"))
        chart_drawing = archive.read("xl/chartsheets/_rels/sheet1.xml.rels").decode().split('Target="/')[1].split('"')[0]
        drawing_rels = chart_drawing.replace("drawings/", "drawings/_rels/") + ".rels"
    pic = ('<absoluteAnchor><pos x="0" y="0"/><ext cx="9525" cy="9525"/><pic><nvPicPr><cNvPr id="3" name="Logo"/>'
           '<cNvPicPr/></nvPicPr><blipFill><a:blip xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
           f'xmlns:r="{b.REL_NS}" r:embed="rIdLogo"/></blipFill><spPr/></pic><clientData/></absoluteAnchor>')
    pivot_table = ('<pivotTableDefinition xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" name="P1" '
                   'cacheId="1" dataCaption="Values"><location ref="H1:I3" firstHeaderRow="1" firstDataRow="1" firstDataCol="1"/>'
                   '</pivotTableDefinition>')
    cache = ('<pivotCacheDefinition xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
             f'xmlns:r="{b.REL_NS}" r:id="rId1" recordCount="5000000"><cacheSource type="worksheet">'
             '<worksheetSource ref="A1:B6" sheet="Data"/></cacheSource><cacheFields count="0"/></pivotCacheDefinition>')
    external = ('<externalLink xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                f'xmlns:r="{b.REL_NS}"><externalBook r:id="rId1"><sheetNames><sheetName val="Rates"/></sheetNames>'
                '<sheetDataSet><sheetData sheetId="0"><row r="1"><cell r="A1"><v>0.42</v></cell></row></sheetData>'
                "</sheetDataSet></externalBook></externalLink>")
    workbook_refs = (f'</sheets><externalReferences><externalReference xmlns:r="{b.REL_NS}" r:id="rIdExt"/></externalReferences>')
    rels = lambda body: f'<Relationships xmlns="{b.PKG_REL_NS}">{body}</Relationships>'  # noqa: E731
    return b.rebuild(
        base, tmp_path / "everything.xlsx",
        parts={
            vml: _LEGACY_VML,
            "xl/media/logo.png": b.png(8),
            "xl/pivotTables/pivotTable1.xml": pivot_table,
            "xl/pivotTables/_rels/pivotTable1.xml.rels": rels(b.relationship("rId1", "pivotCacheDefinition", "../pivotCache/pivotCacheDefinition1.xml")),
            "xl/pivotCache/pivotCacheDefinition1.xml": cache,
            "xl/pivotCache/_rels/pivotCacheDefinition1.xml.rels": rels(b.relationship("rId1", "pivotCacheRecords", "pivotCacheRecords1.xml")),
            "xl/pivotCache/pivotCacheRecords1.xml": b.repeat(f'<pivotCacheRecords xmlns="{b.MAIN_NS}">', "<r><n v=\"1\"/></r>", 60 * MIB // 17, "</pivotCacheRecords>"),
            "xl/externalLinks/externalLink1.xml": external,
            "xl/externalLinks/_rels/externalLink1.xml.rels": rels(b.relationship("rId1", "externalLinkPath", "file:///C:/rates.xlsx", external=True)),
            "xl/embeddings/Microsoft_Excel_Worksheet.xlsx": b.workbook_bytes(),
            "xl/embeddings/Microsoft_Word_Document.docx": (tmp_path / "embedded.docx").read_bytes() if (tmp_path / "embedded.docx").exists() else b.docx(tmp_path / "embedded.docx").read_bytes(),
            "xl/embeddings/oleObject1.bin": b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(range(256)) * 40,
            "xl/vbaProject.bin": b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(range(256)) * 100,
            "xl/printerSettings/printerSettings1.bin": b"\x00\x01\x02" * 100,
            "docProps/thumbnail.jpeg": b"\xff\xd8\xff\xe0" + bytes(range(256)) * 20,
            "customXml/item1.xml": "<b:Sources xmlns:b=\"http://schemas.openxmlformats.org/officeDocument/2006/bibliography\"/>",
            "[trash]/0000.dat": bytes(range(256)) * 18,
        },
        subs={
            "xl/workbook.xml": [("</sheets>", workbook_refs),
                                ("</workbook>", f'<pivotCaches><pivotCache xmlns:r="{b.REL_NS}" cacheId="1" r:id="rIdCache"/></pivotCaches></workbook>')],
            chart_drawing: [("</wsDr>", pic + "</wsDr>")],
            drawing_rels: [("</Relationships>", b.relationship("rIdLogo", "image", "/xl/media/logo.png") + "</Relationships>")],
            "xl/worksheets/_rels/sheet1.xml.rels": [("</Relationships>", b.relationship("rIdPivot", "pivotTable", "/xl/pivotTables/pivotTable1.xml") + "</Relationships>")],
        },
        workbook_rels=b.relationship("rIdExt", "externalLink", "externalLinks/externalLink1.xml")
        + b.relationship("rIdCache", "pivotCacheDefinition", "pivotCache/pivotCacheDefinition1.xml"),
        types=b.override("/xl/externalLinks/externalLink1.xml", "application/vnd.openxmlformats-officedocument.spreadsheetml.externalLink+xml")
        + '<Default Extension="bin" ContentType="application/vnd.ms-office.vbaProject"/>'
        + '<Default Extension="jpeg" ContentType="image/jpeg"/><Default Extension="dat" ContentType="application/octet-stream"/>',
    )


def test_a_workbook_with_every_kind_of_part_still_parses(tmp_path: Path) -> None:
    path = _everything_workbook(tmp_path)
    parts = _parts(path)
    # What openpyxl opens in read-only mode: the chartsheet and its drawing, chart and image.
    assert parts["xl/chartsheets/sheet1.xml"] == {"xml"}
    assert parts["xl/media/logo.png"] == {"bytes"}  # read as bytes for Pillow, never as XML
    assert parts["xl/theme/theme1.xml"] == {"bytes"}
    assert any(name.startswith("xl/charts/") for name in parts)
    # What it never opens: so none of these need be XML, and none is scanned.
    for never in ("xl/externalLinks/externalLink1.xml", "xl/externalLinks/_rels/externalLink1.xml.rels",  # keep_links=False
                  "xl/pivotCache/pivotCacheRecords1.xml", "xl/pivotTables/pivotTable1.xml", "xl/comments/comment1.xml",
                  "xl/tables/table1.xml", "xl/embeddings/Microsoft_Excel_Worksheet.xlsx", "xl/vbaProject.bin",
                  "[trash]/0000.dat", "docProps/app.xml", "docProps/thumbnail.jpeg"):
        assert never not in parts, never
    assert not any(name.endswith(".vml") for name in parts)
    output = ExcelParser().parse(path, "DOC-1", "RUN-1")
    assert output["status"] == "parsed"
    assert {block["text"] for block in output["text_blocks"]} >= {"Metric", "m4"}
    assert document_content(path, _XLSX)


def test_unopened_entries_are_budgeted_by_size_alone(tmp_path: Path) -> None:
    base = b.base_workbook(tmp_path / "base.xlsx")
    elements = b.repeat("<a>", "<b/>", 2_000_000, "</a>")  # would fail the XML scan, but nothing opens it
    path = b.rebuild(base, tmp_path / "unread.xlsx", parts={"customXml/item1.dat": elements, "xl/media/x.png": "<not xml"})
    assert ExcelParser().parse(path, "DOC-1", "RUN-1")["status"] == "parsed"
    huge = b.rebuild(base, tmp_path / "huge.xlsx",
                     parts={f"xl/media/blank{i}.bin": b.repeat("", " " * 1024, 200 * 1024, "") for i in range(2)})
    assert ExcelParser().parse(huge, "DOC-1", "RUN-1")["warnings"][0]["code"] == "workbook_too_large"  # 400 MiB


def test_a_normal_xlsx_still_opens_and_a_non_zip_still_fails_as_before(tmp_path: Path) -> None:
    good = b.base_workbook(tmp_path / "good.xlsx")
    assert ExcelParser().parse(good, "DOC-1", "RUN-1")["status"] == "parsed"
    junk = tmp_path / "junk.xlsx"
    junk.write_bytes(b"not a zip")
    assert ExcelParser().parse(junk, "DOC-1", "RUN-1")["warnings"][0]["code"] == "workbook_load_failed"


# --- .docx: the parts the parser reads are scanned, whatever they are declared as; the rest is size only ----


def test_docx_body_or_header_declared_as_an_image_is_still_scanned(tmp_path: Path) -> None:
    runs = b.repeat(f"<w:document {NS}><w:body><w:p>", "<w:r/>", 1_200_000, "</w:p></w:body></w:document>")
    body = b.docx(tmp_path / "body.docx", parts={"word/document.xml": runs}, document_type="image/png",
                  types='<Default Extension="png" ContentType="image/png"/>')
    header = b.docx(tmp_path / "header.docx", parts={"word/header1.png.xml": b.repeat(f"<w:hdr {NS}>", "<w:p/>", 1_200_000, "</w:hdr>")},
                    types=b.override("/word/header1.png.xml", "image/png"))
    for path in (body, header):
        result = _parse_in_subprocess(path, "docx")
        assert result["status"] == "failed" and result["code"] == "unreadable_docx", result
        assert result["viewer"] != "shown"
        assert result["growth"] < 200 * MIB, result


def test_docx_with_an_embedded_chart_workbook_still_reads(tmp_path: Path) -> None:
    chart = ('<c:chartSpace xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" '
             f'xmlns:r="{b.REL_NS}"><c:chart/><c:externalData r:id="rId1"/></c:chartSpace>')
    path = b.docx(
        tmp_path / "chart.docx",
        parts={
            "word/charts/chart1.xml": chart,
            "word/charts/_rels/chart1.xml.rels": f'<Relationships xmlns="{b.PKG_REL_NS}">'
            + b.relationship("rId1", "package", "../embeddings/Microsoft_Excel_Worksheet.xlsx") + "</Relationships>",
            "word/embeddings/Microsoft_Excel_Worksheet.xlsx": b.workbook_bytes(),
            "word/media/image1.png": b.png(),
            "word/embeddings/oleObject1.bin": b"\xd0\xcf\x11\xe0" + b"\x00\x01" * 1000,
            "customXml/item1.dat": b.repeat("<a>", "<b/>", 1_200_000, "</a>"),  # not opened: size only
        },
        document_rels=b.relationship("rId5", "chart", "charts/chart1.xml"),
        types=b.override("/word/charts/chart1.xml", "application/vnd.openxmlformats-officedocument.drawingml.chart+xml")
        + '<Default Extension="xlsx" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"/>'
        + '<Default Extension="png" ContentType="image/png"/>',
    )
    assert docx_text(path) == "Bill"
    assert DocxParser().parse(path, "DOC-1", "RUN-1")["status"] != "failed"


def test_docx_whose_body_is_not_well_formed_fails_as_before_not_as_unsafe(tmp_path: Path) -> None:
    path = b.docx(tmp_path / "amp.docx", parts={"word/document.xml": f"<w:document {NS}><w:body><w:p><w:r><w:t>Gas & Electric</w:t></w:r></w:p></w:body></w:document>"})
    with pytest.raises(DocxError, match="text could not be read"):
        docx_text(path)



# --- amplification: openpyxl parses and keeps a part once per reference to it ----------------------------------

def _chartsheet_drawing(tmp_path: Path) -> tuple[Path, str, str, str]:
    """A workbook with a chartsheet, the chartsheet's drawing part, that drawing's .rels and its one chart frame."""

    base = b.base_workbook(tmp_path / "base.xlsx", chartsheet=True)
    with zipfile.ZipFile(base) as archive:
        drawing = archive.read("xl/chartsheets/_rels/sheet1.xml.rels").decode().split('Target="/')[1].split('"')[0]
        xml = archive.read(drawing).decode()
    frame = xml[xml.index("<absoluteAnchor>"):xml.index("</absoluteAnchor>") + len("</absoluteAnchor>")]
    return base, drawing, drawing.replace("drawings/", "drawings/_rels/") + ".rels", frame


def _external_references(count: int):
    def build(tmp_path: Path) -> Path:
        cells = "".join(f'<cell r="A{r}"><v>{r}.5</v></cell>' for r in range(1, 2001))
        link = (f'<externalLink xmlns="{b.MAIN_NS}" xmlns:r="{b.REL_NS}"><externalBook r:id="rId1"><sheetNames>'
                f'<sheetName val="Rates"/></sheetNames><sheetDataSet><sheetData sheetId="0"><row r="1">{cells}</row>'
                "</sheetData></sheetDataSet></externalBook></externalLink>")
        refs = f'<externalReference xmlns:r="{b.REL_NS}" r:id="rIdExt"/>' * count
        return b.rebuild(
            b.base_workbook(tmp_path / "base.xlsx"), tmp_path / "links.xlsx",
            parts={"xl/externalLinks/externalLink1.xml": link,
                   "xl/externalLinks/_rels/externalLink1.xml.rels": f'<Relationships xmlns="{b.PKG_REL_NS}">'
                   + b.relationship("rId1", "externalLinkPath", "file:///C:/rates.xlsx", external=True) + "</Relationships>"},
            subs={"xl/workbook.xml": [("</sheets>", f"</sheets><externalReferences>{refs}</externalReferences>")]},
            workbook_rels=b.relationship("rIdExt", "externalLink", "externalLinks/externalLink1.xml"))
    return build


def _chart_frames(count: int, chart_bytes: int = 0):
    """The chartsheet's drawing holds ``count`` frames that all show the same chart (padded to ``chart_bytes``)."""

    def build(tmp_path: Path) -> Path:
        base, drawing, _, frame = _chartsheet_drawing(tmp_path)
        parts = {}
        if chart_bytes:
            with zipfile.ZipFile(base) as archive:
                chart_name = next(n for n in archive.namelist() if n.startswith("xl/charts/"))
                chart = archive.read(chart_name).decode()
            pad = ("<!--" + "x" * 1017 + "-->") * ((chart_bytes - len(chart)) // 1024)  # 1 KiB comments: no long token
            parts[chart_name] = chart.replace("</", pad + "</", 1)
        return b.rebuild(base, tmp_path / "frames.xlsx", parts=parts,
                         subs={drawing: [(frame, frame * count)]})
    return build


def _image_refs(count: int, image_bytes: int = 64):
    """The chartsheet's drawing shows one image ``count`` times (each ref is read whole and opened)."""

    def build(tmp_path: Path) -> Path:
        base, drawing, drawing_rels, _ = _chartsheet_drawing(tmp_path)
        pic = ('<absoluteAnchor><pos x="0" y="0"/><ext cx="9525" cy="9525"/><pic><nvPicPr><cNvPr id="3" name="Logo"/>'
               '<cNvPicPr/></nvPicPr><blipFill><a:blip xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
               f'xmlns:r="{b.REL_NS}" r:embed="rIdLogo"/></blipFill><spPr/></pic><clientData/></absoluteAnchor>')
        image = b.png(8)
        image += b"\0" * max(0, image_bytes - len(image))
        return b.rebuild(base, tmp_path / "images.xlsx", parts={"xl/media/logo.png": image},
                         subs={drawing: [("</wsDr>", pic * count + "</wsDr>")],
                               drawing_rels: [("</Relationships>", b.relationship("rIdLogo", "image", "/xl/media/logo.png") + "</Relationships>")]})
    return build


def _drawing_linked_twice(tmp_path: Path) -> Path:
    base, drawing, _, _ = _chartsheet_drawing(tmp_path)
    rels = "xl/chartsheets/_rels/sheet1.xml.rels"
    again = b.relationship("rIdAgain", "drawing", f"/{drawing}")
    return b.rebuild(base, tmp_path / "twice.xlsx", subs={rels: [("</Relationships>", again + "</Relationships>")]})


def _sheet_listed_twice(tmp_path: Path) -> Path:
    base = b.base_workbook(tmp_path / "base.xlsx")
    with zipfile.ZipFile(base) as archive:
        workbook = archive.read("xl/workbook.xml").decode()
    entry = workbook[workbook.index("<sheet "):workbook.index("/>", workbook.index("<sheet ")) + 2]
    return b.rebuild(base, tmp_path / "listed.xlsx",
                     subs={"xl/workbook.xml": [("</sheets>", entry.replace('name="Data"', 'name="Again"').replace('sheetId="1"', 'sheetId="9"') + "</sheets>")]})


_AMPLIFIERS = {
    "2000-references-to-one-external-link": _external_references(2_000),
    "300-frames-of-one-chart": _chart_frames(300),
    "200-frames-of-one-3-mib-chart": _chart_frames(200, chart_bytes=3 * MIB),  # under the frame cap, over the read budget
    "300-refs-to-one-image": _image_refs(300),
    "100-refs-to-one-1-mib-image": _image_refs(100, image_bytes=MIB),  # under the ref cap, over the read budget
    "one-drawing-linked-twice": _drawing_linked_twice,
    "one-sheet-listed-twice": _sheet_listed_twice,
}


@pytest.mark.parametrize("name", list(_AMPLIFIERS))
def test_a_part_referenced_over_and_over_is_refused_with_bounded_memory(tmp_path: Path, name: str) -> None:
    path = _AMPLIFIERS[name](tmp_path)
    result = _parse_in_subprocess(path)
    assert (result["status"], result["code"]) == ("failed", "workbook_too_large"), result
    assert result["viewer"] != "shown"
    assert result["growth"] < 200 * MIB, result


def test_external_links_are_not_opened_and_a_few_references_still_parse(tmp_path: Path) -> None:
    path = _external_references(64)(tmp_path)
    parts = _parts(path)
    assert not any(name.startswith("xl/externalLinks/") for name in parts)
    output = ExcelParser().parse(path, "DOC-1", "RUN-1")
    assert output["status"] == "parsed"
    assert "0.5" not in {block["text"] for block in output["text_blocks"]}  # cached external values are not read


def test_a_few_chart_frames_and_image_refs_still_parse(tmp_path: Path) -> None:
    for build in (_chart_frames(4), _image_refs(4)):
        path = build(tmp_path)
        assert ExcelParser().parse(path, "DOC-1", "RUN-1")["status"] == "parsed"
        (tmp_path / "base.xlsx").unlink()
