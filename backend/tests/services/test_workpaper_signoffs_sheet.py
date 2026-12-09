"""E5 (R98b): the workpaper's Sign-offs sheet. Fictional data only. The key test builds the workbook without and with
sign-offs and compares every cell of every other sheet: nothing else may move."""

from __future__ import annotations

import io
from typing import Any

from openpyxl import load_workbook
from test_workpaper_export_links_monthly import LINE, _recalculation, _register

from backend.app.services.workpaper_export_service import build_workbook


def _state(kind: str, key: str, *, name: str = "Avery Lane", initials: str = "AL", at: str = "2026-12-02T10:00:00+00:00",
           signed: bool = True, stale: list[str] | None = None) -> dict[str, Any]:
    names = {"values": "values", "lines": "calculation lines", "settings": "engagement settings",
             "documents": "documents", "methodology": "methodology"}
    return {"target_type": kind, "target_key": key, "role": "reviewer", "signed": signed,
            "by": {"name": name, "initials": initials, "user_id": "u1"} if signed else None, "at": at,
            "stale": bool(stale), "stale_reason": ", ".join(names[p] for p in stale or []) or None,
            "stale_parts": stale or []}


STATES = [
    _state("calc_line", LINE, name="Sam Ortiz", initials="SO", at="2026-12-03T09:00:00+00:00"),
    _state("page", "verification", at="2026-12-02T05:00:00-05:00", stale=["values", "documents"]),  # 10:00 UTC
    _state("verification_block", "scope1", at="2026-12-02T11:30:00+00:00"),
    _state("page", "methodology_review", name="=Mallory", initials="=M", at="2026-12-01T08:15:00+00:00"),
    _state("page", "verification", signed=False, at="2026-12-05T00:00:00+00:00"),  # cancelled: not listed
]


def _build(**extra: Any) -> Any:
    data = build_workbook(engagement={"name": "Fictional Co FY2025"}, recalculation=_recalculation(),
                          register=_register(), items=[{"kind": "ask", "item_key": "ASK-1", "payload": {}}],
                          exported_by="a@example.test", **extra)
    return load_workbook(io.BytesIO(data))


def _cells(sheet: Any) -> list[list[Any]]:
    return [[(c.value, c.number_format, c.hyperlink.location if c.hyperlink else None) for c in row]
            for row in sheet.iter_rows()]


def test_every_cell_of_every_other_sheet_is_identical_with_and_without_sign_offs() -> None:
    before, after = _build(), _build(signoffs=STATES)
    assert "Sign-offs" not in before.sheetnames  # without the caller's sign-offs the workbook says what it always did
    assert [s.title for s in after.worksheets if s.title != "Sign-offs"] == [s.title for s in before.worksheets]
    for sheet in before.worksheets:
        a, b = _cells(sheet), _cells(after[sheet.title])
        if sheet.title == "Summary":
            a = [r for r in a if r[0][0] != "Exported"]
            b = [r for r in b if r[0][0] != "Exported"]
        assert a == b, sheet.title


def test_the_latest_sign_off_of_each_page_block_and_line_is_listed_with_who_when_state_and_cover() -> None:
    sheet = _build(signoffs=STATES)["Sign-offs"]
    rows = [[c.value for c in r] for r in sheet.iter_rows(min_row=3)]
    assert [r[:2] for r in rows] == [
        ["Data point review (verification)", "Page"], ["Methodology review", "Page"],
        ["Data point review, block: scope1", "Data point review block"],
        ["Stationary combustion, Natural gas, Harbor plant", "Calculation line"]]
    verification, methodology, block, line = rows
    assert verification[2:6] == ["Avery Lane", "AL", "Reviewer", "2026-12-02 10:00:00 UTC"]  # 05:00 at -05:00
    assert verification[6:8] == ["Changed since signing", "values, documents"]
    assert verification[8] == "values, calculation lines, methodology, engagement settings, documents, calculation rules"
    assert methodology[6:9] == ["Current", None, "methodology"]
    assert block[5] == "2026-12-02 11:30:00 UTC" and block[6] == "Current"
    assert line[2:6] == ["Sam Ortiz", "SO", "Reviewer", "2026-12-03 09:00:00 UTC"] and line[6] == "Current"
    assert len(rows) == 4  # the cancelled sign-off is not a sign-off


def test_a_line_row_links_to_sources_and_names_from_people_stay_text() -> None:
    book = _build(signoffs=STATES)
    sheet = book["Sign-offs"]
    assert sheet["A6"].hyperlink is not None and sheet["A6"].hyperlink.location == "'Sources'!A3"
    assert all(sheet.cell(row=r, column=1).hyperlink is None for r in (3, 4, 5))
    mallory = sheet["C4"]
    assert mallory.value == "=Mallory" and mallory.data_type == "s"


def test_no_sign_offs_gives_an_empty_sheet_and_unreadable_ones_say_so() -> None:
    assert _build(signoffs=[])["Sign-offs"].max_row == 2  # the note line and the header only
    broken = _build(signoffs=None, signoffs_unavailable=True)["Sign-offs"]
    assert broken["A1"].value.startswith("The sign-offs could not be read") and broken.max_row == 2


def test_the_sign_offs_sheet_is_protected_like_the_others() -> None:
    assert _build(signoffs=STATES)["Sign-offs"].protection.sheet is True


def test_a_moment_without_a_zone_is_taken_as_utc_and_the_zone_is_always_written() -> None:
    from backend.app.services.workpaper_export_service import _when_utc

    assert _when_utc("2026-12-02T10:00:00") == "2026-12-02 10:00:00 UTC"
    assert _when_utc("2026-12-02T10:00:00Z") == "2026-12-02 10:00:00 UTC"
    assert _when_utc("2026-12-02T23:30:00-05:00") == "2026-12-03 04:30:00 UTC"
    assert _when_utc(None) is None
