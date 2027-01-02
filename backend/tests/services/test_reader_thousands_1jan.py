"""A figure stated in thousands of its unit, read through the whole pipeline (invented documents)."""

from pathlib import Path

import openpyxl
import pytest

from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService
from backend.tests.golden_s1.stationary_combustion_golden import _NullRepository

_TITLE = "Quarry Lane boiler house natural gas usage 2025"


def _read(tmp_path: Path, heading: str, note: str | None = None, unit: str | None = None, cost: str | None = None):
    book = openpyxl.Workbook()
    book.active.append([_TITLE])
    if note:
        book.active.append([note])
    extra = [h for h, v in (("Unit", unit), (cost, cost)) if v]
    book.active.append(["Meter", "Start date", "End date", heading, *extra])
    book.active.append(["M-7", "01/01/2025", "01/31/2025", 1250, *[v for v in (unit, 41 if cost else None) if v]])
    path = tmp_path / "gas.xlsx"
    book.save(path)
    result = PipelineOrchestrationService(pipeline_repository=_NullRepository()).process_local_document(
        local_file_path=str(path), engagement_id="e", evidence_id="ev", document_id="d", processing_run_id="r",
        persist_run=False, canonical_type_id_override="CT-S1-FUELQTY")
    return [(i["normalized_value"], "unit_ambiguous" in (i.get("validation_flags") or []))
            for i in (result.get("extraction_result") or {}).get("items") or []
            if i["field_name"] == "activity_quantity" and i["normalized_value"] is not None]


@pytest.mark.parametrize("heading", ["Usage (thousand therms)", "Usage (thousands of therms)", "Usage (k therms)"])
def test_thousand_therms_in_the_heading_is_multiplied(tmp_path: Path, heading: str) -> None:
    assert _read(tmp_path, heading) == [(125000, False)]


@pytest.mark.parametrize("heading", ["Usage ('000 therms)", "Usage (000s therms)", "Usage therms (000)"])
def test_other_spellings_never_give_the_printed_figure_or_a_zero(tmp_path: Path, heading: str) -> None:
    assert _read(tmp_path, heading) in ([], [(125000, False)])


@pytest.mark.parametrize("heading", ["Usage (MCF, thousand cubic feet)", "Usage (MMBtu, million Btu)"])
def test_the_units_own_thousand_is_not_applied_again(tmp_path: Path, heading: str) -> None:
    assert _read(tmp_path, heading) == [(1250, False)]


def test_a_cost_in_thousands_does_not_scale_the_usage(tmp_path: Path) -> None:
    assert _read(tmp_path, "Usage (therms)", cost="Cost ($000)") in ([], [(125, False)])
    assert _read(tmp_path, "Usage (therms)", note="Costs are shown in thousands of dollars") == [(125, False)]


def test_a_note_about_thousands_waits_for_a_person(tmp_path: Path) -> None:
    assert _read(tmp_path, "Usage (therms)", note="All figures in thousands") == [(125, True)]
    assert _read(tmp_path, "Usage (therms)", note="All usage in thousands of therms") == [(125000, True)]
