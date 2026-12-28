"""A certificate statement prints each label with its value on the next line. Invented text."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services.extraction_candidate_service import ExtractionCandidateService
from backend.app.services.extraction_target_service import ExtractionTargetService


def _read(lines: list[str], kind: str = "CT-S2-EAC") -> dict[str, Any]:
    parsed = {"document_id": "DOC-1", "pages": [{"page_number": 1, "text": "\n".join(lines)}], "text_blocks": [],
              "tables": [], "key_value_pairs": [], "source_references": []}
    targets = ExtractionTargetService().get_targets_for_canonical_type(kind)
    return {c["field_name"]: c for c in ExtractionCandidateService().generate_candidates(parsed, targets, "EV-1")}


def test_quantity_and_vintage_under_their_labels() -> None:
    read = _read(["Certificate retirement", "Certificates retired:", "1,250 MWh", "Vintage year", "2023",
                  "Reporting year", "1 January to 31 December 2024"])
    quantity = read["instrument_quantity"]
    assert (quantity["normalized_value"], quantity["unit"]) == (1250, "MWh")
    assert read["instrument_vintage"]["normalized_value"] == "2023"
    # a reporting year is not the period the energy was generated in
    assert read["generation_period_start"]["normalized_value"] is None


@pytest.mark.parametrize("printed", ["March 4, 2024", "4 March 2024", "2024-03-04"])
def test_the_retirement_date(printed: str) -> None:
    read = _read(["Date retired", printed], "CT-S2-COC")
    assert read["retirement_date"]["normalized_value"] == "2024-03-04"


@pytest.mark.parametrize("lines", [
    ["Quantity retired", "about 600 MWh"],
    ["Quantity retired", "600"],                                  # no unit printed
    ["Quantity retired", "600 MWh", "Quantity retired", "40 MWh"],  # two figures: neither
    ["Quantity retired", "300 MWh", "Quantity retired", "300 MWh"],  # two equal lots are not one of 300
    ["Quantity retired to date and certificate count", "600 MWh"],
])
def test_when_in_doubt_nothing_is_read(lines: list[str]) -> None:
    assert _read(lines)["instrument_quantity"]["normalized_value"] is None
