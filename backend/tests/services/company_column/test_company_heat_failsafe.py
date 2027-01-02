"""A workbook heat content is taken as a higher one only where its own header or row says so, or nothing in the workbook
mentions a lower or net basis; an accepted one is judged in its own workbook. Invented figures."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services.company_column import column, method, rules
from backend.tests.services.company_column.test_company_column_rules import grid_of
from backend.tests.services.company_column.test_company_method import (
    PROPANE, T0, T1, T2, T3, cells, read_at, value_event,
)

KEY = "s1:stationary:diesel:company"
LINE = rules.LineRef(KEY, "company", ("Company-wide",), "Distillate Fuel Oil No. 2", "gal")
ROW: list[object] = ["Company-wide", "Diesel", 100, 0.14]


def book(head: str = "Heat content (MMBtu/gal)", after: tuple[list[object], ...] = (), row_note: str | None = None,
         **tabs: list[list[object]]) -> dict[str, list[list[object]]]:
    heads: list[object] = ["Facility", "Fuel", "Gallons", head, *(["Remark"] if row_note else [])]
    return {"Calc": [heads, [*ROW, *([row_note] if row_note else [])], *after], **tabs}


def heats(rows: dict[str, list[list[object]]], **grid: Any) -> list[str]:
    made = grid_of(rows)
    for name, value in grid.items():
        setattr(made, name, value)
    found = rules.locate(made, [LINE], 2025).line(KEY).found
    return sorted(k for k in found if k.startswith(("hhv.", "lhv.")))


def test_a_plain_heat_content_is_taken_where_nothing_mentions_a_lower_basis() -> None:
    assert heats(book()) == ["hhv.1"]


MENTIONS: dict[str, dict[str, list[list[object]]]] = {
    "beside guidelines": {"Notes": [["Heat contents are lower heating values."], ["IPCC 2006 Guidelines"]]},
    "assumptions with a number": {"Assumptions": [["GWP CH4", 28], ["Heat contents here are lower heating values."]]},
    "reporting year on the tab": {"Notes": [["Reporting year 2025"], ["Heat contents are lower heating values."]]},
    "revision": {"Notes": [["Rev 2.1: heat contents are LHV"]]},
    "net calorific": {"Notes": [["We use net calorific values (IPCC 2006)"]]},
    "row beside figures": {"Inputs": [["Heat contents", "Lower heating value"], ["GWP", 28]]},
    "glossary": {"Glossary": [["LHV", "Lower heating value"]]},
    "cells apart": {"Inputs": [["Heating value basis", "Net"]]},
    "are net": {"Notes": [["Heat contents are net."]]},
    "net basis": {"Notes": [["All values: net basis"]]},
    "low heat": {"Notes": [["Low heat values"]]},
    "not HHV": {"Notes": [["These are not HHV"]]},
    "the tab's name": {"NCV table": [["x", 1]]},
    "another year": {"2023 data": [["NCV", 1]]},
}


@pytest.mark.parametrize("name", MENTIONS)
def test_any_mention_anywhere_takes_a_plain_heat_content_away(name: str) -> None:
    assert "hhv.1" not in heats(book(**MENTIONS[name]))


@pytest.mark.parametrize("given", [book(after=([], ["Values on net basis"])), book(row_note="Net basis"),
                                   book("Low heating value (MMBtu/gal)"), book("HHV/LHV (MMBtu/gal)"),
                                   book("HHV (MMBtu/gal)", row_note="LHV")],
                         ids=["below the table", "row remark", "own header", "both in a header", "row against header"])
def test_a_mention_on_the_table_takes_it_away(given: dict[str, list[list[object]]]) -> None:
    assert "hhv.1" not in heats(given)


@pytest.mark.parametrize("what", [{"unseen": ["Heat contents are LHV"]}, {"partial": True}],
                         ids=["a hidden sheet", "a workbook read in part"])
def test_what_is_not_read_as_cells_counts_too(what: dict[str, Any]) -> None:
    assert "hhv.1" not in heats(book(), **what)


@pytest.mark.parametrize("head", ["HHV (MMBtu/gal)", "High heating value (MMBtu/gal)", "Higher heating value (MMBtu/gal)",
                                  "Gross calorific value (MMBtu/gal)", "Heat content (higher) (MMBtu/gal)"])
def test_a_header_that_says_higher_stands_over_a_mention_elsewhere(head: str) -> None:
    assert heats(book(head, Glossary=[["LHV", "Lower heating value"]])) == ["hhv.1"]


def test_a_row_that_says_higher_stands_over_a_mention_elsewhere() -> None:
    assert heats(book(row_note="HHV", Glossary=[["LHV", "Lower heating value"]])) == ["hhv.1"]


@pytest.mark.parametrize("head", ["Heat content per gross gallon (MMBtu)", "Heat content, gross usage (MMBtu/gal)"])
def test_gross_of_something_else_is_no_higher_basis(head: str) -> None:
    assert "hhv.1" not in heats(book(head, Glossary=[["LHV", "Lower heating value"]]))


def test_a_cell_that_is_gone_is_not_a_higher_one() -> None:
    assert rules.locate(grid_of(book()), [LINE], 2025).lower_at("Calc", "Z99")


# --- an accepted value is judged in its own workbook ---------------------------------------------------------------
def heat(events: list[dict[str, Any]], signed: dict[str, str] | None = None) -> Any:
    found = method.in_force(events, [], signed or {}).get(PROPANE)
    return None if found is None or found.heat is None or not found.heat.accepted else found.heat.value


def old(event: dict[str, Any]) -> dict[str, Any]:
    event["record"].pop("reader")
    return event


def test_accepted_from_a_table_the_new_read_skips() -> None:
    events = [old(read_at(T0)), value_event("hhv.1", "accepted", T1), read_at(T2, cells(hhv=None), seq=2)]
    assert heat(events, {PROPANE: T1}) is None and heat(events) is None


@pytest.mark.parametrize("new_heat", [0.091, 0.0905], ids=["the same", "another"])
def test_accepted_then_another_file_read(new_heat: float) -> None:
    accepted = value_event("hhv.1", "accepted", T1)
    later = read_at(T2, cells(hhv=new_heat), seq=2, document="WB-2")
    assert heat([old(read_at(T0)), accepted, later]) is None  # its own workbook never read by this reader
    assert heat([old(read_at(T0)), accepted, later], {PROPANE: T1}) is None
    assert heat([read_at(T0), accepted, later]) == 0.091  # its own workbook confirms it
    assert heat([read_at(T0), accepted, read_at(T3, cells(hhv=None), seq=3), later]) is None  # no longer listed


def test_a_figure_the_reviewer_typed_is_theirs() -> None:
    typed = value_event("hhv.1", "edited", T1, value=0.095, line=cells(hhv=None))
    assert heat([read_at(T0, cells(hhv=None)), typed]) == 0.095


def test_what_an_unconfirmed_decision_leaves_is_only_offered() -> None:
    events = [old(read_at(T0)), value_event("hhv.1", "accepted", T1), read_at(T2, seq=2, document="WB-2")]
    found = method.in_force(events, [], {})[PROPANE]
    assert found.heat is not None and not found.heat.accepted


def test_a_lower_value_stays_not_accepted_after_a_second_file_is_read() -> None:
    """Open flag 264: WB-1's accepted cell, read again as a lower value, then WB-2 read. Only WB-2's read is current."""

    accepted = value_event("hhv.1", "accepted", T1)
    again = read_at(T2, cells(hhv=None, **{"lhv.1": (0.091, "MMBtu/gal")}), seq=2)
    cell = again["record"]["found"]["lhv.1"]["source"]
    accepted["record"]["decision"].update(sheet=cell["sheet"], cell=cell["cell"])
    second = read_at(T3, cells(hhv=None), seq=3, document="WB-2")
    history = [read_at(T0), accepted, again, second]

    def status(events: list[dict[str, Any]], **more: Any) -> bool:
        return "hhv.1" in column.by_line(column.counted(events, {}, **more))[PROPANE]["decisions"]

    assert not status([accepted, again])  # as before the second file
    assert not status([accepted, second], history=history)
    assert status([accepted, second])  # the current events alone no longer know the cell is a lower one
