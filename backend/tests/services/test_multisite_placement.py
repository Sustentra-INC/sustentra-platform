"""A facility chosen for a whole document (``POST /documents/{id}/facility``) and the rows' own facilities (#597).

The choice never moves a row of a multi-site document whose own row names another Setup facility: that row is left
unplaced (``row_names``). A single-site document keeps the reviewer's choice on every row, however its rows spell the
site (name or address, two spellings, a total row, a supplier's depot on mobile fuel). The sites are counted by the
Setup facility the rows resolve to, never by distinct strings. The cases are the #597 review's probe.
"""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services.reviewed_evidence import group_reviewed_records, place_on_facility

KENT = {"facilityId": "A", "name": "Kent Cannery", "address": "100 Main St, Kent, WA 98032"}
TACOMA = {"facilityId": "B", "name": "Tacoma Works", "address": "5 Dock Rd, Tacoma, WA 98402"}
FACILITIES = [KENT, TACOMA]
COMPANY = "Halvorsen Seafood"

BOISE = {"facilityId": "F-BOISE", "name": "Halvorsen Boise Depot", "address": "72 Ridgeview Ln, Boise, ID"}
FRESNO = {"facilityId": "F-FRESNO", "name": "Halvorsen Fresno DC", "address": "4410 E Harlan Ave, Fresno, CA"}


def records(rows: list[dict[str, Any]], type_id: str = "CT-S1-FUELQTY") -> list[Any]:
    items = []
    for n, row in enumerate(rows, 1):
        base = {"activity_quantity": "100", "activity_unit": "therms", "fuel_type": "Natural Gas",
                "service_period_start": f"2025-0{n}-01", "service_period_end": f"2025-0{n}-28", **row}
        items += [{"field_name": k, "normalized_value": v, "record_index": n} for k, v in base.items()]
    return group_reviewed_records({"document_id": "D"}, type_id, items, [])


def placed(rows: list[dict[str, Any]], chosen: str | None, facilities: list[dict[str, Any]] = FACILITIES,
           company: str = COMPANY, type_id: str = "CT-S1-FUELQTY") -> list[tuple[str | None, Any]]:
    decisions = {"D": {"facilityId": chosen}} if chosen else {}
    out = []
    for record in records(rows, type_id):
        found = place_on_facility(facilities, decisions, "D", record, company)
        out.append(((found.facility or {}).get("facilityId"), found))
    return out


@pytest.mark.parametrize("rows", [
    pytest.param([{"facility_name": "Kent Cannery"}, {"service_address": "100 Main St, Kent WA 98032"}],
                 id="one site by name and by address"),
    pytest.param([{"facility_name": "Kent Cannery"}, {"facility_name": "KENT CANNERY #2"}], id="one site, two spellings"),
    pytest.param([{"facility_name": "Kent Cannery"}, {}, {}], id="one row names the site, the others nothing"),
    pytest.param([{"facility_name": "Kent Cannery"}, {"facility_name": "Total"}], id="a total row"),
])
def test_a_single_site_document_keeps_the_reviewers_choice_on_every_row(rows: list[dict[str, Any]]) -> None:
    """The reviewer corrected a Kent document to Tacoma Works: every row goes to Tacoma, none is left unplaced."""

    got = placed(rows, "B")
    assert [f for f, _ in got] == ["B"] * len(rows)
    assert all(p.row_names is None and not p.conflict for _, p in got)


@pytest.mark.parametrize("rows", [
    pytest.param([{"facility_name": "Halvorsen Seafood"}, {"facility_name": "Kent Cannery"}], id="the company and the site"),
    pytest.param([{"facility_name": "Kent Cannery"}, {"facility_name": "Total"}], id="a total row"),
])
def test_a_single_site_document_placed_on_its_own_site_stays_there(rows: list[dict[str, Any]]) -> None:
    assert [f for f, _ in placed(rows, "A")] == ["A"] * len(rows)


def test_a_two_site_document_placed_on_one_site_leaves_the_other_sites_row_unplaced() -> None:
    (kent, kent_p), (tacoma, tacoma_p) = placed([{"facility_name": "Kent Cannery"}, {"facility_name": "Tacoma Works"}], "A")
    assert kent == "A" and kent_p.by == "reviewer"
    assert tacoma is None and tacoma_p.conflict and tacoma_p.candidates == ()
    assert tacoma_p.row_names is not None and tacoma_p.row_names["facilityId"] == "B"
    assert tacoma_p.note == ("This row names Tacoma Works, but the whole document was placed on Kent Cannery. Remove the "
                             "document's facility choice, or move this row to Tacoma Works.")


def test_a_two_site_document_with_no_choice_places_each_row_by_its_own_site() -> None:
    got = placed([{"facility_name": "Kent Cannery"}, {"facility_name": "Tacoma Works"}], None)
    assert [f for f, _ in got] == ["A", "B"]


def test_a_two_site_document_counts_sites_by_facility_not_by_spelling() -> None:
    """Kent written by name and by address, Tacoma by name: two sites, so the Tacoma row is still not moved to Kent."""

    got = placed([{"facility_name": "Kent Cannery"}, {"service_address": "100 Main St, Kent WA 98032"},
                  {"facility_name": "Tacoma Works"}], "A")
    assert [f for f, _ in got] == ["A", "A", None]
    assert got[2][1].row_names["facilityId"] == "B"


def test_mobile_fuel_names_a_supplier_depot_that_is_no_site() -> None:
    """Mobile rows count as a site only by a facility's exact full name: "Boise Depot" (a supplier's depot) is not
    "Halvorsen Boise Depot", so the document is single-site and the reviewer's Fresno stands on every row."""

    got = placed([{"facility_name": "Boise Depot"}, {"facility_name": "Shell Station Fresno"}], "F-FRESNO",
                 [BOISE, FRESNO], "Halvorsen Cold Storage Inc.", "CT-S1-MOBFUEL")
    assert [f for f, _ in got] == ["F-FRESNO", "F-FRESNO"]


def test_mobile_fuel_with_two_exact_sites_keeps_the_other_sites_row_off() -> None:
    got = placed([{"facility_name": "Halvorsen Boise Depot"}, {"facility_name": "Halvorsen Fresno DC"}], "F-FRESNO",
                 [BOISE, FRESNO], "Halvorsen Cold Storage Inc.", "CT-S1-MOBFUEL")
    assert [f for f, _ in got] == [None, "F-FRESNO"]
    assert got[0][1].row_names["facilityId"] == "F-BOISE"
