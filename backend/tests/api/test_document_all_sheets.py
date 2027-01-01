"""Every sheet of a workbook gets its tab; a sheet's cells come when it is opened (flags 169 and 174)."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from openpyxl import Workbook

from backend.app.adapters.parsers import excel_parser
from backend.app.services import document_content_service as content_service
from backend.app.services.source_anchors import locate, read_source


def _book(sheets: dict[str, int], columns: int = 2) -> bytes:
    """name -> filled rows (0: an empty sheet)."""

    book = Workbook()
    book.remove(book.active)
    for name, rows in sheets.items():
        sheet = book.create_sheet(name)
        for r in range(1, rows + 1):
            sheet.append([f"{name} line {r} column {c}" for c in range(columns)])
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def _path(tmp_path: Path, data: bytes, name: str = "book.xlsx") -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


def test_every_sheet_is_listed_in_the_files_order_empty_ones_too(tmp_path: Path) -> None:
    names = [f"Site {n}" for n in range(1, 61)]
    path = _path(tmp_path, _book({n: (0 if n == "Site 2" else 1) for n in names}))
    content = content_service.document_content(path, all_sheets=True)
    assert [s["name"] for s in content["sheets"]] == names
    assert content["sheets"][1] == {"name": "Site 2", "columns": 0, "rows": []}
    # Past the sheets read at once, a sheet says its cells were not sent, and the file is not called cut short.
    assert content["sheets"][-1] == {"name": "Site 60", "columns": 0, "rows": [], "loaded": False}
    assert content["truncated"] is False


def test_sheets_past_the_cell_budget_are_listed_and_load_on_their_own(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(content_service, "MAX_CELLS", 30)
    path = _path(tmp_path, _book({"A": 10, "B": 10, "C": 2}))
    content = content_service.document_content(path, all_sheets=True)
    a, b, c = content["sheets"]
    assert len(a["rows"]) == 10 and "loaded" not in a
    assert (b["loaded"], b["rows"], c["loaded"]) == (False, [], False)
    alone = content_service.document_content(path, only_sheet="B")
    assert [s["name"] for s in alone["sheets"]] == ["B"] and len(alone["sheets"][0]["rows"]) == 10
    assert alone["truncated"] is False
    with pytest.raises(content_service.FocusError):
        content_service.document_content(path, only_sheet="Z")


def test_a_sheet_longer_than_the_budget_says_so_itself(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(content_service, "MAX_CELLS", 10)
    path = _path(tmp_path, _book({"Long": 20}))
    content = content_service.document_content(path, all_sheets=True)
    assert content["sheets"][0]["truncated"] is True and len(content["sheets"][0]["rows"]) == 5
    assert content["truncated"] is True


def test_an_xls_lists_every_sheet_too(tmp_path: Path, monkeypatch) -> None:
    from backend.tests.adapters.parsers._xls_builder import xls_bytes

    monkeypatch.setattr(content_service, "MAX_SHEETS", 1)
    path = _path(tmp_path, xls_bytes({"One": [["a"]], "Two": [["b"]], "Empty": []}), "book.xls")
    content = content_service.document_content(path, all_sheets=True)
    assert [(s["name"], s.get("loaded", True)) for s in content["sheets"]] == [
        ("One", True), ("Two", False), ("Empty", False)]
    assert content_service.document_content(path, only_sheet="Two")["sheets"][0]["rows"] == [
        {"number": 1, "cells": ["b"]}]


def test_the_safety_scan_of_the_same_file_runs_once(tmp_path: Path, monkeypatch) -> None:
    path = _path(tmp_path, _book({"Once only": 3}))
    calls = []
    real = excel_parser._check_workbook_budget
    monkeypatch.setattr(excel_parser, "_check_workbook_budget", lambda data: calls.append(1) or real(data))
    for _ in range(3):
        excel_parser.read_only_workbook(path).close()
    assert len(calls) == 1


def test_a_quote_on_a_sheet_not_sent_at_once_is_still_located(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(content_service, "MAX_SHEETS", 1)
    path = _path(tmp_path, _book({"First": 3, "Later": 3}))
    source = read_source(path, "doc-later-sheet", None)
    assert source is not None
    assert locate(source, "Later line 2 column 1", None) == [{"kind": "cell", "sheet": "Later", "cell": "B2"}]
