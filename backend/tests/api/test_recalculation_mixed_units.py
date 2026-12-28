"""G2: a line of mixed units or fuels shows a total per calculation, in a fixed order, and keeps what failed visible.

Hand-worked (fictional bills; Hub 2025 Table 1, GWP AR5 28 / 265): natural gas 0.05444 kg CO2, 0.00103 g CH4,
0.0001 g N2O per scf; 53.06 kg CO2, 1 g CH4, 0.1 g N2O per MMBtu. 1,000 ccf = 100,000 scf.
  ccf run:   CO2 5.444 t, CH4 0.000103 t, N2O 0.00001 t
  MMBtu run: 750 MMBtu: CO2 39.795 t, CH4 0.00075 t, N2O 0.000075 t
  line:      CO2 45.239 t, CH4 0.000853 t, N2O 0.000085 t; CO2e = 45.239 + 0.023884 + 0.022525 = 45.285409 t
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.tests.methodology_gate_support import ef_accepted
from backend.app.core.rate_limit import limiter
from backend.app.main import app
from backend.app.services import ef_source
from backend.tests.api.conftest import ORG_A
from backend.tests.api.test_recalculation import wired  # noqa: F401
from backend.tests.services.test_engagement_recalculation_service import FakeStore

RUN = "/v1/engagements/ENG-1/recalculation"
CFR = "epa_40cfr98_subpart_c"
PLANT = {"facility_name": ("Facility A", None), "service_period_start": ("2025-01-01", None),
         "service_period_end": ("2025-12-31", None)}


@pytest.fixture(autouse=True)
def fresh_limit() -> None:
    limiter.reset()


def _bill(fuel: str, quantity: float, unit: str) -> dict:
    return {**PLANT, "fuel_type": (fuel, None), "activity_quantity": (quantity, unit), "activity_unit": (unit, None)}


def _lines(wired: FakeStore, act_as: Any, docs: list[tuple[str, dict]]) -> tuple[dict, dict]:  # noqa: ANN401, F811
    act_as("org_member", ORG_A)
    wired.documents, wired.results, wired.reviews = [], {}, {}
    for name, record in docs:
        wired.add_document(name, "CT-S1-FUELQTY", [record], org_id=str(ORG_A))
    with TestClient(app) as client:
        body = client.get(RUN).json()
        line = next(ln for ln in body["calculation_lines"] if "natural" in str(ln["key"]) or "propane" in str(ln["key"]))
        trace = client.get(f"{RUN}/lines/{line['key']}/trace").json()["trace"]
    return line, {"trace": trace, "body": body}


GAS = [("GAS-CCF", _bill("natural_gas", 1000, "ccf")), ("GAS-MMBTU", _bill("natural_gas", 750, "MMBtu"))]


def test_step1_gives_a_total_per_calculation_in_a_fixed_order(act_as, wired: FakeStore) -> None:  # noqa: ANN001, F811
    forward, _ = _lines(wired, act_as, GAS)
    reverse, _ = _lines(wired, act_as, list(reversed(GAS)))
    for line in (forward, reverse):  # energy first, whatever the upload order
        runs = line["step1"]["runs"]
        assert [(r["run"], r["base_unit"], r["total"]["unit"], r["total"]["quantity"], r["calculated"]) for r in runs] == [
            (1, "MMBtu", "MMBtu", 750.0, True), (2, "scf", "ccf", 1000.0, True)]
        assert line["step1"]["total"] == {"quantity": 750.0, "unit": "MMBtu"}
        assert line["step2"]["from_unit"] == "MMBtu" and "per-MMBtu" in line["method"]["route"]
        rows = {r["document_id"]: (r["run"], r["counted_in_run"]) for r in line["step1"]["rows"]}
        assert rows == {"GAS-MMBTU": (1, 750.0), "GAS-CCF": (2, 1000.0)}
        assert "mixed_units_or_fuels" in line["flags"]
    assert forward["step1"]["runs"] == reverse["step1"]["runs"] and forward["step1"]["total"] == reverse["step1"]["total"]
    assert forward["step2"] == reverse["step2"] and forward["method"] == reverse["method"]


def test_the_emissions_are_the_hand_worked_ones_in_either_order(act_as, wired: FakeStore) -> None:  # noqa: ANN001, F811
    for docs in (GAS, list(reversed(GAS))):
        line, _ = _lines(wired, act_as, docs)
        mass = line["results"]["mass_t"]
        assert mass["CO2"] == pytest.approx(5.444 + 39.795, rel=1e-12)
        assert mass["CH4"] == pytest.approx(0.000103 + 0.00075, rel=1e-12)
        assert mass["N2O"] == pytest.approx(0.00001 + 0.000075, rel=1e-12)
        assert line["results"]["total_co2e_t"] == pytest.approx(45.285409, rel=1e-12)


def test_subpart_c_keeps_the_mixed_flag_blocks_in_the_trace_and_asks_for_the_heat_content_on_the_line(
        act_as, wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: ANN001, F811
    async def methodology(db: Any, engagement_id: Any) -> dict[str, Any]:  # noqa: ANN401
        return ef_accepted(s1=(CFR,))

    monkeypatch.setattr(ef_source, "load_choice", methodology)
    for docs in (GAS, list(reversed(GAS))):
        line, made = _lines(wired, act_as, docs)
        assert "mixed_units_or_fuels" in line["flags"] and "calculation_failed" in line["flags"]
        # the ccf run has no Subpart C factor: no line total, the therm run keeps its own gas rows
        assert line["results"]["total_co2e_t"] is None
        assert sum(r["co2e_t"] for r in line["step3"]["gases"]) == pytest.approx(
            39.795 + 0.00075 * 28 + 0.000075 * 265, rel=1e-12)
        item = next(i for i in made["body"]["needs_input"] if i["kind"] == "ef_source_choice")
        # PRO-132: one part needs a heat content, and the line has a box for it
        assert "enter the fuel's heat content (HHV) on this line to use Eq. 2" in item["message"]
        assert "to their own calculation line" not in item["message"]
        assert made["trace"]["state"] == "partial"
        assert [b["message"] for b in made["trace"]["blocking"]] == ["Natural Gas in ccf: " + item["message"]]


def test_a_failed_run_stays_in_step1_and_the_trace_names_it_in_the_unit_as_printed(
        act_as, wired: FakeStore) -> None:  # noqa: ANN001, F811
    docs = [("P-GAL", _bill("propane", 1000, "gal")), ("P-LB", _bill("propane", 2000, "lb"))]
    for order in (docs, list(reversed(docs))):
        line, made = _lines(wired, act_as, order)
        assert [(r["base_unit"], r["calculated"]) for r in line["step1"]["runs"]] == [("gal", True), ("short_ton", False)]
        assert line["step1"]["runs"][1]["total"] == {"quantity": 2000.0, "unit": "lb"}
        assert "mixed_units_or_fuels" in line["flags"]
        assert [b["message"] for b in made["trace"]["blocking"]] == [
            "Propane in lb could not be calculated and is not in the line's total."]
        assert line["results"]["mass_t"]["CO2"] == pytest.approx(1000 * 5.72 / 1000, rel=1e-12)


KC = [("GAS-CCF1", _bill("natural_gas", 800, "ccf")), ("GAS-CCF2", _bill("natural_gas", 750, "ccf")),
      ("GAS-MMBTU", _bill("natural_gas", 750, "MMBtu"))]


def _step1_boxes(trace: dict) -> dict[str, float]:
    step = next(s for s in trace["steps"] if s["id"] == "activity")
    return {b["id"]: b["recomputed"]["result"]["value"] for b in step["blocks"]}


def test_the_trace_shows_each_calculations_activity_in_boxes_named_by_calculation(
        act_as, wired: FakeStore) -> None:  # noqa: ANN001, F811
    seen = []
    for docs in (KC, list(reversed(KC))):
        _, made = _lines(wired, act_as, docs)
        boxes = _step1_boxes(made["trace"])
        # 750 MMBtu, and 800 + 750 = 1,550 ccf: Step 1 adds up to the line's emissions
        assert boxes == {"activity#natural-gas.MMBtu": 750.0, "activity#natural-gas.scf": 1550.0}
        ids = {b["id"] for s in made["trace"]["steps"] for b in s["blocks"]}
        assert "emissions.CO2#natural-gas.scf" in ids and "emissions.CO2#natural-gas.MMBtu" in ids
        seen.append(ids)
    assert seen[0] == seen[1]  # a note on the ccf calculation's box stays on it, whatever the upload order


def test_a_single_calculation_keeps_its_unsuffixed_box_ids(act_as, wired: FakeStore) -> None:  # noqa: ANN001, F811
    _, made = _lines(wired, act_as, [GAS[1]])
    ids = {b["id"] for s in made["trace"]["steps"] for b in s["blocks"]}
    assert {"activity", "emissions.CO2", "gwp.CO2"} <= ids


def test_notes_on_a_box_that_is_gone_are_returned_as_unplaced_and_come_back(
        act_as, wired: FakeStore) -> None:  # noqa: ANN001, F811
    from datetime import datetime, timezone

    from backend.app.services import comment_service as cs

    stamp = datetime(2026, 12, 5, 9, 30, tzinfo=timezone.utc)

    def shown(docs: list) -> tuple[dict, str]:
        line, made = _lines(wired, act_as, docs)
        key = line["key"]
        counts = {cs.box_key(key, "emissions.CO2"): cs.NoteCount(2, stamp)}  # two notes on the single-run CO2 box
        return cs.with_note_counts(made["trace"], key, counts), key

    single, key = shown([GAS[0]])  # ccf only
    box = cs.box_key(key, "emissions.CO2")
    placed = {b["notes_key"]: b["notes_count"] for s in single["steps"] for b in s["blocks"]}
    assert placed[box] == 2 and single["unplaced_notes"] == []

    mixed, _ = shown(GAS)  # an MMBtu bill makes the line mixed: the box is renamed by calculation
    assert box not in {b["notes_key"] for s in mixed["steps"] for b in s["blocks"]}
    assert mixed["unplaced_notes"] == [{"notes_key": box, "notes_count": 2, "latest_note_at": stamp.isoformat()}]

    back, _ = shown([GAS[0]])  # the MMBtu bill goes: the notes are back on their box
    assert back["unplaced_notes"] == []
    assert {b["notes_key"]: b["notes_count"] for s in back["steps"] for b in s["blocks"]}[box] == 2
