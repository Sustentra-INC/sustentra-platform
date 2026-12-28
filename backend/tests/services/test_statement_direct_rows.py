"""A "direct" Scope 1 row is read only when no other Scope 1 figure is printed. Invented files: xlsx, csv and pdf."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import openpyxl
import pymupdf
import pytest

from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.parser_service import ParserService
from backend.app.services.reported_totals import ReportedTotalsExtractor

HEADER = ["Emissions", "Metric tons CO2e"]
Tables = list[list[tuple[str, str]]]


def _grid(tables: Tables) -> list[list[str]]:
    grid: list[list[str]] = []
    for n, table in enumerate(tables):
        grid += ([[], []] if n else []) + [HEADER] + [list(row) for row in table]
    return grid


def _csv(path: Path, tables: Tables) -> Path:
    out = path / "s.csv"
    out.write_text("".join(",".join(f'"{c}"' for c in row) + "\n" for row in _grid(tables)))
    return out


def _xlsx(path: Path, tables: Tables) -> Path:
    book = openpyxl.Workbook()
    for row in _grid(tables):
        book.active.append(row or [None])
    out = path / "s.xlsx"
    book.save(out)
    return out


def _pdf(path: Path, tables: Tables) -> Path:
    doc = pymupdf.open()
    page = doc.new_page()
    y = 80
    for table in tables:
        page.insert_text((72, y), HEADER[0])
        page.insert_text((360, y), HEADER[1])
        for n, (label, value) in enumerate(table):
            page.insert_text((72, y + 40 + 35 * n), label)
            page.insert_text((380, y + 40 + 35 * n), value)
        y += 40 + 35 * len(table) + 90
    out = path / "s.pdf"
    doc.save(out)
    return out


def _scope1(path: Path) -> Any:
    parsed = ParserService().parse_document(path, document_id="DOC-1", processing_run_id="RUN-1")
    targets = ExtractionTargetService().get_targets_for_canonical_type("CT-GHG-WORKBOOK")
    items = ReportedTotalsExtractor().extract(parsed, targets, "EV-1").candidates
    return next(c for c in items if c["field_name"] == "scope1_total")["normalized_value"]


MAKE = [_csv, _xlsx, _pdf]


@pytest.mark.parametrize("make", MAKE)
def test_a_total_is_read_over_its_direct_parts(tmp_path: Path, make: Callable[[Path, Tables], Path]) -> None:
    rows = [("Scope 1 direct emissions", "700"), ("Scope 1 direct fugitive emissions", "500"),
            ("Scope 1 total", "1,200")]
    assert _scope1(make(tmp_path, [rows])) == 1200


@pytest.mark.parametrize("make", MAKE)
def test_a_plant_tables_direct_row_leaves_the_companys_figure(tmp_path: Path,
                                                              make: Callable[[Path, Tables], Path]) -> None:
    tables = [[("Scope 1", "1,200"), ("Scope 3", "90")], [("Scope 1, direct emissions", "400"), ("Scope 3", "90")]]
    assert _scope1(make(tmp_path, tables)) == 1200


@pytest.mark.parametrize("make", MAKE)
def test_a_direct_row_alone_is_the_scope_1_figure(tmp_path: Path, make: Callable[[Path, Tables], Path]) -> None:
    assert _scope1(make(tmp_path, [[("Scope 1, direct emissions", "700"), ("Scope 3", "90")]])) == 700


@pytest.mark.parametrize("make", MAKE)
@pytest.mark.parametrize("label", ["Total Scope 1 emissions", "Total Scope 1", "Scope 1 total emissions",
                                   "Total direct emissions (Scope 1)", "Scope 1 subtotal", "Gross Scope 1 emissions"])
def test_a_direct_part_is_never_read_beside_a_total_label(tmp_path: Path, make: Callable[[Path, Tables], Path],
                                                          label: str) -> None:
    rows = [("Scope 1 direct emissions", "700"), (label, "1,200"), ("Scope 3", "90")]
    assert _scope1(make(tmp_path, [rows])) in (1200, None)


@pytest.mark.parametrize("make", MAKE)
def test_two_direct_parts_and_no_total_are_not_read(tmp_path: Path, make: Callable[[Path, Tables], Path]) -> None:
    rows = [("Scope 1 direct emissions", "700"), ("Scope 1 direct fugitive emissions", "500"), ("Scope 3", "90")]
    assert _scope1(make(tmp_path, [rows])) is None


@pytest.mark.parametrize("make", MAKE)
def test_a_direct_total_row_alone_is_read(tmp_path: Path, make: Callable[[Path, Tables], Path]) -> None:
    assert _scope1(make(tmp_path, [[("Scope 1 - direct emissions total", "700"), ("Scope 3", "90")]])) == 700


@pytest.mark.parametrize("make", MAKE)
def test_a_total_of_several_scopes_does_not_hide_the_direct_row(tmp_path: Path,
                                                                make: Callable[[Path, Tables], Path]) -> None:
    rows = [("Scope 1 direct emissions", "700"), ("Scope 3", "90"), ("Total Scope 1 and 2", "900")]
    assert _scope1(make(tmp_path, [rows])) == 700
