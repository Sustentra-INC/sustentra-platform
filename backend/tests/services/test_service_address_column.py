"""B1: a bill with "BILL TO" on the left and "SERVICE ADDRESS" on the right is placed by the right-hand block.

The rules reader used to take the bill-to company ("Halvorsen Cold Storage Inc.") as the facility and read no
service address, so no bill reached its Setup facility."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from backend.app.services import stationary_combustion_extractor as stationary
from backend.app.services.electricity_extractor import CANONICAL_TYPE_ID as ELECTRIC_TYPE, ElectricityExtractor
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.reviewed_evidence import match_facility, match_facility_state, place_on_facility

COMPANY = "Halvorsen Cold Storage Inc."
FACILITIES = [
    {"facilityId": "F1", "name": "Halvorsen Fresno DC", "address": "4410 E Harlan Ave, Fresno, CA 93725"},
    {"facilityId": "F2", "name": "Halvorsen Reno Plant", "address": "900 Sierra Gate Rd, Reno, NV 89502"},
]


def _bill(kind: str, heading: str = "SERVICE ADDRESS", right: list[str] | None = None,
          left: list[str] | None = None) -> dict[str, Any]:
    left = left or [COMPANY, "Attn: Accounts Payable", "4410 E Harlan Ave", "Fresno, CA"]
    right = right if right is not None else ["Halvorsen Fresno DC", "4410 E Harlan Ave", "Fresno, CA"]
    blocks: list[tuple[str, float, float]] = [
        ("Pacific Valley Utilities", 0.1, 0.04), ("BILL TO", 0.065, 0.2), (heading, 0.523, 0.2),
        ("Account number", 0.75, 0.21), ("7702-418830-6", 0.9, 0.21),
        ("Bill date", 0.75, 0.27), ("Feb 04, 2025", 0.9, 0.27),
        ("Service period", 0.75, 0.31), ("Jan 01, 2025 to Jan 31, 2025", 0.9, 0.31)]
    blocks += [(text, 0.065, 0.218 + i * 0.015) for i, text in enumerate(left)]
    blocks += [(text, 0.523, 0.218 + i * 0.015) for i, text in enumerate(right)]
    if kind == "electric":
        blocks += [("ELECTRIC USAGE", 0.065, 0.45), ("Meter No.", 0.075, 0.5), ("Read Dates", 0.193, 0.5),
                   ("kWh Used", 0.729, 0.5), ("Peak kW", 0.857, 0.5), ("SEC-4412907", 0.075, 0.52),
                   ("12/16/2025 - 01/15/2026", 0.193, 0.52), ("52,840", 0.759, 0.52), ("163", 0.898, 0.52)]
    else:
        blocks += [("Meter No.", 0.075, 0.5), ("Natural gas used", 0.4, 0.5), ("Therms", 0.729, 0.5),
                   ("PVG-G44718", 0.075, 0.52), ("Natural gas", 0.4, 0.52), ("1,240", 0.759, 0.52)]
    return {"document_id": "DOC-1", "pages": [], "tables": [], "key_value_pairs": [], "source_references": [],
            "text_blocks": [{"block_id": f"b{i}", "page_number": 1, "text": text, "confidence": None,
                             "bounding_box": {"left": x, "top": top, "width": 0.2, "height": 0.014},
                             "source_reference_id": None} for i, (text, x, top) in enumerate(blocks)]}


def _read(kind: str, parser_output: dict[str, Any]) -> dict[str, Any]:
    extractor, canonical = ((ElectricityExtractor, ELECTRIC_TYPE) if kind == "electric"
                            else (stationary.StationaryCombustionExtractor, stationary.CANONICAL_TYPE_ID))
    targets = ExtractionTargetService().get_targets_for_canonical_type(canonical)
    outcome = extractor().extract(parser_output, targets, "EV-1")
    assert outcome.halt_reason is None, outcome.halt_reason
    return {c["field_name"]: c["normalized_value"] for c in outcome.candidates if c["record_index"] is None}


@pytest.mark.parametrize("kind", ["gas", "electric"])
def test_the_service_address_column_gives_the_facility_and_address_never_the_bill_to(kind: str) -> None:
    read = _read(kind, _bill(kind))
    assert read["facility_name"] == "Halvorsen Fresno DC"
    assert read["service_address"] == "4410 E Harlan Ave, Fresno, CA"


@pytest.mark.parametrize("heading", ["Service location", "Premises", "Service at", "SERVICE ADDRESS:"])
def test_the_other_service_headings_read_the_same_column(heading: str) -> None:
    read = _read("gas", _bill("gas", heading=heading))
    assert read["facility_name"] == "Halvorsen Fresno DC"
    assert read["service_address"] == "4410 E Harlan Ave, Fresno, CA"


def test_a_service_address_block_with_no_name_line_gives_the_address_and_no_facility() -> None:
    read = _read("gas", _bill("gas", right=["4410 E Harlan Ave", "Fresno, CA"]))
    assert read["facility_name"] is None  # the bill-to company is not the site
    assert read["service_address"] == "4410 E Harlan Ave, Fresno, CA"


def test_a_bill_without_a_service_address_block_keeps_the_bill_to_last_resort() -> None:
    read = _read("gas", _bill("gas", heading="REMIT TO", right=["Pacific Valley Utilities", "PO Box 9"]))
    assert read["facility_name"] == COMPANY


def test_the_extracted_pair_places_the_bill_on_its_facility() -> None:
    read = _read("gas", _bill("gas"))
    found = match_facility(read["facility_name"], read["service_address"], FACILITIES, COMPANY)
    assert found is not None
    assert found["facilityId"] == "F1"


def test_the_company_name_as_facility_name_falls_through_to_the_address() -> None:
    found, ambiguous = match_facility_state(COMPANY, "4410 E Harlan Ave", FACILITIES, COMPANY)
    assert (found or {}).get("facilityId") == "F1"
    assert not ambiguous


def test_the_company_name_alone_places_nothing() -> None:
    assert match_facility_state(COMPANY, None, FACILITIES, COMPANY) == (None, False)
    assert match_facility_state("Halvorsen Cold Storage", None, FACILITIES, COMPANY) == (None, False)


def test_a_facility_really_named_like_the_company_still_matches_by_name() -> None:
    single = [{"facilityId": "F9", "name": "Halvorsen Cold Storage Inc.", "address": "1 Main St, Fresno, CA"}]
    found, _ = match_facility_state(COMPANY, None, single, COMPANY)
    assert (found or {}).get("facilityId") == "F9"


# --- review findings: a wrong placement is worse than none -------------------------------------------------------
HQ = ["Halvorsen HQ", "2200 Grand Blvd", "Kansas City, MO"]
FIVE = FACILITIES + [{"facilityId": "F3", "name": "Halvorsen HQ", "address": "2200 Grand Blvd, Kansas City, MO"}]


def _placed(right: list[str], heading: str = "SERVICE ADDRESS", kind: str = "gas") -> tuple[dict[str, Any], str | None]:
    read = _read(kind, _bill(kind, heading=heading, right=right))
    found, _ = match_facility_state(read.get("facility_name"), read.get("service_address"), FIVE, COMPANY)
    return read, (found or {}).get("facilityId")


def test_a_name_after_the_street_and_city_is_never_the_facility() -> None:
    read, placed = _placed(["4410 E Harlan Ave", "Fresno, CA", "Halvorsen Reno Plant"])
    assert read["facility_name"] is None
    assert placed == "F1"  # by address, not on Reno


@pytest.mark.parametrize("heading", ["MAILING ADDRESS", "Mailing address:", "Remit to", "Billing address",
                                     "Previous balance $1,200.00", "ACCOUNT SUMMARY", "Due date: Feb 25"])
def test_a_heading_or_amount_line_after_the_block_is_never_read(heading: str) -> None:
    read, placed = _placed(["4410 E Harlan Ave", "Fresno, CA", heading, *HQ])
    assert read["facility_name"] is None
    assert placed == "F1"


@pytest.mark.parametrize("heading", ["MAILING ADDRESS", "Mailing address:", "Remit to", "Billing address",
                                     "Previous balance $1,200.00", "ACCOUNT SUMMARY"])
def test_a_heading_straight_under_the_service_heading_places_nothing_wrong(heading: str) -> None:
    read, placed = _placed([heading, *HQ])
    assert read.get("facility_name") != heading
    assert read.get("facility_name") != "Halvorsen HQ"
    assert placed != "F3"


def test_a_service_heading_with_its_value_on_the_same_row_is_read_by_the_labelled_path() -> None:
    bill = _bill("gas", heading="Service address:", right=["Mail statement to:", "PO Box 9", "Reno, NV 89501"])
    for block in bill["text_blocks"]:
        if block["text"] == "Service address:":
            block["bounding_box"]["width"] = 0.1
    bill["text_blocks"].append({"block_id": "bx", "page_number": 1, "text": "4410 E Harlan Ave", "confidence": None,
                                "bounding_box": {"left": 0.64, "top": 0.2, "width": 0.1, "height": 0.014},
                                "source_reference_id": None})
    read = _read("gas", bill)
    assert read["facility_name"] != "Mail statement to:"
    assert not str(read.get("facility_name") or "").endswith(":")


def test_a_heading_that_yields_nothing_never_falls_back_to_the_bill_to() -> None:
    read = _read("gas", _bill("gas", right=["Equipment beyond the meter", "is the customers problem"]))
    assert read.get("facility_name") is None


@pytest.mark.parametrize("name", ["Fresno DC, CA", "Halvorsen Fresno, LP"])
def test_a_site_name_that_looks_like_a_city_line_is_not_taken_for_one(name: str) -> None:
    read = _read("gas", _bill("gas", right=[name, "4410 E Harlan Ave", "Fresno, CA"]))
    assert read["facility_name"] == name
    assert read["service_address"] == "4410 E Harlan Ave, Fresno, CA"


def test_a_city_line_needs_a_real_region_code() -> None:
    read = _read("gas", _bill("gas", right=["4410 E Harlan Ave", "Fresno, ZZ", "Halvorsen Reno Plant"]))
    assert read["facility_name"] is None


def test_an_attention_line_in_the_service_block_is_skipped_not_a_block_end() -> None:
    read, placed = _placed(["Attn: Facilities Manager", "Halvorsen Fresno DC", "4410 E Harlan Ave", "Fresno, CA"])
    assert read["facility_name"] == "Halvorsen Fresno DC"
    assert placed == "F1"


# --- a name that matches one facility with an address that points at another is never a silent pick -----------------
def _placement(name: str, address: str | None):  # type: ignore[no-untyped-def]
    record = SimpleNamespace(for_placement=lambda field: {"facility_name": name, "service_address": address}.get(field))
    return place_on_facility(FACILITIES, {}, "D1", record, COMPANY)  # type: ignore[arg-type]


@pytest.mark.parametrize("address", ["4410 E Harlan Ave", "4410 E Harlan Ave, Fresno, CA"])
def test_a_name_and_a_street_that_belong_to_two_facilities_asks_for_a_choice(address: str) -> None:
    placed = _placement("Halvorsen Reno Plant", address)
    assert placed.facility is None and placed.conflict
    assert placed.note == "Facility name matches Halvorsen Reno Plant but the address matches Halvorsen Fresno DC. Choose the facility."
    assert [c["facilityId"] for c in placed.candidates] == ["F2", "F1"]


def test_a_po_box_in_another_facilitys_city_does_not_let_a_name_win_silently() -> None:
    placed = _placement("Halvorsen Reno Plant", "PO Box 77, Fresno, CA 93725")
    assert placed.facility is None and placed.conflict
    assert placed.note == "Facility name matches Halvorsen Reno Plant but the address matches Halvorsen Fresno DC. Choose the facility."


def test_a_po_box_alone_or_in_the_facilitys_own_city_still_places_by_name() -> None:
    assert (_placement("Halvorsen Reno Plant", "PO Box 77").facility or {}).get("facilityId") == "F2"
    assert (_placement("Halvorsen Reno Plant", "PO Box 77, Reno, NV 89501").facility or {}).get("facilityId") == "F2"


def test_a_name_with_its_own_street_is_still_placed() -> None:
    placed = _placement("Halvorsen Reno Plant", "900 Sierra Gate Rd")
    assert (placed.facility or {}).get("facilityId") == "F2" and not placed.conflict


def test_a_name_then_a_po_box_then_another_sites_city_is_not_placed_silently_end_to_end() -> None:
    read = _read("gas", _bill("gas", right=["Halvorsen Reno Plant", "PO Box 77", "Fresno, CA 93725"]))
    assert read["facility_name"] == "Halvorsen Reno Plant"
    assert read["service_address"] == "Fresno, CA 93725"  # the box is dropped, the city is kept as the evidence
    placed = _placement(read["facility_name"], read["service_address"])
    assert placed.facility is None and placed.conflict
