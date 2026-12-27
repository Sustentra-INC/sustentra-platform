"""PRO-121: the company's facility list read from its documents, and the shares each approach allows."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from backend.app.services import consolidation_basis as cb
from backend.app.services import facility_list
from backend.app.services.company_column.grid import Grid


def grid(sheet: str, rows: list[list[str]]) -> Grid:
    out = Grid()
    for r, row in enumerate(rows, start=1):
        for c, text in enumerate(row, start=1):
            if text:
                out.add(sheet, r, c, text)
    return out


def tables(sheet: str, rows: list[list[str]]) -> list[dict[str, Any]]:
    return facility_list.from_grid(grid(sheet, rows), "doc-1", "Inventory.xlsx")


def suggest(rows: list[dict[str, Any]], existing: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return facility_list.suggest([], rows, [], existing or [])


HEADER = ["Facility or site name", "Address", "Account number", "Meter number", "Status", "Ownership %"]


def test_a_workbook_tab_gives_names_addresses_numbers_and_joint_venture_with_the_cell_they_came_from() -> None:
    found = suggest(tables("Sites", [HEADER,
                                     ["Kent Cannery", "12 Dock Rd, Kent WA", "4417-2290-31", "M-88231", "In scope", "100%"],
                                     ["Stockton JV", "9 Port Way, Stockton CA", "", "", "In scope", "50%"]]))
    first, second = found["facilities"]
    assert first["name"] == "Kent Cannery" and first["address"] == "12 Dock Rd, Kent WA"
    assert first["accountNumbers"] == ["4417-2290-31"] and first["meterNumbers"] == ["M-88231"]
    assert "jointVenturePct" not in first and second["jointVenturePct"] == 50.0
    assert first["source"]["source_reference"] == {"sheet_name": "Sites", "cell_or_range": "A2"}
    assert found["excluded"] == []


def test_out_of_scope_facilities_are_not_in_the_list() -> None:
    by_status = suggest(tables("Sites", [HEADER, ["Kent Cannery", "a", "", "", "In scope", ""],
                                         ["Reno Depot", "b", "", "", "Out of scope", ""]]))
    by_section = suggest(tables("Facility list", [["Site name"], ["Kent Cannery"], [""], ["Excluded sites"], ["Reno Depot"]]))
    by_column = suggest(tables("Sites", [["Site", "Address", "In scope?"], ["Kent Cannery", "a", "Yes"],
                                         ["Reno Depot", "b", "No"]]))
    for found in (by_status, by_section, by_column):
        assert [f["name"] for f in found["facilities"]] == ["Kent Cannery"]
        assert [e["name"] for e in found["excluded"]] == ["Reno Depot"]


def test_a_table_with_no_address_is_a_facility_list_only_on_a_sheet_named_as_one() -> None:
    rows = [["Site", "Month", "Therms"], ["Kent Cannery", "Jan", "100"]]
    assert tables("Gas 2025", rows) == []
    assert [r["name"] for r in tables("Sites", rows)] == ["Kent Cannery"]


def test_facility_list_records_are_read_and_a_rejected_name_is_not() -> None:
    def value(text: str, status: str = "unreviewed") -> Any:
        return SimpleNamespace(value=None, extracted=text, status=status, source_reference={"page_number": 2})

    doc = SimpleNamespace(document_id="d1", document={"file_name": "List.pdf"}, canonical_type_id="CT-GHG-FACSRCLIST",
                          records=[SimpleNamespace(fields={"facility_name": value("Kent Cannery"),
                                                           "location": value("Kent, WA")}),
                                   SimpleNamespace(fields={"facility_name": value("Wrong", "rejected")}),
                                   SimpleNamespace(fields={"facility_name": value("Reno Depot"),
                                                           "operating_status": value("Excluded")})])
    found = facility_list.suggest(facility_list.from_records([doc]), [], [], [])
    assert [(f["name"], f["address"]) for f in found["facilities"]] == [("Kent Cannery", "Kent, WA")]
    assert [e["name"] for e in found["excluded"]] == ["Reno Depot"]


def test_an_existing_facility_keeps_its_id_and_the_signature_ignores_reviewer_values() -> None:
    rows = tables("Sites", [HEADER, ["Kent  Cannery", "12 Dock Rd", "", "", "", ""]])
    first = suggest(rows)
    again = suggest(rows, [{"facilityId": "F1", "name": "kent cannery", "gridRegion": "NWPP",
                            "accountNumbers": ["1234567"]}])
    kept = again["facilities"][0]
    assert kept["facilityId"] == "F1" and kept["gridRegion"] == "NWPP" and kept["accountNumbers"] == ["1234567"]
    assert first["signature"] == again["signature"]
    renamed = suggest(rows, [{"facilityId": "F1", "name": "Kent", "listKey": "kent cannery"}])
    assert renamed["facilities"][0]["facilityId"] == "F1"


def test_entity_facilities_are_used_only_when_no_document_lists_any() -> None:
    entities = facility_list.from_entities({"entity:ab": {"suggestion": {
        "value": {"name": "Acme", "facilities": ["Boston Office"], "included": "Yes"}, "quote": "q",
        "document_id": "d", "file_name": "IMP.pdf", "source_reference": None}}})
    assert [f["name"] for f in facility_list.suggest([], [], entities, [])["facilities"]] == ["Boston Office"]
    rows = tables("Sites", [HEADER, ["Kent Cannery", "a", "", "", "", ""]])
    assert [f["name"] for f in facility_list.suggest([], rows, entities, [])["facilities"]] == ["Kent Cannery"]


def share(approach: str, entered: float | None, jv: float | None = None) -> float:
    basis = {"approach": approach, "entities": [], "facility_shares": {"F1": entered}, "facility_jv": {"F1": jv}}
    return cb.resolve(basis, "Kent", "F1").pct


def test_the_shares_each_approach_allows() -> None:
    assert share(cb.OPERATIONAL, 0.0) == 0.0 and share(cb.OPERATIONAL, 50.0, 50.0) == 100.0
    assert share(cb.FINANCIAL, 0.0) == 0.0 and share(cb.FINANCIAL, 50.0, 50.0) == 50.0
    assert share(cb.FINANCIAL, 40.0, 50.0) == 100.0 and share(cb.FINANCIAL, 40.0) == 100.0
    assert share(cb.FINANCIAL, None, 50.0) == 100.0 and share(cb.EQUITY, 37.5) == 37.5


def names(found: dict[str, Any]) -> list[str]:
    return [f["name"] for f in found["facilities"]]


def test_a_facility_is_out_only_when_every_row_naming_it_says_so() -> None:
    one_out = suggest(tables("Sites", [HEADER, ["Kent Cannery", "a", "", "", "", ""],
                                       ["Kent Cannery", "a", "", "", "Out of scope", ""]]))
    wb = grid("Sites", [HEADER, ["Kent Cannery", "a", "", "", "In scope", ""]])
    for r, row in enumerate([HEADER, ["Kent Cannery", "a", "", "", "", ""]], start=1):
        for c, text in enumerate(row, start=1):
            if text:
                wb.add("Excluded sites", r, c, text)
    both = suggest(facility_list.from_grid(wb, "doc-1", "x.xlsx"))
    for found in (one_out, both):
        assert names(found) == ["Kent Cannery"] and found["excluded"] == []


def test_words_inside_a_status_cell_do_not_exclude() -> None:
    for status in ("Excluded Scope 3 sources", "Emergency generator excluded", "Not included in the pilot"):
        found = suggest(tables("Sites", [HEADER, ["Kent Cannery", "a", "", "", status, ""]]))
        assert names(found) == ["Kent Cannery"], status
    for status in ("Out of scope", "Excluded", "not included", "Outside the boundary."):
        assert names(suggest(tables("Sites", [HEADER, ["Kent Cannery", "a", "", "", status, ""]]))) == [], status


def test_a_one_cell_row_is_a_heading_only_outside_a_table_and_about_sites() -> None:
    inside = suggest(tables("Sites", [HEADER, ["Kent Cannery", "a"], ["Excluded sites"], ["Kent Plant", "b"]]))
    other = suggest(tables("Sites", [["Excluded emission sources"], HEADER, ["Kent Cannery", "a"]]))
    note = suggest(tables("Sites", [HEADER, ["Kent Cannery", "a"], [""], ["Fugitive emissions excluded"],
                                    ["Kent Plant", "b"]]))
    assert names(inside) == ["Kent Cannery", "Kent Plant"]
    assert names(other) == ["Kent Cannery"] and names(note) == ["Kent Cannery", "Kent Plant"]


def test_a_sheet_is_an_excluded_sheet_only_when_its_name_names_facilities_or_sites() -> None:
    rows = [HEADER, ["Kent Cannery", "a"]]
    assert names(suggest(tables("Excluded sources", rows))) == ["Kent Cannery"]
    assert names(suggest(tables("Excluded facilities", rows))) == []


def test_matched_ids_are_reserved_before_new_ones_are_made() -> None:
    rows = tables("Sites", [HEADER, ["Kent", "a"], ["Kent Cannery", "b"]])
    found = suggest(rows, [{"facilityId": "facility-kent", "name": "Kent Cannery"}])
    assert [f["facilityId"] for f in found["facilities"]] == ["facility-kent-2", "facility-kent"]


def test_the_list_is_cut_at_what_the_settings_hold_and_says_how_many_are_left() -> None:
    rows = tables("Sites", [HEADER, *[[f"Site {i}", "a"] for i in range(facility_list.MAX_FACILITIES + 3)]])
    found = suggest(rows)
    assert len(found["facilities"]) == facility_list.MAX_FACILITIES and found["omitted"] == 3
