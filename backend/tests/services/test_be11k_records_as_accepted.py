"""BE-11k: Step 1 shows exactly what the user accepted, a negative record counts with its sign (operator "−"), and only
an accepted value counts. Since 9 Dec 2026 a record counts only for the days of its service period inside the
reporting period: a bill across the boundary counts its share, one wholly outside counts zero (BE-11k had counted both
in full). Expected values are worked by hand.

Natural gas, Kansas City Plant, 2025 GHG Emission Factors Hub, Table 1 (AR5): 53.06 kg CO2, 1 g CH4 and 0.1 g N2O per MMBtu."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import jsonschema
import pytest

from backend.app.services import calc_line_review as review
from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.app.services.review_field import ReviewInvalid
from backend.tests.services.calc_trace.recalc_scenarios import run
from backend.tests.services.calc_trace.test_calc_trace_decisions import block, event, line_of
from backend.tests.services.test_calculation_lines import GAS_KC, GAS_STL, KC, STL
from backend.tests.services.test_calculation_lines import _gas as _gas_record
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _own
from backend.tests.services.test_recalculation_lines import _by_key, _run

SCHEMA = json.loads((Path(__file__).parents[3] / "contracts" / "calculation_trace.schema.json").read_text())
CO2_T_PER_MMBTU = 0.05306
CO2E_T_PER_MMBTU = 0.05306 + 0.001e-3 * 28 + 0.0001e-3 * 265  # CO2 + CH4 x 28 + N2O x 265 = 0.0531145


def _store(*docs: tuple[str, dict]) -> FakeStore:
    store = FakeStore()
    for name, record in docs:
        store.add_document(name, "CT-S1-FUELQTY", [record])
    return store


def _line(store: FakeStore) -> dict:
    return _by_key(_run(store))[GAS_KC]


# --- a bill crossing the reporting period -------------------------------------------------------------------------
def test_a_bill_across_the_period_counts_its_days_inside() -> None:
    """12/22/2024 - 01/10/2025 is 20 days, 10 inside 2025: 1,000 x 10/20 = 500 MMBtu, 26.53 t CO2. (BE-11k had counted
    the 1,000 MMBtu accepted, 53.06 t, between 4 Nov and 9 Dec 2026.)"""

    store = _store(("CROSS", _gas_record(1000, "2024-12-22", "2025-01-10")))
    result = _run(store)
    line = _by_key(result)[GAS_KC]
    (row,) = line["step1"]["rows"]
    assert (row["quantity"], row["counted_quantity"], row["counted_in_base"], row["share_in_period"]) == (
        1000, 500, 500, 0.5)
    assert line["step1"]["total"] == {"quantity": 500, "unit": "MMBtu"}
    assert row["crosses_period"] is True and row["outside_period"] is False
    assert row["period_boundary"]["days_inside"] == 10 and row["period_boundary"]["days_total"] == 20
    assert row["period_boundary"]["counted_fraction"] == 0.5
    assert line["results"]["mass_t"]["CO2"] == pytest.approx(500 * CO2_T_PER_MMBTU, rel=1e-12)
    assert result["categories"]["stationary_combustion"]["total_mass_t"]["CO2"] == pytest.approx(26.53, rel=1e-12)
    assert "crosses_reporting_period" in line["flags"]


def test_a_bill_wholly_outside_the_period_counts_zero_and_is_flagged() -> None:
    store = _store(("OLD", _gas_record(200, "2024-02-01", "2024-02-29")),
                   ("NOW", _gas_record(1000, "2025-01-01", "2025-01-31")))
    line = _line(store)
    old, now = line["step1"]["rows"]
    assert old["quantity"] == 200 and old["counted_quantity"] == 0 and old["share_in_period"] == 0
    assert line["step1"]["total"]["quantity"] == 1000 and old["outside_period"] is True
    assert old["period_boundary"] == {"service_start": "2024-02-01", "service_end": "2024-02-29",
                                      "reporting_start": "2025-01-01", "reporting_end": "2025-12-31",
                                      "days_inside": 0, "days_total": 29, "counted_fraction": 0.0,
                                      "allocation": "pro_rata"}
    assert line["results"]["mass_t"]["CO2"] == pytest.approx(1000 * CO2_T_PER_MMBTU, rel=1e-12)


def test_a_line_with_only_a_bill_outside_the_period_shows_no_figure() -> None:
    result = _run(_store(("OLD", _gas_record(200, "2024-02-01", "2024-02-29"))))
    line = _by_key(result)[GAS_KC]
    assert line["results"] is None and line["step1"]["rows"][0]["counted_quantity"] == 0
    (item,) = _negative_items(result)
    assert "outside the reporting period" in item["message"] and "credits" not in item["message"]


def test_an_outside_bill_is_an_item_that_never_blocks_and_says_it_is_not_counted() -> None:
    store = _store(("OLD", _gas_record(200, "2024-02-01", "2024-02-29")),
                   ("NOW", _gas_record(1000, "2025-01-01", "2025-01-31")))
    result = _run(store)
    line = _by_key(result)[GAS_KC]
    assert "not_counted_outside_reporting_period" in line["flags"] and "outside_reporting_period" not in line["flags"]
    (item,) = result["outside_period_items"]
    assert item["kind"] == "outside_reporting_period" and item["document_id"] == "OLD" and item["counted"] is False
    assert item["period"] == "2024-02-01 to 2024-02-29"
    assert item["reporting_period"] == {"start": "2025-01-01", "end": "2025-12-31"}
    assert "not counted" in item["message"]
    assert result["needs_input"] == [] and result["awaiting_review"] == [] and result["excluded"] == []
    (finding,) = [f for f in result["quality_checks"] if f["check"] == "Q-005"]
    assert finding["trigger"] == "outside_period" and finding["severity"] == "warning"
    assert finding["detail"] == {"days_inside": 0, "days_total": 29, "counted": "not_counted",
                                 "not_counted_reason": "outside_period", "records_outside": 1,
                                 "first_date": "2024-02-01", "last_date": "2024-02-29"}
    assert "not counted" in finding["message"] and "counted in full" not in finding["message"]
    assert result["calculation_lines"] and _run(_store(("NOW", _gas_record(1000)))).get("outside_period_items") == []


def test_steam_and_fugitive_rows_carry_the_operator_of_a_negative_record() -> None:
    from backend.tests.services.test_thermal import _thermal
    from backend.tests.services.test_engagement_recalculation_service import _engagement, _service
    store = FakeStore()
    store.add_document("S1", "CT-S2-THERMAL", [_thermal("steam", 900, "MMBtu")])
    store.add_document("S2", "CT-S2-THERMAL", [_thermal("steam", -100, "MMBtu", start="2025-02-01", end="2025-02-28")])
    response = _service(store).recalculate(_engagement(), _own, None, with_traces=True)
    (line,) = [ln for ln in response["calculation_lines"] if ln.get("steam")]
    assert [(r["quantity"], r["operator"]) for r in line["step1"]["rows"]] == [(900, "+"), (-100, "−")]
    rows = {r["label"]: r for i in line["trace"]["inputs"].values() for r in i.get("rows") or []}
    assert rows["S2.pdf · 2025-02-01"]["operator"] == "−" and "operator" not in rows["S1.pdf · 2025-01-01"]
    jsonschema.validate(line["trace"], SCHEMA)


def test_the_trace_row_carries_the_boundary_dates() -> None:
    line = line_of(run(_store(("CROSS", _gas_record(1000, "2024-12-22", "2025-01-10")))), GAS_KC)
    jsonschema.validate(line["trace"], SCHEMA)
    (row,) = line["trace"]["inputs"]["activity.total"]["rows"]
    assert row["crosses_period"] is True and row["period_boundary"]["reporting_start"] == "2025-01-01"
    assert row["operator"] == "+" and "date_missing" not in row and "outside_period" not in row  # PRO-112: + is shown
    assert row["period"] == "12/22/24 – 01/10/25"
    assert row["recomputed"]["value"] == 500  # the 10 of 20 days inside


def test_bills_inside_the_period_give_the_same_numbers_as_always() -> None:
    """Jan 30,000 + Feb 35,000 MMBtu, all inside 2025: 65,000 x 53.06 / 1000 = 3,448.9 t CO2 (as before BE-11k).
    Their rows carry the usual values of the new keys; the trace rows carry the operator (+, PRO-112) and the period only."""

    store = _store(("JAN", _gas_record(30000, "2025-01-01", "2025-01-31")),
                   ("FEB", _gas_record(35000, "2025-02-01", "2025-02-28")))
    line = line_of(run(store), GAS_KC)
    assert line["results"]["mass_t"]["CO2"] == pytest.approx(65000 * CO2_T_PER_MMBTU, rel=1e-12)
    assert line["results"]["sum_co2e_t"] == pytest.approx(65000 * CO2E_T_PER_MMBTU, rel=1e-12)
    for row in line["step1"]["rows"]:
        assert (row["share_in_period"], row["operator"], row["date_missing"], row["crosses_period"],
                row["outside_period"], row["period_boundary"]) == (1, "+", False, False, False, None)
    assert not {"prorated_to_reporting_period", "crosses_reporting_period"} & set(line["flags"])
    keys = {k for r in line["trace"]["inputs"]["activity.total"]["rows"] for k in r}
    assert keys == {"id", "label", "recomputed", "operator", "period"}


# --- a negative record --------------------------------------------------------------------------------------------
def _credit_store(credit_start: str = "2025-03-01", credit_end: str = "2025-03-31") -> FakeStore:
    return _store(("JAN", _gas_record(30000, "2025-01-01", "2025-01-31")),
                  ("FEB", _gas_record(35000, "2025-02-01", "2025-02-28")),
                  ("CREDIT", _gas_record(-1000, credit_start, credit_end)))


def test_a_negative_credit_counts_with_its_sign() -> None:
    """30,000 + 35,000 - 1,000 = 64,000 MMBtu; CO2 = 64,000 x 53.06 / 1000 = 3,395.84 t."""

    result = run(_credit_store())
    line = line_of(result, GAS_KC)
    assert [(r["quantity"], r["operator"]) for r in line["step1"]["rows"]] == [
        (30000, "+"), (35000, "+"), (-1000, "−")]
    assert line["step1"]["total"] == {"quantity": 64000, "unit": "MMBtu"}
    assert line["results"]["mass_t"]["CO2"] == pytest.approx(3395.84, rel=1e-12)
    assert result["categories"]["stationary_combustion"]["total_mass_t"]["CO2"] == pytest.approx(3395.84, rel=1e-12)
    assert "negative_activity_total" not in line["flags"]
    jsonschema.validate(line["trace"], SCHEMA)
    op = block(line["trace"], "activity")["recomputed"]
    assert [(t["op"], t["operand"]["value"]) for t in op["terms"]] == [(None, 30000), ("+", 35000), ("−", 1000)]
    assert op["result"]["value"] == 64000
    rows = {r["label"]: r for r in line["trace"]["inputs"]["activity.total"]["rows"]}
    assert rows["CREDIT.pdf"]["operator"] == "−" and rows["CREDIT.pdf"]["recomputed"]["value"] == -1000
    assert rows["JAN.pdf"]["operator"] == "+"


def test_a_credit_that_comes_first_is_the_first_term_with_its_sign() -> None:
    """-1,000 (January) + 35,000 (February) = 34,000 MMBtu; CO2 = 34,000 x 53.06 / 1000 = 1,804.04 t."""

    store = _store(("CREDIT", _gas_record(-1000, "2025-01-01", "2025-01-31")),
                   ("FEB", _gas_record(35000, "2025-02-01", "2025-02-28")))
    line = line_of(run(store), GAS_KC)
    op = block(line["trace"], "activity")["recomputed"]
    assert [(t["op"], t["operand"]["value"]) for t in op["terms"]] == [(None, -1000), ("+", 35000)]
    assert line["step1"]["total"]["quantity"] == 34000
    assert line["results"]["mass_t"]["CO2"] == pytest.approx(1804.04, rel=1e-12)


def _negative_items(result: dict) -> list[dict]:
    return [i for i in result["needs_input"] if i["kind"] == "negative_activity_total"]


def test_a_line_that_nets_to_zero_or_below_shows_no_figure_and_never_offsets_another_line() -> None:
    """KC +300 and STL -100 MMBtu of gas. STL has no figure; KC is 300 x 53.06 / 1000 = 15.918 t CO2 (not 200's)."""

    store = _store(("KC", _gas_record(300, "2025-01-01", "2025-01-31")),
                   ("STL", _gas_record(-100, "2025-02-01", "2025-02-28", plant="St Louis Plant")))
    result = _run(store)
    lines = _by_key(result)
    stl = lines[GAS_STL]
    assert stl["results"] is None and stl["flags"] == ["negative_activity_total"] and stl["inputs_incomplete"] is True
    assert [(r["quantity"], r["operator"]) for r in stl["step1"]["rows"]] == [(-100, "−")]  # the credit is visible
    assert stl["step1"]["total"]["quantity"] == -100
    assert lines[GAS_KC]["results"]["mass_t"]["CO2"] == pytest.approx(15.918, rel=1e-12)
    category = result["categories"]["stationary_combustion"]
    assert category["total_mass_t"]["CO2"] == pytest.approx(15.918, rel=1e-12)
    (item,) = _negative_items(result)
    assert item["key"] == GAS_STL and item["category"] == "stationary_combustion"
    assert result["rollup"] is not None


def test_a_fuel_whose_every_line_nets_to_zero_or_below_has_no_category_figure() -> None:
    store = _store(("JAN", _gas_record(500, "2025-01-01", "2025-01-31")),
                   ("CREDIT", _gas_record(-500, "2025-02-01", "2025-02-28")))
    result = _run(store)
    assert [i["key"] for i in _negative_items(result)] == [GAS_KC]
    assert result["categories"]["stationary_combustion"] is None
    line = _by_key(result)[GAS_KC]
    assert line["results"] is None and [r["quantity"] for r in line["step1"]["rows"]] == [500, -500]


def test_a_reviewers_stored_edit_that_brings_a_line_to_zero_or_below_leaves_it_without_a_figure() -> None:
    """JAN 30,000 and FEB 35,000 MMBtu; FEB is stored as edited to -40,000: the line nets to -10,000. A second
    facility keeps its figure, and the API's 409 is untouched (it refuses the edit when it is made)."""

    store = _store(("JAN", _gas_record(30000, "2025-01-01", "2025-01-31")),
                   ("FEB", _gas_record(35000, "2025-02-01", "2025-02-28")),
                   ("STL", _gas_record(200, "2025-01-01", "2025-01-31", plant="St Louis Plant")))
    edit = event(GAS_KC, "input|activity.total/FEB/FEB:1:activity_quantity|recomputed", "edited", -40000, "MMBtu")
    result = run(store, line_decisions=[edit])
    lines = {ln["key"]: ln for ln in result["calculation_lines"]}
    kc = lines[GAS_KC]
    assert kc["results"] is None and "negative_activity_total" in kc["flags"]
    assert lines[GAS_STL]["results"]["mass_t"]["CO2"] == pytest.approx(
        200 * CO2_T_PER_MMBTU, rel=1e-12)
    assert result["categories"]["stationary_combustion"]["total_mass_t"]["CO2"] == pytest.approx(
        200 * CO2_T_PER_MMBTU, rel=1e-12)
    assert [i["key"] for i in _negative_items(result)] == [GAS_KC]


def test_correcting_the_credit_in_a_line_decision_brings_the_figure_back() -> None:
    """JAN 100 and a credit of -300: net -200, no figure. The credit corrected to -30 by a reviewer: net +70 MMBtu,
    CO2 = 70 x 53.06 / 1000 = 3.7142 t, and the open item is gone."""

    store = _store(("JAN", _gas_record(100, "2025-01-01", "2025-01-31")),
                   ("CREDIT", _gas_record(-300, "2025-02-01", "2025-02-28")))
    assert _by_key(_run(store))[GAS_KC]["results"] is None
    edit = event(GAS_KC, "input|activity.total/CREDIT/CREDIT:1:activity_quantity|recomputed", "edited", -30, "MMBtu")
    result = run(store, line_decisions=[edit])
    line = {ln["key"]: ln for ln in result["calculation_lines"]}[GAS_KC]
    assert line["results"] is not None and "negative_activity_total" not in line["flags"]
    assert line["results"]["mass_t"]["CO2"] == pytest.approx(70 * CO2_T_PER_MMBTU, rel=1e-12)
    assert result["categories"]["stationary_combustion"]["total_mass_t"]["CO2"] == pytest.approx(
        70 * CO2_T_PER_MMBTU, rel=1e-12)
    assert _negative_items(result) == []
    assert result["documents_considered"] == 2


def test_documents_on_no_figure_lines_are_still_considered() -> None:
    store = _store(("JAN", _gas_record(100, "2025-01-01", "2025-01-31")),
                   ("CREDIT", _gas_record(-300, "2025-02-01", "2025-02-28")))
    assert _run(store)["documents_considered"] == 2


def test_a_steam_line_at_zero_or_below_never_empties_the_other_lines() -> None:
    """Steam 900 - 1,000 MMBtu (no figure) beside natural gas 300 MMBtu: the gas line keeps 15.918 t CO2."""

    from backend.tests.services.test_thermal import _thermal
    store = FakeStore()
    store.add_document("GAS", "CT-S1-FUELQTY", [_gas_record(300, "2025-01-01", "2025-01-31", plant="Facility C")])
    store.add_document("S1", "CT-S2-THERMAL", [_thermal("steam", 900, "MMBtu")])
    store.add_document("S2", "CT-S2-THERMAL", [_thermal("steam", -1000, "MMBtu", start="2025-02-01", end="2025-02-28")])
    from backend.tests.services.test_engagement_recalculation_service import _engagement, _service
    result = _service(store).recalculate(_engagement(), _own)
    lines = result["calculation_lines"]
    assert not any(i["kind"] == "calculation_lines" for i in result["needs_input"])
    gas = next(ln for ln in lines if ":stationary:" in ln["key"])
    assert gas["results"]["mass_t"]["CO2"] == pytest.approx(15.918, rel=1e-12)
    steam = next(ln for ln in lines if ln["flags"] == ["negative_activity_total"])
    assert steam["results"] is None and [r["quantity"] for r in steam["step1"]["rows"]] == [900, -1000]
    assert _negative_items(result)


def test_electricity_credits_beyond_the_bills_never_break_the_recalculation() -> None:
    """10 + -30 MWh at Kansas City: no figure, no 500. St Louis (20 MWh) still counts."""

    from backend.tests.services.test_calculation_lines import _elec
    store = FakeStore()
    store.add_document("E1", "CT-S2-ELEC", [_elec(10, "Kansas City Plant", "2025-01-01", "2025-01-31")])
    store.add_document("E2", "CT-S2-ELEC", [_elec(-30, "Kansas City Plant", "2025-02-01", "2025-02-28")])
    store.add_document("E3", "CT-S2-ELEC", [_elec(20, "St Louis Plant", "2025-01-01", "2025-01-31")])
    result = _run(store, grid_regions={"Kansas City Plant": "NYUP", "St Louis Plant": "RFCE"})
    (item,) = _negative_items(result)
    assert item["category"] == "purchased_electricity" and "Kansas City Plant" in item["message"]
    location = result["categories"]["purchased_electricity_location_based"]
    assert [ln["key"] for ln in location["lines"]] == ["St Louis Plant"]
    only_credit = FakeStore()
    only_credit.add_document("E2", "CT-S2-ELEC", [_elec(-30, "Kansas City Plant", "2025-02-01", "2025-02-28")])
    alone = _run(only_credit, grid_regions={"Kansas City Plant": "NYUP"})
    assert alone["categories"]["purchased_electricity_location_based"] is None and _negative_items(alone)
    assert alone["categories"]["purchased_electricity_market_based"] is None


def test_steam_credits_beyond_the_bills_show_no_figure_and_a_smaller_net_counts_with_the_sign() -> None:
    from backend.tests.services.test_thermal import _thermal
    from backend.tests.services.test_engagement_recalculation_service import _engagement, _service
    broken = FakeStore()
    broken.add_document("S1", "CT-S2-THERMAL", [_thermal("steam", 900, "MMBtu")])
    broken.add_document("S2", "CT-S2-THERMAL", [_thermal("steam", -1000, "MMBtu", start="2025-02-01", end="2025-02-28")])
    result = _service(broken).recalculate(_engagement(), _own)
    (item,) = _negative_items(result)
    assert item["category"] == "purchased_steam" and "Facility C" in item["message"]
    assert result["categories"].get("purchased_steam_location_based") is None

    net = FakeStore()
    net.add_document("S1", "CT-S2-THERMAL", [_thermal("steam", 900, "MMBtu")])
    net.add_document("S2", "CT-S2-THERMAL", [_thermal("steam", -100, "MMBtu", start="2025-02-01", end="2025-02-28")])
    counted = _service(net).recalculate(_engagement(), _own)
    assert _negative_items(counted) == []
    (entry,) = counted["categories"]["purchased_steam_location_based"]["details"]["inputs"]
    assert entry["quantity"] == 800  # 900 - 100 MMBtu


def test_a_reviewer_may_edit_a_record_to_a_negative_and_the_sum_follows() -> None:
    """FEB edited from +35,000 to -5,000: 30,000 - 5,000 = 25,000 MMBtu; CO2 = 1,326.5 t; CO2e = 25,000 x 0.0531145."""

    store = _store(("JAN", _gas_record(30000, "2025-01-01", "2025-01-31")),
                   ("FEB", _gas_record(35000, "2025-02-01", "2025-02-28")))
    edit = event(GAS_KC, "input|activity.total/FEB/FEB:1:activity_quantity|recomputed", "edited", -5000, "MMBtu")
    line = line_of(run(store, line_decisions=[edit]), GAS_KC)
    assert line["decisions"]["not_applied"] == [] and len(line["decisions"]["applied"]) == 1
    jsonschema.validate(line["trace"], SCHEMA)
    op = block(line["trace"], "activity")["recomputed"]
    assert [(t["op"], t["operand"]["value"]) for t in op["terms"]] == [(None, 30000), ("−", 5000)]
    assert block(line["trace"], "emissions.CO2")["recomputed"]["result"]["value"] == pytest.approx(1326.5, rel=1e-12)
    assert line["trace"]["result"]["recomputed"] == pytest.approx(25000 * CO2E_T_PER_MMBTU, rel=1e-12)
    rows = {r["id"]: r for r in line["trace"]["inputs"]["activity.total"]["rows"]}
    assert rows["FEB/FEB:1:activity_quantity"]["operator"] == "−"


def test_a_decided_record_of_zero_is_not_applied() -> None:
    store = _store(("JAN", _gas_record(30000, "2025-01-01", "2025-01-31")))
    zero = event(GAS_KC, "input|activity.total/JAN/JAN:1:activity_quantity|recomputed", "edited", 0, "MMBtu")
    line = line_of(run(store, line_decisions=[zero]), GAS_KC)
    assert line["decisions"]["applied"] == [] and line["decisions"]["not_applied"][0]["reason"] == "invalid_value"
    assert line["step1"]["total"]["quantity"] == 30000


def _hand_trace() -> dict[str, Any]:
    return {"choices": [], "inputs": {"activity.total": {
        "id": "activity.total", "label": "Activity data", "kind": "evidence_sum",
        "company": None, "recomputed": {"value": 2350.0, "unit": "gal", "status": "accepted"},
        "rows": [{"id": "DOC-1/c1", "label": "Bill", "recomputed": {"value": 2350.0, "unit": "gal",
                                                                     "status": "accepted"}}]}}}


def test_the_review_takes_a_negative_record_but_never_zero_or_a_negative_total() -> None:
    from datetime import UTC, datetime

    from backend.app.services.request_service import Actor
    actor = Actor(user_id="u1", name="Ann Reviewer", login="ann@acme.test")
    now = datetime(2026, 11, 30, 9, 0, tzinfo=UTC)
    trace = _hand_trace()

    def decide(value: Any, input_id: str) -> dict:
        found = review.find_input(trace, input_id)
        assert found is not None
        return review.decide_input(review.new_record("s"), found[0], found[1], "recomputed", "edit", value=value,
                                   unit="gal", reason="Credit note", actor=actor, now=now)

    assert decide(-120, "activity.total/DOC-1/c1")["decision"]["value"] == -120
    with pytest.raises(ReviewInvalid):
        decide(0, "activity.total/DOC-1/c1")
    with pytest.raises(ReviewInvalid):
        decide(-120, "activity.total")  # the total itself stays above 0: a record carries the sign


# --- a bill with no date ------------------------------------------------------------------------------------------
def test_an_undated_accepted_value_counts_and_says_the_date_is_missing() -> None:
    """The user accepted 500 MMBtu on a bill that gives no date: it counts, 500 x 53.06 / 1000 = 26.53 t CO2."""

    undated = {k: v for k, v in _gas_record(500).items() if not k.startswith("service_period")}
    store = _store(("JAN", _gas_record(30000, "2025-01-01", "2025-01-31")), ("NODATE", undated))
    line = _line(store)
    rows = {r["document_id"]: r for r in line["step1"]["rows"]}
    assert rows["NODATE"]["date_missing"] is True and rows["NODATE"]["period_start"] is None
    assert rows["NODATE"]["crosses_period"] is False and rows["NODATE"]["outside_period"] is False
    assert rows["JAN"]["date_missing"] is False
    assert line["step1"]["total"]["quantity"] == 30500
    assert line["results"]["mass_t"]["CO2"] == pytest.approx(30500 * CO2_T_PER_MMBTU, rel=1e-12)
    traced = {r["id"]: r for r in line_of(run(store), GAS_KC)["trace"]["inputs"]["activity.total"]["rows"]}
    assert traced["NODATE/NODATE:1:activity_quantity"]["date_missing"] is True


# --- only what the user accepted counts ---------------------------------------------------------------------------
def _without_review(store: FakeStore, document: str, field: str) -> None:
    store.reviews[document] = [r for r in store.reviews[document] if r["field_name"] != field]


def test_an_unreviewed_quantity_is_not_counted() -> None:
    store = _store(("JAN", _gas_record(30000, "2025-01-01", "2025-01-31")),
                   ("RULES", _gas_record(9999, "2025-02-01", "2025-02-28")))
    _without_review(store, "RULES", "activity_quantity")  # read by the rules, never accepted
    result = _run(store)
    line = _by_key(result)[GAS_KC]
    assert [r["document_id"] for r in line["step1"]["rows"]] == ["JAN"]
    assert line["results"]["mass_t"]["CO2"] == pytest.approx(30000 * CO2_T_PER_MMBTU, rel=1e-12)
    assert [a["document_id"] for a in result["awaiting_review"]] == ["RULES"]


def test_a_rejected_quantity_is_not_counted() -> None:
    store = _store(("JAN", _gas_record(30000, "2025-01-01", "2025-01-31")),
                   ("NO", _gas_record(9999, "2025-02-01", "2025-02-28")))
    for review_row in store.reviews["NO"]:
        if review_row["field_name"] == "activity_quantity":
            review_row.update(decision="rejected", reviewed_value=None, reviewed_unit=None)
    line = _line(store)
    assert line["step1"]["total"]["quantity"] == 30000


def test_a_value_the_ai_read_counts_only_after_the_user_accepts_it() -> None:
    suggested = FakeStore()
    suggested.add_document("AI", "CT-S1-FUELQTY", [_gas_record(7000, "2025-01-01", "2025-01-31")])
    for item in suggested.results["AI"][0]["items"]:
        item["validation_flags"] = ["ai_suggested"]
    kept = copy.deepcopy(suggested.reviews["AI"])
    suggested.reviews["AI"] = []  # nothing accepted yet
    result = _run(suggested)
    assert _by_key(result).get(GAS_KC) is None or _by_key(result)[GAS_KC]["step1"]["rows"] == []
    assert result["categories"]["stationary_combustion"] is None
    suggested.reviews["AI"] = kept  # the user accepts it (accept-all writes the same decisions)
    line = _line(suggested)
    assert line["step1"]["total"]["quantity"] == 7000
    assert line["results"]["mass_t"]["CO2"] == pytest.approx(7000 * CO2_T_PER_MMBTU, rel=1e-12)  # 371.42 t


def test_an_accepted_quantity_whose_unit_nobody_accepted_is_refused() -> None:
    """The quantity is accepted with no unit of its own, and a unit the rules read sits unaccepted beside it."""

    record = {**_gas_record(4000, "2025-01-01", "2025-01-31"), "activity_quantity": (4000, None)}
    store = _store(("NOUNIT", record))
    _without_review(store, "NOUNIT", "activity_unit")
    result = _run(store)
    assert result["categories"]["stationary_combustion"] is None
    assert [(i["kind"], i["document_id"]) for i in result["needs_input"] if i["kind"] == "quantity"] == [
        ("quantity", "NOUNIT")]


@pytest.mark.parametrize("quantity", ["abc", None, "", "12 gallons??"])
def test_a_value_that_is_not_a_number_is_refused(quantity: Any) -> None:
    store = _store(("BAD", {**_gas_record(1, "2025-01-01", "2025-01-31"), "activity_quantity": (quantity, "MMBtu")}))
    result = _run(store)
    assert result["categories"]["stationary_combustion"] is None


def test_a_value_with_no_unit_at_all_is_refused_even_with_nothing_else_wrong() -> None:
    record = {k: v for k, v in _gas_record(4000).items() if k != "activity_unit"}
    record["activity_quantity"] = (4000, None)
    result = _run(_store(("NOUNIT", record)))
    assert result["categories"]["stationary_combustion"] is None
    assert any(i["kind"] == "quantity" for i in result["needs_input"])


# --- BE-14: a locked category stays a stub ------------------------------------------------------------------------
def test_locked_lines_are_untouched_by_records_as_accepted() -> None:
    engagement = {"id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
                  "settings": {"facilities": [KC, STL], "recalculation": {}, "enabledCategories": ["mobile"]}}
    store = _credit_store("2024-12-22", "2025-01-10")  # a credit across the period boundary, too
    response = EngagementRecalculationService(store, store, store).recalculate(engagement, _own, None,
                                                                              with_traces=True)
    stubs = [ln for ln in response["calculation_lines"] if ":stationary:" in ln["key"]]
    assert stubs and all(ln["locked"] is True and ln["results"] is None and "trace" not in ln for ln in stubs)
    text = json.dumps(stubs)
    for name in ("crosses_period", "outside_period", "date_missing", "period_boundary", "operator",
                 "negative_activity_total"):
        assert name not in text


def test_a_line_that_fails_to_build_leaves_its_category_incomplete(monkeypatch: pytest.MonkeyPatch) -> None:
    """Force the gas line to fail: the other lines still build, and stationary never reads calculated or within
    tolerance (the open item has its category, and it is counted before the totals and comparisons are made)."""

    from backend.app.services import recalculation_lines as lines

    real = lines._Builder.assemble

    def flaky(self: Any, bucket: Any, share: float) -> Any:
        if bucket.family == "stationary":
            raise RuntimeError("boom")
        return real(self, bucket, share)

    monkeypatch.setattr(lines._Builder, "assemble", flaky)
    store = _store(("GAS", _gas_record(65000, "2025-01-01", "2025-01-31")))
    store.add_document("E1", "CT-S2-ELEC", [__import__("backend.tests.services.test_calculation_lines",
                                                       fromlist=["_elec"])._elec(10)])
    result = _run(store, reported_lines={GAS_KC: 3448.9}, grid_regions={"Kansas City Plant": "NYUP"})
    (item,) = [i for i in result["needs_input"] if i["kind"] == "calculation_line"]
    assert item["category"] == "stationary_combustion" and item["key"] == GAS_KC
    assert not any(ln["key"] == GAS_KC for ln in result["calculation_lines"])
    assert any(ln["counts_toward"] == "purchased_energy" for ln in result["calculation_lines"])
    total = next(c for c in result["comparisons"] if c["key"] == "stationary_combustion_total")
    assert total["inputs_incomplete"] is True and total["status"] != "within_tolerance"
    assert next(c for c in result["comparisons"] if c["key"] == "scope1_total")["inputs_incomplete"] is True
    stationary = result["rollup"]["categories"]["stationary_combustion"]  # with every share at 100, too
    assert stationary["open_items"] >= 1 and stationary["status"] != "calculated"


def test_a_counted_delivery_dated_outside_the_period_is_in_every_place_a_bill_would_be() -> None:
    """A delivery (one day) accepted but dated outside the period counts zero: the Step 1 row flag, the open item, the
    Q-005 warning and the workpaper's Warnings row, all in the not-counted wording."""

    from backend.app.services.workpaper_export_service import _warning_rows

    store = _store(("DEL", _gas_record(200, "2023-12-14", "2023-12-14")),
                   ("NOW", _gas_record(1000, "2025-01-01", "2025-01-31")))
    result = _run(store)
    line = _by_key(result)[GAS_KC]
    row = next(r for r in line["step1"]["rows"] if r["outside_period"])
    assert row["period_boundary"]["days_inside"] == 0 and line["step1"]["total"]["quantity"] == 1000
    assert line["results"]["mass_t"]["CO2"] == pytest.approx(1000 * CO2_T_PER_MMBTU, rel=1e-12)
    assert [i["document_id"] for i in result["outside_period_items"]] == ["DEL"]
    (finding,) = [f for f in result["quality_checks"] if f["check"] == "Q-005"]
    assert finding["trigger"] == "outside_period" and finding["records"] == ["DEL.pdf"]
    assert "so it is not counted, although it was accepted" in finding["message"]
    names = [r[0] for r in _warning_rows(result)]
    assert "Record is outside the reporting period (not counted)" in names
    assert "Bill is outside the reporting period (counted)" not in names


def _q005(store: FakeStore) -> list[dict]:
    from backend.tests.services.test_engagement_recalculation_service import _engagement, _service

    result = _service(store).recalculate(_engagement(), _own)
    return [f for f in result["quality_checks"] if f["check"] == "Q-005"]


def test_a_refrigerant_disposal_and_a_montreal_gas_outside_the_period_are_worded_by_what_counts() -> None:
    from backend.tests.services.test_engagement_recalculation_service import _refrigerant

    store = FakeStore()
    store.add_document("RET", "CT-S1-REFRSVC",
                       [_refrigerant("R-410A", "2024-05-01", "disposal", recovered=9, capacity=12)])
    (finding,) = _q005(store)
    assert finding["detail"]["counted"] == "not_counted"  # accepted, but nothing counts outside the period
    assert finding["detail"]["not_counted_reason"] == "outside_period"
    assert "not counted, although it was accepted" in finding["message"]

    store = FakeStore()
    store.add_document("R22", "CT-S1-REFRSVC", [_refrigerant("R-22", "2024-05-01", added=10)])
    (finding,) = _q005(store)
    assert finding["detail"]["not_counted_reason"] == "montreal_gas"
    assert "reported outside Scope 1" in finding["message"]
