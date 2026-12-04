"""RD-2: large real workbooks never run the reader out of memory.

- A workbook is streamed a row at a time, and what one read keeps is capped (``MAX_XLSX_CELLS``, table slots, cell
  text). Past a cap the output is ``partial`` with ``read_counts`` and ``skipped_counts``: nothing is lost silently.
- Under the caps, the output is byte for byte what the reader gave before RD-2 (``data/excel_golden_outputs.json``,
  recorded on staging at 2724491f).
- Memory is measured in a fresh process (peak RSS growth over the read, after imports), for utility exports of
  20,000, 60,000 and 150,000 rows x 12 columns, and for hostile shapes: 16,384-column rows, 1,000 sheets, huge
  merged ranges and a sheet declared 16,384 columns by 1,048,576 rows wide.

The large workbooks are generated in the test, never committed.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from openpyxl import Workbook

import backend.app.adapters.parsers.excel_parser as excel_parser
from backend.app.adapters.parsers.excel_parser import MAX_XLSX_CELLS, ExcelParser
from backend.app.services.ai_locator import document_lines, row_lines
from backend.tests.adapters.parsers._large_workbook import raw_workbook, usage_workbook

MIB = 1024 * 1024
ROOT = Path(__file__).resolve().parents[4]
GOLDEN = json.loads((Path(__file__).parent / "data" / "excel_golden_outputs.json").read_text(encoding="utf-8"))
XLSX_MEDIA = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
# One read, whatever the workbook: the output at the cell cap measures about 320 MiB; 350 MiB keeps it well under the
# reader's 768m and the API's 896m.
MAX_READ_GROWTH = 350 * MIB


def _workbook(path: Path, sheets: dict[str, list[list[Any]]]) -> Path:
    book = Workbook()
    first = True
    for name, rows in sheets.items():
        sheet = book.active if first else book.create_sheet(name)
        if first:
            sheet.title = name
            first = False
        for row in rows:
            sheet.append(row)
    book.save(path)
    return path


def _parse(path: Path) -> dict:
    return ExcelParser().parse(path, "DOC-1", "RUN-1")


# --- no change for normal files ---------------------------------------------------------------------------------

def _line(line: Any) -> list[Any]:
    return [type(line).__name__, line.alias, line.text, line.page_number, line.block_id, line.source_reference,
            [_line(cell) for cell in getattr(line, "cells", ())]]


def _golden(path: Path) -> dict[str, Any]:
    """The parse output and the lines Sustentra's AI is shown (``document_lines``, ``row_lines``), as sha256 of
    their JSON, the way ``data/excel_golden_outputs.json`` recorded them on staging."""

    output = ExcelParser().parse(path, "DOC-G", "RUN-G")
    lines = {name: hashlib.sha256(json.dumps([_line(line) for line in build(output)],
                                             ensure_ascii=False).encode()).hexdigest()
             for name, build in (("document_lines_sha256", document_lines), ("row_lines_sha256", row_lines))}
    output["created_at"] = "T"
    return {"sha256": hashlib.sha256(json.dumps(output, ensure_ascii=False).encode()).hexdigest(),
            "status": output["status"], "text_blocks": len(output["text_blocks"]), **lines}


@pytest.mark.parametrize("name", [n for n in GOLDEN["outputs"] if not n.startswith("generated:")])
def test_a_workbook_under_the_caps_reads_to_exactly_the_bytes_it_did_before(name: str) -> None:
    # The parser output and the AI's line lists, byte for byte (the line lists were slimmed in RD-2).
    assert _golden(ROOT / name) == GOLDEN["outputs"][name], f"{name}: the output changed for a workbook under the caps"


def test_a_generated_3000_row_export_reads_to_exactly_the_bytes_it_did_before(tmp_path: Path) -> None:
    assert _golden(usage_workbook(tmp_path / "usage.xlsx", 3000)) == GOLDEN["outputs"]["generated:usage_3000"]


def test_the_epa_reference_workbook_is_under_every_cap() -> None:
    output = _parse(ROOT / "reference-data/emission-factors/source/power_profiler_zipcode_tool_v14.2.xlsx")
    assert output["status"] == "parsed" and "partial" not in output
    assert len(output["text_blocks"]) < MAX_XLSX_CELLS
    assert sum(len(row) for table in output["tables"] for row in table["rows"]) < excel_parser.MAX_XLSX_TABLE_SLOTS


# --- partial reads: flags and counts -----------------------------------------------------------------------------

def _two_sheets(tmp_path: Path) -> Path:
    # 14 filled cells in 5 rows on "Usage" (row 4 has a blank cell), 8 in 4 rows on "Notes".
    return _workbook(tmp_path / "two.xlsx", {
        "Usage": [["a", "b", "c"], [1, 2, 3], [4, 5, 6], [7, None, 9], [10, 11, 12]],
        "Notes": [["x", "y"], ["p", "q"], ["r", "s"], ["t", "u"]],
    })


def test_a_workbook_past_the_cell_cap_is_partial_with_what_was_read_and_what_was_not(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(excel_parser, "MAX_XLSX_CELLS", 7)
    output = _parse(_two_sheets(tmp_path))
    assert output["status"] == "partial" and output["partial"] is True
    # Rows 1-2 whole and the first cell of row 3: 7 cells in 3 rows of one sheet.
    assert output["read_counts"] == {"sheets": 1, "rows": 3, "cells": 7}
    # Row 3's last two cells, rows 4-5 (5 cells: one is blank) and all of "Notes" (8 cells in 4 rows, a sheet none of was read).
    assert output["skipped_counts"] == {"sheets": 1, "rows": 6, "cells": 15}
    assert [b["text"] for b in output["text_blocks"]] == ["a", "b", "c", "1", "2", "3", "4"]
    assert output["tables"][0]["rows"] == [["a", "b", "c"], [1, 2, 3], [4]]
    warning = next(w for w in output["warnings"] if w["code"] == "workbook_truncated")
    assert "after 7 filled cells, in sheet 'Usage'" in warning["message"]


def test_read_and_skipped_counts_add_up_to_the_whole_workbook(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _two_sheets(tmp_path)
    for cap in range(1, 22):
        monkeypatch.setattr(excel_parser, "MAX_XLSX_CELLS", cap)
        output = _parse(path)
        read, skipped = output["read_counts"], output["skipped_counts"]
        assert read["cells"] == cap and read["cells"] + skipped["cells"] == 22, cap
        assert read["rows"] + skipped["rows"] == 9, cap  # a row cut in two counts as read
        assert read["sheets"] + skipped["sheets"] == 2, cap


def test_a_workbook_of_exactly_the_cap_is_read_whole(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(excel_parser, "MAX_XLSX_CELLS", 22)
    output = _parse(_two_sheets(tmp_path))
    assert output["status"] == "parsed"
    assert {"partial", "read_counts", "skipped_counts"}.isdisjoint(output)


def test_a_workbook_under_the_caps_carries_no_partial_keys(tmp_path: Path) -> None:
    output = _parse(_two_sheets(tmp_path))
    assert output["status"] == "parsed"
    assert {"partial", "read_counts", "skipped_counts"}.isdisjoint(output)


def test_the_table_slot_cap_stops_a_sheet_declared_far_wider_than_its_cells(tmp_path: Path) -> None:
    # One cell at A1 and one at XFD1048576: openpyxl pads every row in between to 16,384 columns.
    path = raw_workbook(tmp_path / "padded.xlsx", [
        '<sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>first</t></is></c></row>'
        '<row r="1048576"><c r="XFD1048576"><v>2</v></c></row></sheetData>'], dimension="A1:XFD1048576")
    output = _parse(path)
    assert output["status"] == "partial" and output["partial"] is True
    assert output["read_counts"] == {"sheets": 1, "rows": 1, "cells": 1}
    assert output["skipped_counts"] == {"sheets": 0, "rows": 1, "cells": 1}
    assert sum(len(row) for row in output["tables"][0]["rows"]) <= excel_parser.MAX_XLSX_PADDED_SLOTS
    assert any("table cells" in w["message"] for w in output["warnings"] if w["code"] == "workbook_truncated")


def test_a_stray_cell_far_right_does_not_cut_a_sheet_that_reads_whole_today(tmp_path: Path) -> None:
    # 1,000 rows x 12 and one cell at XFD1: openpyxl pads every row to 16,384 columns. Staging read it whole; the
    # table cells are counted up to each row's last filled cell, and the padding has its own, larger bound.
    rows = "".join(f'<row r="{r}">' + "".join(f'<c r="{chr(64 + c)}{r}"><v>{r * c}</v></c>' for c in range(1, 13))
                   + (f'<c r="XFD{r}"><v>1</v></c>' if r == 1 else "") + "</row>" for r in range(1, 1_001))
    output = _parse(raw_workbook(tmp_path / "stray.xlsx", [f"<sheetData>{rows}</sheetData>"],
                                 dimension="A1:XFD1000"))
    assert output["status"] == "parsed" and "partial" not in output
    assert len(output["text_blocks"]) == 12_001
    assert all(len(row) == 16_384 for row in output["tables"][0]["rows"])  # padded as before


def test_a_row_written_without_its_number_keeps_the_cells_own_reference(tmp_path: Path) -> None:
    # A <row> may leave out r; its cells keep theirs. The cell cites A5, as the file says and staging did.
    output = _parse(raw_workbook(tmp_path / "rowless.xlsx", [
        '<sheetData><row><c r="A5" t="inlineStr"><is><t>Total kWh</t></is></c><c r="B5"><v>1200</v></c></row>'
        "</sheetData>"]))
    assert [r["cell_or_range"] for r in output["source_references"]] == ["A5", "B5"]
    assert [b["block_id"] for b in output["text_blocks"]] == ["openpyxl-S1-A5", "openpyxl-S1-B5"]


def test_the_text_cap_stops_a_workbook_of_long_cells(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(excel_parser, "MAX_XLSX_TEXT_CHARS", 2_500)
    path = _workbook(tmp_path / "notes.xlsx", {"Notes": [["n" * 1_000] for _ in range(5)]})
    output = _parse(path)
    assert output["status"] == "partial"
    assert output["read_counts"] == {"sheets": 1, "rows": 2, "cells": 2}
    assert output["skipped_counts"] == {"sheets": 0, "rows": 3, "cells": 3}
    assert any("characters of cell text" in w["message"] for w in output["warnings"])


def test_a_rest_that_cannot_be_counted_is_reported_as_unknown_not_as_nothing(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(excel_parser, "MAX_XLSX_CELLS", 4)

    def broken(*_args: Any) -> tuple[int, int]:
        raise ValueError("damaged sheet")

    monkeypatch.setattr(excel_parser, "_filled_in_sheet", broken)
    output = _parse(_two_sheets(tmp_path))
    assert output["status"] == "partial" and output["partial"] is True
    assert output["read_counts"]["cells"] == 4 and output["skipped_counts"] is None


def test_counting_the_rest_stops_at_its_bound(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(excel_parser, "MAX_XLSX_CELLS", 4)
    monkeypatch.setattr(excel_parser, "MAX_COUNTED_CELLS", 10)  # the two sheets hold 23 cells to parse
    output = _parse(_two_sheets(tmp_path))
    assert output["partial"] is True and output["read_counts"]["cells"] == 4
    assert output["skipped_counts"] is None  # not counted, never reported as nothing skipped


def test_a_partial_output_matches_the_parser_output_contract(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads((ROOT / "contracts" / "parser_output.schema.json").read_text(encoding="utf-8"))
    monkeypatch.setattr(excel_parser, "MAX_XLSX_CELLS", 5)
    jsonschema.validate(_parse(_two_sheets(tmp_path)), schema)
    jsonschema.validate(_parse(_workbook(tmp_path / "one.xlsx", {"S": [[1]]})), schema)

    def broken(*_args: Any) -> tuple[int, int]:
        raise ValueError("damaged sheet")

    monkeypatch.setattr(excel_parser, "_filled_in_sheet", broken)
    jsonschema.validate(_parse(_two_sheets(tmp_path)), schema)  # skipped_counts null


def test_a_cell_at_a_shifted_place_keeps_its_coordinate(tmp_path: Path) -> None:
    # Rows and columns that start late, with gaps: the coordinate is where the cell sits.
    book = Workbook()
    sheet = book.active
    sheet.title = "Gaps"
    sheet["C4"] = "first"
    sheet["AA4"] = 2.5
    sheet["B9"] = "later"
    book.save(tmp_path / "gaps.xlsx")
    output = _parse(tmp_path / "gaps.xlsx")
    assert [(r["cell_or_range"], r["text_snippet"]) for r in output["source_references"]] == [
        ("C4", "first"), ("AA4", "2.5"), ("B9", "later")]
    assert [b["block_id"] for b in output["text_blocks"]] == [
        "openpyxl-Gaps-C4", "openpyxl-Gaps-AA4", "openpyxl-Gaps-B9"]


# --- bounded memory, measured in a fresh process ----------------------------------------------------------------

_GENERATE = """
import sys
from pathlib import Path
from backend.tests.adapters.parsers._large_workbook import usage_workbook
usage_workbook(Path(sys.argv[1]), int(sys.argv[2]))
"""

_MEASURE = """
import json, resource, sys
from pathlib import Path
import openpyxl.reader.excel, openpyxl.worksheet._reader, openpyxl.worksheet._read_only  # imports are not the read
from backend.app.adapters.parsers.excel_parser import ExcelParser
from backend.app.services.document_content_service import document_content

def peak():
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024)

path, what = Path(sys.argv[1]), sys.argv[2]
before = peak()
if what == "ai":  # the parse, then the lines Sustentra's AI reads (routing, then extraction), as the reader holds them
    import hashlib
    from backend.app.services import document_parts as dp
    from backend.app.services.ai_locator import document_lines, row_lines
    out = ExcelParser().parse(path, "DOC-1", "RUN-1")
    for build in (document_lines, row_lines):
        lines = build(out)
        key = json.dumps([[line.alias, line.text] for line in lines], ensure_ascii=False)  # the read cache's key
        hashlib.sha256(key.encode()).hexdigest()
        del key
        for part in dp.iter_parts(lines, max_chars=dp.part_chars(150_000, 8_000)):
            chr(10).join(f"{line.alias}: {line.text}" for line in part.lines)
        del lines
    summary = {"status": out["status"], "cells": len(out["text_blocks"])}
elif what == "content":
    content = document_content(path, sys.argv[3])
    summary = {"truncated": content["truncated"], "rows": sum(len(s["rows"]) for s in content["sheets"])}
else:
    out = ExcelParser().parse(path, "DOC-1", "RUN-1")
    summary = {"status": out["status"], "cells": len(out["text_blocks"]), "partial": out.get("partial"),
               "read": out.get("read_counts"), "skipped": out.get("skipped_counts")}
print(json.dumps({**summary, "growth": peak() - before}))
"""


def _run(script: str, *args: str) -> str:
    done = subprocess.run([sys.executable, "-c", script, *args], cwd=ROOT, capture_output=True, text=True,
                          env={"PYTHONPATH": str(ROOT), "PATH": ""}, timeout=600)
    assert done.returncode == 0, done.stderr[-2000:]
    return done.stdout


def _measure(path: Path, what: str = "parse") -> dict:
    """The read of ``path`` in a fresh process: ``growth`` is how far its peak RSS rose over the read, in bytes,
    so memory held inside openpyxl and the XML parser counts too."""

    return json.loads(_run(_MEASURE, str(path), what, XLSX_MEDIA).strip().splitlines()[-1])


@pytest.fixture(scope="module")
def usage_exports(tmp_path_factory: pytest.TempPathFactory) -> dict[int, Path]:
    folder = tmp_path_factory.mktemp("usage")
    paths = {}
    for rows in (20_000, 60_000, 150_000):
        paths[rows] = folder / f"usage-{rows}.xlsx"
        _run(_GENERATE, str(paths[rows]), str(rows))  # in its own process, so the coverage tracer is not timed
    return paths


def test_a_20000_row_export_reads_whole_as_it_did_before(usage_exports: dict[int, Path]) -> None:
    result = _measure(usage_exports[20_000])
    assert result["status"] == "parsed" and result["partial"] is None, result
    assert result["cells"] == 20_001 * 12
    assert result["growth"] < MAX_READ_GROWTH, result


@pytest.mark.parametrize("rows", [60_000, 150_000])
def test_a_larger_utility_export_reads_in_part_with_bounded_memory(usage_exports: dict[int, Path], rows: int) -> None:
    result = _measure(usage_exports[rows])
    assert result["growth"] < MAX_READ_GROWTH, result
    total_cells, total_rows = (rows + 1) * 12, rows + 1  # the header row too
    assert result["status"] == "partial" and result["partial"] is True
    assert result["cells"] == MAX_XLSX_CELLS == result["read"]["cells"]
    assert result["read"]["cells"] + result["skipped"]["cells"] == total_cells
    assert result["read"]["rows"] + result["skipped"]["rows"] == total_rows
    assert result["read"]["sheets"] == 1 and result["skipped"]["sheets"] == 0


def test_the_lines_sustentras_ai_reads_stay_bounded_at_the_cap(usage_exports: dict[int, Path]) -> None:
    # Measured 494 MiB at the 300,000-cell cap: the parse, the AI's line lists and its read-cache key (the one
    # place the whole text is joined into one string). The reader's limit is 768m.
    result = _measure(usage_exports[60_000], "ai")
    assert result["status"] == "partial" and result["cells"] == MAX_XLSX_CELLS
    assert result["growth"] < 560 * MIB, result


def test_the_content_viewer_streams_a_large_workbook(usage_exports: dict[int, Path]) -> None:
    result = _measure(usage_exports[150_000], "content")
    assert result["truncated"] is True and result["rows"] > 0
    assert result["growth"] < 150 * MIB, result


def _cell_row(number: int, width: int) -> str:
    return f'<row r="{number}">' + f"<c><v>{number}</v></c>" * width + "</row>"


def _hostile(tmp_path: Path, name: str) -> Path:
    path = tmp_path / f"{name}.xlsx"
    if name == "wide_rows":  # 100 rows of 16,384 filled cells (Excel's widest)
        return raw_workbook(path, ["<sheetData>" + "".join(_cell_row(r, 16_384) for r in range(1, 101))
                                   + "</sheetData>"])
    if name == "many_sheets":  # 1,000 sheets of 300 rows x 12
        sheet = "<sheetData>" + "".join(_cell_row(r, 12) for r in range(1, 301)) + "</sheetData>"
        return raw_workbook(path, [sheet] * 1_000)
    if name == "huge_merged_ranges":  # 50,000 merged ranges, each over most of the sheet, around 20,000 rows
        merges = "".join(f'<mergeCell ref="A{i}:XFD{1_048_576 - i}"/>' for i in range(1, 50_001))
        return raw_workbook(path, ["<sheetData>" + "".join(_cell_row(r, 12) for r in range(1, 20_001))
                                   + f'</sheetData><mergeCells count="50000">{merges}</mergeCells>'])
    assert name == "declared_huge"  # declared 16,384 x 1,048,576, holding two cells at its corners
    return raw_workbook(path, ['<sheetData><row r="1"><c r="A1"><v>1</v></c></row><row r="1048576">'
                               '<c r="XFD1048576"><v>2</v></c></row></sheetData>'], dimension="A1:XFD1048576")


@pytest.mark.parametrize("name", ["wide_rows", "many_sheets", "huge_merged_ranges", "declared_huge"])
def test_a_hostile_workbook_is_read_with_bounded_memory(tmp_path: Path, name: str) -> None:
    path = _hostile(tmp_path, name)
    assert path.stat().st_size < 5 * MIB
    result = _measure(path)
    assert result["growth"] < MAX_READ_GROWTH, result
    assert result["status"] in ("parsed", "partial")
    if result["status"] == "partial":
        assert result["partial"] is True and result["skipped"] is not None
    viewer = _measure(path, "content")
    assert viewer["growth"] < 150 * MIB, viewer
