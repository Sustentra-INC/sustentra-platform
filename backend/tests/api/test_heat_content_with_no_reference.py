"""PRO-132, the re-check of 34809197: a unit EPA gives no heat content for (distillate in kg or short tons, EPA's is per
gallon) can take none on a per-MMBtu source: there is nothing to check it against. The box is not offered there, one sent
anyway is refused with nothing saved, and the line and Scope 1 stay empty (300 MMBtu is 22.2609 t, never the total)."""

from __future__ import annotations

import copy

import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.services import ef_source
from backend.tests.api.test_calculation_line_review import BASE, Rows, rows  # noqa: F401 - the fixtures
from backend.tests.api.test_ef_source_choice import CFR, LINES, add_fuel, stationary
from backend.tests.api.test_heat_content_box import OIL, _enter, _id, _served, subpart_c  # noqa: F401
from backend.tests.api.test_recalculation import wired  # noqa: F401 - the fixture
from backend.tests.services.calc_trace.test_calc_trace_decisions import event
from backend.tests.services.test_engagement_recalculation_service import FakeStore


@pytest.mark.parametrize("beside", [False, True], ids=["alone", "beside MMBtu"])
@pytest.mark.parametrize("quantity, unit", [(3, "short_ton"), (2721.55, "kg")])
def test_a_heat_content_that_cannot_be_checked_is_refused(subpart_c: FakeStore, rows: Rows, quantity: float,  # noqa: F811
                                                          unit: str, beside: bool) -> None:
    add_fuel(subpart_c, OIL, quantity, unit, "OIL-T")
    if beside:
        add_fuel(subpart_c, OIL, 300, "MMBtu", "OIL-E")
    with TestClient(app) as client:
        key = stationary(client, "distillate")["key"]
        before = _served(client)
        printed = unit.replace("_", " ")
        line, shown, scope1 = before
        assert scope1 is None and line["results"]["total_co2e_t"] is None
        assert [b["message"] for b in shown["trace"]["blocking"]] == [
            f"{OIL} in {printed}: {NO_FACTOR}, or move the {printed} bills of {OIL} to their own calculation line."
            if beside else f"{NO_FACTOR}."]
        asked = [i["message"] for i in client.get(LINES).json()["needs_input"] if i["kind"] == "ef_source_choice"]
        assert asked and all("heat content" not in m and "short_ton" not in m for m in asked)

        refused = _enter(client, key, 38, "MMBtu/short_ton")
        assert refused.status_code in (404, 409), refused.text
        preview = client.post(f"{LINES}/lines/{key}/preview", json={"changes": [
            {"target": "input", "id": "hhv", "side": "recomputed", "action": "edit", "value": 38,
             "unit": "MMBtu/short_ton", "reason": "supplier's certificate"}]})
        assert preview.status_code == refused.status_code
        assert rows.events == [] and rows.audit == [] and _served(client) == before
        # and no box that can take no value
        assert "hhv" not in shown["trace"]["inputs"]
        assert not [t for s in shown["trace"]["steps"] for b in s["blocks"] for t in (b.get("recomputed") or {"terms": []})["terms"]
                    if t["operand"]["column"] == "hhv"]


@pytest.mark.parametrize("beside", [False, True], ids=["alone", "beside MMBtu"])
def test_one_saved_before_can_be_taken_back_but_not_changed(subpart_c: FakeStore, rows: Rows, beside: bool) -> None:  # noqa: F811
    """It was accepted until now: its box stays, says it is not applied, and Revert empties the line again."""

    add_fuel(subpart_c, OIL, 3, "short_ton", "OIL-T")
    if beside:
        add_fuel(subpart_c, OIL, 300, "MMBtu", "OIL-E")
    with TestClient(app) as client:
        key = stationary(client, "distillate")["key"]
        rows.events.append(event(key, "input|hhv|recomputed", "edited", 38.0, "MMBtu/short_ton"))
        saved = copy.deepcopy(rows.events)
        _, shown, scope1 = _served(client)
        assert scope1 == (pytest.approx(22.2609) if beside else None)  # what it shows today: a deploy moves nothing
        said = [n["message"] for n in shown["decisions"]["not_applied"] if n["id"] == "hhv"]
        assert said == [WHY.format("38")]
        box = next(i for i in shown["trace"]["inputs"] if i.startswith("hhv"))  # names its part beside another
        assert shown["trace"]["inputs"][box]["decidable"]

        refused = client.post(f"{BASE}/{key}/inputs/{_id(client, key, 'hhv')}/recomputed", json={
            "action": "edit", "value": 40, "unit": "MMBtu/short_ton", "reason": "supplier's certificate"})
        assert refused.status_code == 409 and refused.json()["detail"] == WHY.format("40"), refused.text
        assert rows.events == saved
        assert client.post(f"/v1/engagements/ENG-1/calculation-lines/{key}/inputs/{_id(client, key, 'hhv')}/recomputed",
                           json={"action": "revert"}).status_code == 200
        line, shown, scope1 = _served(client)
        assert scope1 is None and line["results"]["total_co2e_t"] is None and "hhv" not in shown["trace"]["inputs"]


# what the line says to do is what can be done: no heat content to enter, and no other source has a factor for it
NO_FACTOR = ("40 CFR Part 98 Subpart C (Tables C-1 and C-2) has no per-short ton factor for Distillate Fuel Oil No. 2: it "
             "publishes per-MMBtu factors only. Enter the quantity as energy (MMBtu)")
WHY = "Not applied: no reference heat content for Distillate Fuel Oil No. 2 per short ton to check {} against."


def test_the_part_a_heat_content_is_offered_for_has_one_to_check_it_against() -> None:
    assert ef_source.heat_run(CFR, [(OIL, "short_ton")], None) is None
    assert ef_source.heat_run(CFR, [(OIL, "short_ton"), (OIL, "MMBtu")], None) is None
    assert ef_source.heat_run(CFR, [(OIL, "gal"), (OIL, "MMBtu")], None) == (OIL, "gal")


def test_no_other_source_has_a_factor_where_none_can_be_entered() -> None:
    """Why that message no longer says to choose another source: true of every fuel and unit it is shown for."""

    seen = 0
    for source in ef_source.SOURCE_IDS:
        for key in ef_source.emission_factor_source(source).stationary_fuel_keys():
            fuel = ef_source.emission_factor_source(source).stationary_fuel_by_key(key)["fuel_type"]
            for unit in ("gal", "scf", "short_ton"):
                if ef_source.no_unit_factor_why(source, fuel, unit) and ef_source.hhv_range(fuel, unit) is None:
                    seen += 1
                    assert not [s for s in ef_source.SOURCE_IDS if ef_source.availability(s, fuel, unit).available]
    assert seen
