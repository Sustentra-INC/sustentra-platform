"""Ask Sustentra's check of one statement: its fields against the cited record's fields. No database and no AI call."""

from __future__ import annotations

from decimal import Decimal

import pytest

from backend.app.services import ask_check, ask_claims, ask_records, ask_rules
from backend.app.services.ask_records import Asked, DocState, Gap, Listed, Records, Value, months_between

A, B, STATED = "doc:A", "doc:B", "doc:S"
GAS = frozenset({("fuel", "natural gas")})


def _bill(name: str, amount: int, month: str, site: str, accepted: bool) -> DocState:
    return DocState(name, (Value(Decimal(amount), "therm", accepted, accepted, frozenset({month}), site),), (accepted,), tags=GAS,
                    sites=frozenset({site}), by_client=False)


RECORDS = Records(
    documents={A: _bill("kent-gas-jan.pdf", 4120, "2025-01", "Kent Cannery", True),
               B: _bill("tacoma-gas-jul.pdf", 1873, "2025-07", "Tacoma Works", False)},
    requests={"req:1": Asked(1, frozenset({"awaiting_client"}), "July gas bill", "Please send July."),
              "req:2": Asked(2, frozenset({"closed"}), "Meter photo", replies=1)},
    exclusions={"meth:x": ("accepted", "Reno Depot (leased)")}, gaps=(Gap("calc:check:g", "Kent Cannery", GAS, frozenset({"2025-03"})),),
    sites=("Kent Cannery", "Tacoma Works"), months=months_between("2025-01", "2025-12"))
ROWS = {
    A: [{"ref": A, "file_name": "kent-gas-jan.pdf", "facility": "Kent Cannery", "quantity": 4120, "unit": "therms", "site": "Kent Cannery",
         "fuel": "Natural gas", "period_start": "2025-01-01", "period_end": "2025-01-31"}],
    B: [{"ref": B, "file_name": "tacoma-gas-jul.pdf", "facility": "Tacoma Works", "quantity": 1873, "unit": "therms", "site": "Tacoma Works",
         "fuel": "Natural gas", "period_start": "2025-07-01", "period_end": "2025-07-31"}],
    "calc:list:1": [{"ref": "calc:list:1", "count": 1, "out_of": 2}],
    "calc:scope1_total": [{"ref": "calc:scope1_total", "data_point": "Total Scope 1", "scope": "s1", "reported": 502, "recalculated": 437,
                           "unit": "t CO2e", "difference_pct": 14.9, "status": "exceeds_tolerance"}]}
SOURCES = ask_check.Sources(RECORDS, ask_claims.facts_of(list(ROWS.values())), ROWS, {
    "calc:list:1": Listed("documents", 1, 2, (B,)), "calc:list:2": Listed("requests", 1, 1, ("req:1",)),
    "calc:list:3": Listed("documents", 2, 2, (A, B))})
TOTAL = "calc:scope1_total"


def rules(text: str, *refs: str, drafted: bool = False) -> list[str]:
    return [p.rule for p in ask_rules.check(text, list(refs), SOURCES, drafted=drafted)[0]]


@pytest.mark.parametrize(("text", "refs"), [
    ("Kent Cannery used 4,120 therms in January 2025.", [A]),
    ("The January bill for Kent Cannery shows about 4,100 therms.", [A]),
    ("It runs from 01/01/25 to January 31, 2025.", [A]),
    ("kent-gas-jan.pdf is accepted, and tacoma-gas-jul.pdf is not accepted yet.", [A, B]),
    ("Kent Cannery used 4,120 therms and Tacoma Works used 1,873.", [A, B]),
    ("The company reports 502 t CO2e for Scope 1; recalculated it is 437 t CO2e.", [TOTAL]),
    ("Scope 1 is outside the tolerance: it differs by 14.9%.", [TOTAL]),
    ("One of 2 documents is waiting for review.", ["calc:list:1"]),
    ("tacoma-gas-jul.pdf is the only bill waiting for review.", [B, "calc:list:1"]),
    ("Request 1 is open and the client has not replied.", ["req:1"]),
    ("Reno Depot is excluded.", ["meth:x"]),
    ("Once it is accepted, it will be counted in the totals.", [B]),
    ("May I draft a request for the March bill?", []),
])
def test_a_statement_its_records_agree_with_passes(text: str, refs: list[str]) -> None:
    assert rules(text, *refs) == []


@pytest.mark.parametrize(("text", "refs", "rule"), [
    ("Kent Cannery used 4,210 therms in January 2025.", [A], "figure_not_in_source"),
    ("Kent Cannery used 4,120 MMBtu in January 2025.", [A], "figure_not_in_source"),
    ("Kent Cannery used about 5,000 therms.", [A], "figure_not_in_source"),
    ("Kent Cannery used 4,120 therms in February 2025.", [A], "date_not_in_source"),
    ("The bill ends on 01/30/25.", [A], "date_not_in_source"),
    ("Tacoma Works used 4,120 therms.", [A], "facility_not_in_source"),
    ("Kent Cannery used 1,873 therms and Tacoma Works used 4,120.", [A, B], "figure_of_something_else"),
    ("The company reports 437 t CO2e for Scope 1.", [TOTAL], "figure_of_something_else"),
    ("Scope 2 is 437 t CO2e.", [TOTAL], "figure_of_something_else"),
    ("tacoma-gas-jul.pdf has 4,120 therms.", [A], "file_not_cited"),
    ("The figure is in seattle-gas.pdf.", [A], "unknown_file"),
    ("It was read by Priya Lindqvist.", [A], "unknown_name"),
    ("Two documents are waiting for review.", [B], "count_not_in_source"),
    ("tacoma-gas-jul.pdf is accepted.", [B], "state_differs"),
    ("kent-gas-jan.pdf is not accepted.", [A], "state_differs"),
    ("Both bills are accepted.", [A, B], "state_differs"),
    ("Scope 1 is within tolerance.", [TOTAL], "state_differs"),
    ("Request 1 is closed.", ["req:1"], "state_differs"),
    ("The client has replied to request 1.", ["req:1"], "state_differs"),
    ("Reno Depot is included in the inventory.", ["meth:x"], "state_differs"),
    ("All the bills are waiting for review.", [B, "calc:list:1"], "amount_not_listed"),
    ("This is the only request.", ["req:2"], "amount_not_listed"),
    ("No documents are held.", ["calc:list:3"], "amount_not_listed"),
])
def test_a_statement_its_records_contradict_is_refused_by_name(text: str, refs: list[str], rule: str) -> None:
    assert rule in rules(text, *refs)


def test_a_right_figure_whose_source_was_left_out_gets_it() -> None:
    problems, added = ask_rules.check("Kent Cannery used 4,120 therms in January 2025, and Tacoma Works used 1,873 therms in July 2025.",
                                      [A, "eng:setup"], SOURCES)
    assert added == [B] and [p.rule for p in problems if p.rule.startswith("figure")] == []


def test_a_draft_may_ask_for_any_month_and_states_no_figure_of_its_own() -> None:
    assert rules("Please send the Kent Cannery gas bill for March 2025.", drafted=True) == []
    assert rules("Please confirm the 9,999 therms.", drafted=True) == ["figure_not_in_source"]


@pytest.mark.parametrize(("written", "fits"), [("437", True), ("437.2", False), ("437.18", False), ("437.0", False), ("438", False),
                                               ("437.19", False), ("440", False), ("0", False)])
def test_a_figure_shown_rounded_gains_no_decimals_and_is_not_rounded_again(written: str, fits: bool) -> None:
    fact = ask_claims.Fact(Decimal(437), ask_claims.unit_name("t CO2e"), "calc:x", raw=Decimal("437.1812"))
    sources = ask_check.Sources(Records(), [fact], {"calc:x": [{"ref": "calc:x"}]})
    assert (ask_rules.check(f"It is {written} t CO2e.", ["calc:x"], sources)[0] == []) is fits


@pytest.mark.parametrize(("what", "asked", "count", "out_of", "so"), [
    ("documents", {}, 2, 2, "all"), ("documents", {"state": "not_accepted"}, 1, 2, "the only one"), ("documents", {"state": "set_aside"}, 0, 2, "none"),
    ("documents", {"facility": "kent cannery", "state": "accepted"}, 1, 1, "all"), ("documents", {"month": "2025-06..2025-08"}, 1, 1, "all"),
    ("requests", {"state": "open"}, 1, 2, "the only one"), ("missing_months", {}, 1, 1, "all"), ("facilities", {}, 2, 2, "all"),
    ("exclusions", {"state": "not_accepted"}, 0, 1, "none"),
])
def test_the_server_counts_the_whole_list(what: str, asked: dict[str, str], count: int, out_of: int, so: str) -> None:
    got = ask_records.listing(RECORDS, what, **asked)
    assert not isinstance(got, str)
    shown, listed = got
    assert (shown["count"], shown["out_of"], shown["so"], len(shown["members"])) == (count, out_of, so, count)
    assert (listed.count, listed.out_of) == (count, out_of)


@pytest.mark.parametrize(("what", "asked"), [("meters", {}), ("documents", {"state": "lovely"}), ("documents", {"facility": "Reno"}),
                                             ("documents", {"month": "soon"})])
def test_a_list_that_cannot_be_made_says_why(what: str, asked: dict[str, str]) -> None:
    assert isinstance(ask_records.listing(RECORDS, what, **asked), str)


def test_a_document_of_unknown_facility_is_said_and_not_guessed() -> None:
    records = Records(documents={**RECORDS.documents, "doc:C": DocState("scan.pdf")}, sites=RECORDS.sites)
    got = ask_records.listing(records, "documents", facility="Kent Cannery")
    assert not isinstance(got, str) and got[0]["facility_fuel_or_month_not_known_for"] == 1 and got[1].count == 1
