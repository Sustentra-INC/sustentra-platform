"""PRO-142: a run log's Location column names the site, and a certificate statement's label is never its own value."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.app.services.extraction_candidate_service import ExtractionCandidateService
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.parser_service import ParserService
from backend.app.services.stationary_combustion_extractor import StationaryCombustionExtractor


def _facilities(tmp_path: Path, *places: str) -> list[str | None]:
    path = tmp_path / "gen7_2025.csv"
    path.write_text("Date,Generator ID,Location,Run hours,Diesel used (gal)\n" + "".join(
        f"2025-0{i + 1}-03,GEN-7,{place},0.5,{3 + i}\n" for i, place in enumerate(places)), encoding="utf-8")
    parsed = ParserService().parse_document(path, "DOC-1", "RUN-1")
    targets = ExtractionTargetService().get_targets_for_canonical_type("CT-S1-FUELQTY")
    read = StationaryCombustionExtractor().extract(parsed, targets, "EV-1")
    assert [c["normalized_value"] for c in read.candidates if c["field_name"] == "activity_quantity"] == [
        3 + i for i in range(len(places))]
    return [c["raw_value"] for c in read.candidates if c["field_name"] == "facility_name"]


def test_each_run_takes_the_site_in_its_own_location_cell(tmp_path: Path) -> None:
    assert _facilities(tmp_path, "Elm Plant", "Cedar Warehouse") == ["Elm Plant", "Cedar Warehouse"]


@pytest.mark.parametrize("place", [
    "North pad", "Roof", "Building 3 basement", "Boiler plant", "Plant room", "Warehouse", "Behind the depot",
])
def test_a_place_inside_a_site_is_no_facility(tmp_path: Path, place: str) -> None:
    assert _facilities(tmp_path, place, place) == [None, None]


def _certificate(tmp_path: Path, field_id: str, lines: list[str]) -> str | None:
    path = tmp_path / "certificates.txt"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    parsed = ParserService().parse_document(path, "DOC-1", "RUN-1")
    targets = [t for t in ExtractionTargetService().get_targets_for_canonical_type("CT-S2-EAC")
               if t["field_id"] == field_id]
    candidates = ExtractionCandidateService().generate_candidates(parsed, targets, evidence_id="EV-1")
    return candidates[0]["raw_value"]


STATEMENT = ["Certificate retirement statement", "Example Attribute Registry (EXAR)", "Generator", "Sorrel Flats Wind",
             "Generator location", "Example County", "Registry account", "EXAR-ORG-0042"]


def test_the_printed_facility_and_registry_account_are_read(tmp_path: Path) -> None:
    assert _certificate(tmp_path, "generating_facility", STATEMENT) == "Sorrel Flats Wind"
    assert _certificate(tmp_path, "instrument_registry_ref", STATEMENT) == "EXAR-ORG-0042"


def test_with_no_printed_value_the_field_is_left_empty(tmp_path: Path) -> None:
    lines = ["Certificate retirement statement", "Example Attribute Registry (EXAR)", "Generator location", "Example County"]

    assert _certificate(tmp_path, "generating_facility", lines) is None
    assert _certificate(tmp_path, "instrument_registry_ref", lines) is None
