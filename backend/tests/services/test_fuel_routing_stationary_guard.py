"""PR 587 re-review: a document with a stationary signal is never accepted as mobile (fleet) fuel, a diesel blend is
not plain diesel, and a due date is never the date of the fuel."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pytest

from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.mobile_combustion_extractor import (
    biodiesel_blend_fuel,
    MobileCombustionExtractor,
    has_stationary_signal,
)
from backend.app.services.pipeline_orchestration_service import (
    FUELQTY_TYPE_ID,
    MOBFUEL_TYPE_ID,
    PipelineOrchestrationService,
)
from backend.app.services.reviewed_evidence import MOBILE_AUTO
from backend.tests.services.test_stationary_combustion_extractor import _text_output

TOTAL = "TOTAL DUE                                  $"
DOCS = {
    "propane_space_heating_fleet_garage": [
        "CASCADE PROPANE", "DELIVERY TICKET  DATE 12/02/2025",
        "Deliver to: Fleet garage, 9 Depot Rd (propane for space heating)", "Driver: K. Ito  Fuel card on file",
        "Propane                         500 gal      2.0000    1000.00", TOTAL + "1000.00"],
    "tank_fill_office_building_odometer": [
        "ACE PETROLEUM", "TANK FILL TICKET  DATE 03/14/2025", "Location: Main office building, 200 Oak Ave",
        "Truck odometer: ______   Truck no. 7",
        "Diesel                          150 gal      3.6000     540.00", TOTAL + "540.00"],
    "plant_ast_fuel_card_footer": [
        "ACE PETROLEUM", "DELIVERY TICKET  DATE 04/14/2025",
        "Deliver to: Plant 3 aboveground storage tank AST-2, 12 Mill Rd", "Fuel card accepted at all our stations.",
        "Diesel                          900 gal      3.6000    3240.00", TOTAL + "3240.00"],
}


def _low_confidence(parsed: dict[str, Any], leader: str = MOBFUEL_TYPE_ID) -> str | None:
    result = {"status": "low_confidence", "candidate_matches": [{"canonical_type_id": leader, "confidence": 0.41}]}
    return PipelineOrchestrationService._fuel_content_confirmed(result, parsed)


@pytest.mark.parametrize("name", sorted(DOCS))
def test_a_stationary_signal_blocks_mobile_on_the_low_confidence_path(name: str) -> None:
    parsed = _text_output("\n".join(DOCS[name]))
    assert has_stationary_signal(parsed)
    assert _low_confidence(parsed) is None  # the classifier proposed mobile
    tie = {"status": "low_confidence", "candidate_matches": [
        {"canonical_type_id": MOBFUEL_TYPE_ID, "confidence": 0.41},
        {"canonical_type_id": FUELQTY_TYPE_ID, "confidence": 0.41}]}
    assert PipelineOrchestrationService._fuel_content_confirmed(tie, parsed) is None  # a tie on cues


@pytest.mark.parametrize("name", sorted(DOCS))
def test_a_stationary_signal_holds_the_document_through_the_whole_pipeline(name: str, tmp_path: Path) -> None:
    from backend.tools.accuracy.runner import build_service

    logging.disable(logging.CRITICAL)
    try:
        service, org = build_service()
        path = tmp_path / f"{name}.txt"
        path.write_text("\n".join(DOCS[name]))
        out = service.process_local_document(
            local_file_path=str(path), engagement_id="E", evidence_id="ev", document_id="d",
            file_name=path.name, mime_type="text/plain", persist_run=False, org_id=org)
    finally:
        logging.disable(logging.NOTSET)
    run = out["pipeline_run"]
    assert run.get("canonical_type_id") != MOBFUEL_TYPE_ID, run.get("warnings")


@pytest.mark.parametrize("text", [
    "FLEET FACILITY CARD STATEMENT\nFleet facility card 4470\nVehicle fuel\nDiesel 120 gal\nDriver P. Lane  Odometer 51,200",
    "Fleet Fuel Card\nProduct: Diesel\nGallons: 100.0\nDate: 2024-05-01\nVehicle: T-9\nOdometer 55,100",
])
def test_a_card_products_name_or_a_plain_fleet_statement_is_not_a_stationary_signal(text: str) -> None:
    assert not has_stationary_signal(_text_output(text))


@pytest.mark.parametrize("text", ["Propane for space heating", "Plant 3", "AST-2", "above ground storage tank",
                                  "Main office building", "Storage tank 4", "Fuel delivered to the main facility, 9 Depot Rd"])
def test_the_wider_stationary_signals(text: str) -> None:
    assert has_stationary_signal(_text_output(text))


@pytest.mark.parametrize("text", [
    "Unit #\nFacility\nDriver\nTRK-103\nHalvorsen Reno Plant\nGarrett Lindqvist\nDiesel\n129.089",  # a fleet log
    "Truck / trailer SB-2\nTerminal\nWhite City plant\nDriver C. Everhart",  # a supplier's loading point
    "Fuel drawn from the on-site tank for yard equipment.",  # a tank that fuels the fleet's equipment
])
def test_a_loading_point_or_a_fleet_tank_is_not_a_stationary_signal(text: str) -> None:
    assert not has_stationary_signal(_text_output(text))


def test_ordinary_words_that_contain_ast_are_not_signals() -> None:
    assert not has_stationary_signal(_text_output("Last, past or fast fuel stop; Contrast Ltd"))


@pytest.fixture(scope="module")
def targets() -> list[dict]:
    return ExtractionTargetService().get_targets_for_canonical_type("CT-S1-MOBFUEL")


@pytest.mark.parametrize("product, blend", [("B20 Biodiesel", 20), ("Diesel B5", 5), ("B20", 20)])
def test_a_diesel_blend_is_not_plain_diesel(targets: list[dict], product: str, blend: int) -> None:
    text = f"Fleet Fuel Card\nProduct: {product}\nGallons: 100.0\nDate: 2024-05-01\nVehicle: T-9\n"
    outcome = MobileCombustionExtractor().extract(_text_output(text), targets, "EV-1")
    fields = {c["field_name"]: c for c in outcome.candidates}
    assert fields["fuel_type"]["normalized_value"] == f"b{blend}"
    assert fields["biofuel_blend_pct"]["normalized_value"] == blend
    assert fields["fuel_type"]["normalized_value"] not in MOBILE_AUTO
    assert biodiesel_blend_fuel(7.5) == "biodiesel_blend"  # no emission-factor category: the reviewer chooses


@pytest.mark.parametrize("due_line", ["DUE      DATE 04/03/2025", "PAYMENT  DUE      DATE 04/03/2025",
                                      "INVOICE   DATE 04/03/2025"])
def test_a_due_date_in_its_own_cell_is_never_the_period(targets: list[dict], due_line: str) -> None:
    text = f"VALLEY FUEL\n {due_line}\n ULSD #2      500 gal    3.5000  1,750.00"
    outcome = MobileCombustionExtractor().extract(_text_output(text), targets, "EV-1")
    dates = {c["normalized_value"] for c in outcome.candidates if c["field_name"] == "transaction_date"}
    assert dates <= {None}


def test_a_bare_date_after_a_ticket_number_is_still_the_delivery_date(targets: list[dict]) -> None:
    text = "VALLEY FUEL\n TKT 77  DATE 03/04/2025  DUE  DATE 04/03/2025\n ULSD #2      500 gal    3.5000  1,750.00"
    outcome = MobileCombustionExtractor().extract(_text_output(text), targets, "EV-1")
    dates = {c["normalized_value"] for c in outcome.candidates if c["field_name"] == "transaction_date"}
    assert dates == {"2025-03-04"}
