"""A line's activity total comes from the same tab and table as its records, and a total accepted from somewhere the
workbook no longer supports stops counting. Invented company and figures."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services.company_column import column, company_side, rules
from backend.app.services.company_column import values as cv
from backend.app.services.company_column.values import Found, LineLocated
from backend.tests.services.company_column.test_company_column_ai import FakeClient, FakeLedger, settings
from backend.tests.services.company_column.test_company_column_rules import grid_of

KEY = "s1:stationary:diesel:company"
LINE = rules.LineRef(KEY, "company", ("Company-wide",), "Distillate Fuel Oil No. 2", "gal")
HEAD: list[object] = ["Facility", "Fuel", "Period", "Gallons"]
MONTHS: list[list[object]] = [HEAD, ["Company-wide", "Diesel", "Jan 2025", 120], ["Company-wide", "Diesel", "Feb 2025", 90]]
TOTALS: list[list[object]] = [["Facility", "Fuel", "Gallons"], ["Company-wide", "Diesel total", 505]]
UNDER: list[object] = ["Company-wide", "Diesel total", None, 210]


def read(book: dict[str, list[list[object]]]) -> LineLocated:
    return rules.locate(grid_of(book), [LINE], 2025).line(KEY)


def place(found: LineLocated, value_id: str) -> tuple[str, str] | None:
    item = found.found.get(value_id)
    return (item.sheet, item.cell) if item else None


def test_a_total_on_another_tab_than_the_records_is_not_offered() -> None:
    found = read({"Generators": MONTHS, "Overview": TOTALS})
    assert place(found, "activity.record.1") == ("Generators", "D2")
    assert "activity.total" not in found.found


def test_a_total_in_another_table_of_the_same_tab_is_not_offered() -> None:
    other: list[list[object]] = [[], [], [*TOTALS[0], "Note"], [*TOTALS[1], "all"]]
    found = read({"Generators": [*MONTHS, *other]})
    assert "activity.record.1" in found.found and "activity.total" not in found.found


def test_the_total_under_the_records_is_offered() -> None:
    found = read({"Generators": [*MONTHS, UNDER]})
    assert place(found, "activity.total") == ("Generators", "D4")


@pytest.mark.parametrize("figure", [505, 210], ids=["another figure", "what the records add up to"])
def test_a_years_table_over_the_log_is_offered_only_when_the_records_add_up_to_it(figure: int) -> None:
    found = read({"Log": MONTHS, "Year": [TOTALS[0], ["Company-wide", "Diesel total", figure]]})
    assert ("activity.total" in found.found) is (figure == 210)


def test_the_ais_records_hold_the_total_to_their_tab() -> None:
    """The rules find a total on one tab, the AI the record on another: the total is not the record's."""

    book: dict[str, list[list[object]]] = {
        "Burn notes": [list[object](["The boiler house used this much diesel in January 2025"]), ["Gallons used", 120]],
        "Overview": [TOTALS[0], ["Company-wide", "Diesel total", 505]]}
    from backend.app.services.company_column import locate
    from backend.app.services.company_column.ai import AiLocator

    client = FakeClient([{"line": KEY, "value_id": "activity.record.1", "sheet": "Burn notes", "cell": "B2", "value": "120"}])
    ai = AiLocator(settings=settings(), client_factory=lambda s: client, ledger=FakeLedger())  # type: ignore[arg-type, return-value]
    found = locate.locate(grid_of(book), [LINE], ai=ai, org_id="11111111-1111-1111-1111-111111111111",
                          document_id="WB").line(KEY)
    assert "activity.record.1" in found.found and "activity.total" not in found.found


def stored(found: LineLocated, reader: int | None = column.READER) -> dict[str, Any]:
    out = column.located_record(found, document_id="WB", file_name="a.xlsx", at="t", by={}, ai="off", read_in_part=False,
                                level=cv.LINE)
    if reader is None:
        del out["reader"]
    else:
        out["reader"] = reader
    return out


def test_what_the_ai_had_on_another_tab_holds_the_total_of_a_new_read() -> None:
    before = stored(LineLocated({"activity.record.1": Found("activity.record.1", 120.0, "gal", "Burn notes", "B2", "120",
                                                            "ai", "x")}))
    new = stored(LineLocated({"activity.total": cell("Overview", "B2", 505.0)}))
    again = column.with_ai_answers(new, before)
    assert "activity.total" not in again["found"] and "activity.total" in again["not_found"]


def cell(sheet: str, ref: str, value: float, value_id: str = "activity.total", unit: str | None = "gal",
         origin: str = "rules") -> Found:
    return Found(value_id, value, unit, sheet, ref, str(value), origin, "x")


FLEET = cell("Vehicles", "B6", 505.0, unit=None)
RIGHT = cell("Generators", "B5", 210.0)


def located_event(found: dict[str, Found], seq: int = 1, reader: int | None = column.READER) -> dict[str, Any]:
    return {"target": "company", "line_key": KEY, "target_id": "located", "seq": seq,
            "record": stored(LineLocated(found), reader)}


def move(value_id: str = "activity.total", status: str = "accepted", was: Found = FLEET, value: float | None = None,
         link: Found | None = None, unit: str | None = None) -> dict[str, Any]:
    """A reviewer's move on a company value, with the suggestion it was made on, as the decide route stores it."""

    suggestion = was.suggestion("WB", "a.xlsx", "t")
    linked = link or (was if value is None else None)
    decision: dict[str, Any] = {"status": status, "value": was.value if value is None else value, "unit": unit,
                                "at": "t", "by": {"name": "Rita"}}
    decision |= ({"kind": "workbook_cell", "document_id": "WB", "sheet": linked.sheet, "cell": linked.cell}
                 if linked else {"kind": "entered"})
    return {"target": "company", "line_key": KEY, "target_id": value_id, "seq": 1,
            "record": {"suggestion": suggestion, "decision": decision, "history": []}}


def shown(events: list[dict[str, Any]], value_id: str = "activity.total") -> dict[str, Any]:
    state = column.by_line(column.counted(events, {}))[KEY]
    return next(v for v in column.company_values(state, None, None, 0.0, levels=(cv.LINE,)) if v["id"] == value_id)


def counts(events: list[dict[str, Any]]) -> Any:
    state = column.by_line(column.counted(events, {}))[KEY]
    return company_side.workbook_figures(state, ["gal"]).activity


def test_a_total_the_workbook_no_longer_supports_stops_counting() -> None:
    decided = move()
    read = located_event({"activity.total": RIGHT}, seq=2)
    read["record"]["refused"] = ["Vehicles!6"]  # as a read of a vehicles tab stores its rows
    events = [read, decided]
    value = shown(events)
    assert (value["status"], value["value"], value["suggestion"]["value"]) == ("suggested", None, 210.0)
    assert counts(events) is None
    assert decided["record"]["decision"]["value"] == 505.0  # kept as it was stored
    refused = located_event({}, seq=2)
    refused["record"]["refused"] = ["Vehicles!6"]
    assert shown([refused, decided])["status"] == "not_found" and counts([refused, decided]) is None
    unsure = [located_event({}, seq=2), decided]  # the new read says nothing of it: it stays
    assert shown(unsure)["status"] == "accepted"


@pytest.mark.parametrize("value_id", ["total", "sum_co2e"])
def test_the_same_for_the_companys_emissions_total(value_id: str) -> None:
    was = cell("Vehicles", "L6", 5.1, value_id, "t CO2e")
    read = located_event({value_id: cell("Generators", "L5", 2.9, value_id, "t CO2e")}, seq=2)
    read["record"]["refused"] = ["Vehicles!6"]
    events = [read, move(value_id, was=was)]
    assert shown(events, value_id)["status"] == "suggested"


def test_what_still_counts() -> None:
    now = located_event({"activity.total": RIGHT}, seq=2)
    typed = move(status="edited", value=215.0, unit="gal")  # the reviewer's own figure
    picked = move(status="edited", value=505.0, link=cell("Vehicles", "B7", 505.0), unit="gal")  # a cell they picked
    still = move(was=cell("Generators", "B5", 210.0))
    over = move(status="edited", value=505.0, unit="gal")  # typed, the same figure as the suggestion
    for decided, value in ((typed, 215.0), (picked, 505.0), (still, 210.0), (over, 505.0)):
        assert counts([now, decided]) == {"quantity": value, "unit": "gal"}
    # the same figure, now read in another cell
    assert shown([now, move(was=cell("Summary", "C3", 210.0))])["status"] == "accepted"
    # not read again yet, and a later read of another workbook: nothing is known against it
    assert shown([located_event({"activity.total": FLEET}, reader=None), move()])["status"] == "accepted"
    other = located_event({"activity.total": RIGHT}, seq=2)
    other["record"]["document_id"] = "WB-2"
    assert shown([other, move()])["status"] == "accepted"
    # the AI's answer that a later read without it does not repeat, with no records elsewhere
    assert shown([located_event({}, seq=2), move(was=cell("Generators", "B5", 210.0, origin="ai"))])["status"] == "accepted"
    records = {"activity.record.1": cell("Generators", "B2", 120.0, "activity.record.1")}
    assert shown([located_event(records, seq=2), move(was=cell("Vehicles", "B6", 505.0, origin="ai"))])["status"] == "accepted"
