"""B-10: the workpaper's Notes sheet. Fictional data only. The key test builds the workbook without and with notes and
compares every cell of every other sheet: nothing else may move."""

from __future__ import annotations

import io
from typing import Any

from openpyxl import load_workbook
from test_workpaper_export_links_monthly import LINE, _recalculation, _register

from backend.app.services.comment_service import box_prefix
from backend.app.services.workpaper_export_service import NOTES_UNAVAILABLE, build_workbook

MOVED = "[Moved from the examination note]\n\nCheck the January bill."


def _note(cid: str, kind: str, key: str, body: str, when: str, author: str = "Avery Lane", **extra: Any) -> dict[str, Any]:
    return {"id": cid, "target_type": kind, "target_key": key, "body": body, "author_name": author,
            "created_at": when, "edited_at": None, "deleted": False, "deleted_at": None, **extra}


NOTES = [
    _note("c3", "calc_line", LINE, "Second thought: the meter is shared.", "2026-12-02T10:00:00+00:00", "Sam Ortiz"),
    _note("c1", "calc_line", LINE, MOVED, "2026-12-01T09:30:00+00:00"),
    _note("c2", "document", "doc-2", "=SUM(A1:A2) is not a formula", "2026-12-01T11:00:00+00:00",
          edited_at="2026-12-01T12:15:00+00:00"),
    _note("c4", "data_point", f"vr:{LINE}:fac-harbor", "Facility name differs.", "2026-12-03T08:00:00+00:00"),
    _note("c5", "calc_box", f"{box_prefix(LINE)}:activity", "Box note.", "2026-12-03T09:00:00+00:00"),
    _note("c6", "methodology_field", "boundary", "Ask about leased space.", "2026-12-04T09:00:00+00:00"),
    _note("c7", "calc_line", LINE, "This one was deleted.", "2026-12-02T12:00:00+00:00", deleted=True,
          deleted_at="2026-12-02T13:00:00+00:00"),
]


def _build(**extra: Any) -> Any:
    data = build_workbook(engagement={"name": "Fictional Co FY2025"}, recalculation=_recalculation(),
                          register=_register(), items=[{"kind": "ask", "item_key": "ASK-1", "payload": {}}],
                          exported_by="a@example.test", **extra)
    return load_workbook(io.BytesIO(data))


def _cells(sheet: Any) -> list[list[Any]]:
    return [[(c.value, c.number_format, c.hyperlink.location if c.hyperlink else None) for c in row]
            for row in sheet.iter_rows()]


def test_every_cell_of_every_existing_sheet_is_identical_with_and_without_notes() -> None:
    before, after = _build(), _build(comments=NOTES)
    assert [s.title for s in after.worksheets if s.title != "Notes"] == [s.title for s in before.worksheets]
    assert "Notes" not in before.sheetnames  # without the caller's notes the workbook says what it always did
    for sheet in before.worksheets:
        a, b = _cells(sheet), _cells(after[sheet.title])
        if sheet.title == "Summary":  # the time the workbook was prepared is the one thing that moves between builds
            a = [r for r in a if r[0][0] != "Exported"]
            b = [r for r in b if r[0][0] != "Exported"]
        assert a == b, sheet.title


def test_notes_are_listed_by_place_in_thread_order_with_replies_and_no_deleted_note() -> None:
    sheet = _build(comments=NOTES)["Notes"]
    rows = [[c.value for c in r] for r in sheet.iter_rows(min_row=3)]
    # threads by their first note: calc line (c1 at 12-01 09:30), document (c2), data point, box, methodology
    assert [(r[1], r[2], r[3]) for r in rows] == [
        (1, "Note", "Avery Lane"), (1, "Reply 1", "Sam Ortiz"), (2, "Note", "Avery Lane"), (3, "Note", "Avery Lane"),
        (4, "Note", "Avery Lane"), (5, "Note", "Avery Lane")]
    assert rows[0][6].startswith("[Moved from the examination note]")  # the moved prefix is kept
    assert "deleted" not in " ".join(str(r[6]) for r in rows)
    assert rows[0][4] == "2026-12-01 09:30:00" and rows[2][5] == "2026-12-01 12:15:00" and rows[0][5] is None
    assert rows[0][0] == "Calculation line: Stationary combustion, Natural gas, Harbor plant"
    assert rows[2][0] == "Document: =harbor-bill-b.pdf"
    assert rows[3][0].endswith("facility fac-harbor") and rows[3][0].startswith("Data point review: ")
    assert rows[5][0].startswith("Methodology review, question: ") and rows[5][0] != "Methodology review, question: boundary"


def test_links_point_at_rows_that_exist_and_text_stays_text() -> None:
    book = _build(comments=NOTES)
    sheet = book["Notes"]
    links = [sheet.cell(row=r, column=1).hyperlink for r in range(3, 9)]
    where = [x.location if x else None for x in links]
    # sources: first row of the line is row 3; evidence: doc-2 sits at row 4 (leak-log, bill a, bill b)
    assert where == ["'Sources'!A3", "'Sources'!A3", "'Evidence'!A4", "'Sources'!A3", "'Sources'!A3", None]
    assert book["Evidence"].cell(row=4, column=1).value == "=harbor-bill-b.pdf"
    formula_like = sheet["G5"]
    assert formula_like.value == "=SUM(A1:A2) is not a formula" and formula_like.data_type == "s"


def test_a_request_note_links_to_its_row_on_requests() -> None:
    book = _build(comments=[_note("r1", "request", "ASK-1", "Chase the client.", "2026-12-05T09:00:00+00:00")])
    assert book["Notes"]["A3"].hyperlink.location == "'Requests'!A2"
    assert book["Notes"]["A3"].value == "Request: ASK-1"


def test_no_notes_gives_an_empty_sheet_and_unreadable_notes_say_so() -> None:
    empty = _build(comments=[])["Notes"]
    assert empty.max_row == 2  # the note line and the header only
    broken = _build(comments=None, comments_unavailable=True)["Notes"]
    assert broken["A1"].value == NOTES_UNAVAILABLE and broken.max_row == 2


def test_the_notes_sheet_is_protected_like_the_others() -> None:
    assert _build(comments=NOTES)["Notes"].protection.sheet is True


def test_page_and_block_notes_say_their_place_in_plain_words() -> None:
    sheet = _build(comments=[
        _note("p1", "page", "results_summary", "On the page.", "2026-12-05T09:00:00+00:00"),
        _note("b1", "verification_block", "block-2:fuel_use", "On a block.", "2026-12-05T10:00:00+00:00")])["Notes"]
    assert [sheet.cell(row=r, column=1).value for r in (3, 4)] == [
        "Page: Results summary", "Data point review, block: Block 2 fuel use"]
