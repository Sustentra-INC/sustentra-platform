"""PRO-130 follow-up: a scope that waits for an input says so wherever it is empty, in the response and the workbook.

A calculated Scope 1 (a gas bill) and an accepted electricity bill whose facility has no grid region yet."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from backend.app.services.workpaper_export_service import build_workbook
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _elec, _engagement, _gas, _own, _service

FIXTURE = Path(__file__).parents[3] / "frontend/features/s1/tests/fixtures/recalculationWaitingRegion.json"
SCOPE2_GASES = [f"{scope}_{gas}" for scope in ("scope2", "scope2_market")
                for gas in ("co2", "ch4", "n2o", "hfcs", "pfcs", "sf6", "nf3")]


def _result() -> dict[str, Any]:
    store = FakeStore()
    store.add_document("GAS-1", "CT-S1-FUELQTY", [_gas(1000)])
    store.add_document("BILL-A1", "CT-S2-ELEC", [_elec(700, "Facility A", "Albany, NY")])
    return _service(store).recalculate(
        _engagement(recalculation={"reported": {"scope1_total": 53, "scope2_location_total": 170}}), _own)


def _book(result: dict[str, Any]) -> Any:
    return load_workbook(io.BytesIO(build_workbook(
        engagement={"name": "Fictional Co FY2025"}, recalculation=result, register={"documents": [], "values": []}, items=[],
        exported_by="a@example.test")))


def test_every_gas_of_a_waiting_scope_waits_too() -> None:
    result = _result()
    assert result["rollup"]["nodes"]["scope1_total"]["co2e_t"] > 0
    outputs = {o["key"]: o for o in result["rollup"]["final_outputs"]}
    for key in ("scope2_location_total", "scope2_market_total", *SCOPE2_GASES):
        if key in outputs:
            assert (outputs[key]["status"], outputs[key]["reason"]) == ("no_evidence", "awaiting_inputs"), key
    assert outputs["mobile_combustion_total"]["reason"] == "no_evidence"  # nothing there at all: unchanged


def test_the_workbook_never_says_no_evidence_for_what_waits() -> None:
    book = _book(_result())
    final = {row[1].value: row for row in book["Final outputs"].iter_rows(min_row=2)}
    points = {row[1].value: row for row in book["Data points"].iter_rows(min_row=2)}
    waiting = [label for label in final if label.startswith("Scope 2") or label.startswith("Purchased electricity")]
    waiting += [label for label, row in final.items() if row[10].value == "Evidence waiting on reviewer inputs"]
    assert len(set(waiting)) >= 15
    for label in waiting:
        assert (final[label][9].value, final[label][10].value) == ("Waiting on inputs", "Evidence waiting on reviewer inputs"), label
    said = {label: row[7].value for label, row in points.items()}
    assert next(v for k, v in said.items() if "Scope 2" in k and "ocation" in k) == "Waiting on inputs"
    mobile = next(row for label, row in final.items() if "mobile" in label.lower())
    assert mobile[9].value == "Could not check (no reviewed evidence)"


def test_the_screen_test_reads_the_states_the_server_sends() -> None:
    def states(result: dict[str, Any]) -> dict[str, Any]:
        return {o["key"]: (o["status"], o["reason"], o["recalculated"] is None) for o in result["rollup"]["final_outputs"]}

    assert states(json.loads(FIXTURE.read_text())) == states(_result())
