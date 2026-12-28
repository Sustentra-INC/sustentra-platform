"""PRO-112: the stationary panel's Step 1 as Period / Date, Value and Total; a reviewer's + or − on each Step 1 record
(a decision like the others: a reason, who and when, audited, revertible) that the total and everything after it follow;
and the equation in each box as terms and operators (Claire's "Equations (Stationary)" tab). Natural gas at the Kansas
City Plant, 53.06 kg CO2 per MMBtu (2025 Hub, Table 1). Fictional data."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import jsonschema
import pytest

from backend.app.services import calc_line_review as review
from backend.app.services.calc_trace import decisions, panel_shape
from backend.app.services.request_service import Actor
from backend.app.services.review_field import ReviewInvalid
from backend.tests.services.calc_trace.recalc_scenarios import run
from backend.tests.services.calc_trace.test_calc_trace_decisions import block, event, line_of
from backend.tests.services.test_calculation_lines import GAS_KC, GAS_STL
from backend.tests.services.test_calculation_lines import _gas as _gas_record
from backend.tests.services.test_engagement_recalculation_service import FakeStore

SCHEMA = json.loads((Path(__file__).parents[4] / "contracts" / "calculation_trace.schema.json").read_text())
CO2_T_PER_MMBTU = 0.05306
ACTOR = Actor(user_id="u1", name="Ann Reviewer", login="ann@acme.test")
NOW = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)
JAN, FEB = "JAN/JAN:1:activity_quantity", "FEB/FEB:1:activity_quantity"


def operator_stream(row: str) -> str:
    return f"input|activity.total/{row}|operator"


def switch(row: str, sign: str, key: str = GAS_KC) -> dict[str, Any]:
    return event(key, operator_stream(row), "edited", sign)


def store(jan: float = 40000, feb: float = 5000) -> FakeStore:
    out = FakeStore()
    out.add_document("JAN", "CT-S1-FUELQTY", [_gas_record(jan, "2025-01-01", "2025-01-31")])
    out.add_document("FEB", "CT-S1-FUELQTY", [_gas_record(feb, "2025-02-01", "2025-02-01")])
    return out


def rows_of(trace: dict) -> dict[str, dict]:
    return {r["id"]: r for r in trace["inputs"]["activity.total"]["rows"]}


def total_of(response: dict) -> float:
    return line_of(response, GAS_KC)["results"]["total_co2e_t"]


# --- Step 1: Period / Date, Value, Total ----------------------------------------------------------------------------
def test_step1_rows_carry_their_period_date_value_operator_and_the_total() -> None:
    line = line_of(run(store()), GAS_KC)
    trace = line["trace"]
    jsonschema.validate(trace, SCHEMA)
    rows = rows_of(trace)
    assert rows[JAN]["period"] == "01/01/25 – 01/31/25"  # a range: MM/DD/YY – MM/DD/YY
    assert rows[FEB]["period"] == "02/01/25"  # one day: MM/DD/YY
    assert [(r["recomputed"]["value"], r["recomputed"]["unit"], r["operator"]) for r in rows.values()] == [
        (40000, "MMBtu", "+"), (5000, "MMBtu", "+")]
    total = block(trace, "activity")["recomputed"]["result"]
    assert total["value"] == 45000 and total["unit"] == "MMBtu"
    assert trace["inputs"]["activity.total"]["recomputed"]["value"] == 45000


def test_a_record_without_a_date_has_no_period_and_still_counts() -> None:
    out = FakeStore()
    out.add_document("JAN", "CT-S1-FUELQTY", [_gas_record(40000, "2025-01-01", "2025-01-31")])
    out.add_document("NODATE", "CT-S1-FUELQTY", [_gas_record(1000, None, None)])
    row = rows_of(line_of(run(out), GAS_KC)["trace"])["NODATE/NODATE:1:activity_quantity"]
    assert row["date_missing"] is True and "period" not in row and row["recomputed"]["value"] == 1000


def test_the_period_text_is_mm_dd_yy() -> None:
    assert panel_shape.period_text("2025-03-05", "2025-03-05") == "03/05/25"
    assert panel_shape.period_text("2025-03-05", "2025-04-04") == "03/05/25 – 04/04/25"
    assert panel_shape.period_text("2025-03-05", None) == "03/05/25"
    assert panel_shape.period_text("2025-04-04", "2025-03-05") == "03/05/25 – 04/04/25"  # backwards: earlier first
    assert panel_shape.period_text("2025-01-02", "2024-12-30") == "12/30/24 – 01/02/25"
    assert panel_shape.period_text(None, None) is None and panel_shape.period_text("x", "y") is None


# --- the operator of a record -------------------------------------------------------------------------------------------
def test_switching_a_record_to_minus_moves_the_step1_total_the_line_and_the_scope_totals() -> None:
    default = run(store())
    after = run(store(), line_decisions=[switch(FEB, "−")])
    line = line_of(after, GAS_KC)
    trace = line["trace"]
    jsonschema.validate(trace, SCHEMA)
    op = block(trace, "activity")["recomputed"]
    assert [(t["op"], t["operand"]["value"]) for t in op["terms"]] == [(None, 40000), ("−", 5000)]
    assert op["result"]["value"] == 35000
    assert rows_of(trace)[FEB]["operator"] == "−" and rows_of(trace)[JAN]["operator"] == "+"
    assert rows_of(trace)[FEB]["recomputed"]["value"] == 5000  # the accepted value itself is not changed
    assert line["step1"]["total"]["quantity"] == 35000 and line["step2"]["result"]["quantity"] == 35000
    assert line["results"]["mass_t"]["CO2"] == pytest.approx(35000 * CO2_T_PER_MMBTU, rel=1e-12)
    assert total_of(after) == pytest.approx(total_of(default) * 35000 / 45000, rel=1e-12)
    cat = "stationary_combustion"
    assert after["categories"][cat]["total_co2e"] == pytest.approx(total_of(after), rel=1e-12)
    assert after["scope_totals"]["scope1"]["total_co2e"] == pytest.approx(total_of(after), rel=1e-12)
    assert after["scope_totals"]["scope1"]["total_co2e"] < default["scope_totals"]["scope1"]["total_co2e"]
    assert "reviewer_decisions_applied" in line["flags"]
    applied = next(a for a in line["decisions"]["applied"] if a["side"] == "operator")
    assert applied["id"] == f"activity.total/{FEB}" and applied["value"] == "−" and applied["decided_by"] == "Rev Iewer"


def test_the_first_record_can_be_subtracted_too() -> None:
    after = run(store(feb=60000), line_decisions=[switch(JAN, "−")])  # −40,000 + 60,000
    trace = line_of(after, GAS_KC)["trace"]
    op = block(trace, "activity")["recomputed"]
    assert [(t["op"], t["operand"]["value"]) for t in op["terms"]] == [(None, -40000), ("+", 60000)]
    assert op["result"]["value"] == 20000 and total_of(after) == pytest.approx(
        20000 * (CO2_T_PER_MMBTU + 0.001e-3 * 28 + 0.0001e-3 * 265), rel=1e-12)
    assert rows_of(trace)[JAN]["operator"] == "−"


def test_a_minus_that_takes_the_line_to_zero_or_below_shows_its_working_and_counts_nowhere() -> None:
    for jan, feb in ((5000, 5000), (5000, 9000)):  # 0 and −4,000
        line = line_of(run(store(jan=jan, feb=feb), line_decisions=[switch(FEB, "−")]), GAS_KC)
        assert line["results"] is None and "negative_activity_total" in line["flags"]
        assert [r["quantity"] for r in line["step1"]["rows"]] == [jan, feb]  # the records can still be found
        trace = line["trace"]
        jsonschema.validate(trace, SCHEMA)
        assert block(trace, "activity")["recomputed"]["result"]["value"] == jan - feb
        per_unit = total_of(run(store(jan=jan, feb=feb))) / (jan + feb)
        assert trace["result"]["recomputed"] == pytest.approx((jan - feb) * per_unit, abs=1e-9)
        assert rows_of(trace)[FEB]["operator"] == "−"
    after = run(store(jan=5000, feb=5000), line_decisions=[switch(FEB, "−")])
    assert after["categories"]["stationary_combustion"] is None or not after["categories"]["stationary_combustion"].get(
        "total_co2e")


def test_a_line_with_one_record_can_be_marked_a_credit_and_set_back() -> None:
    one = FakeStore()
    one.add_document("FEB", "CT-S1-FUELQTY", [_gas_record(5000, "2025-02-01", "2025-02-28")])
    default = run(one)
    credit = run(one, line_decisions=[switch(FEB, "−")])
    trace = line_of(credit, GAS_KC)["trace"]
    assert trace["result"]["recomputed"] == pytest.approx(-total_of(default), rel=1e-12)
    # the working is what the undo works on: the record and its switch are there, and no scope figure moved below 0
    assert rows_of(trace)[FEB]["operator"] == "−"
    assert not credit["categories"]["stationary_combustion"]
    undone = run(one, line_decisions=[event(GAS_KC, operator_stream(FEB), "pending", None)])
    assert total_of(undone) == total_of(default) and undone["categories"] == default["categories"]


def test_a_record_that_is_a_credit_on_its_own_opens_with_its_working() -> None:
    one = FakeStore()
    one.add_document("FEB", "CT-S1-FUELQTY", [_gas_record(-5000, "2025-02-01", "2025-02-28")])
    line = line_of(run(one), GAS_KC)
    assert line["results"] is None and line["trace"]["result"]["recomputed"] < 0
    assert rows_of(line["trace"])[FEB]["operator"] == "−"
    assert total_of(run(one, line_decisions=[switch(FEB, "+")])) > 0


def test_a_net_credit_line_leaves_the_other_lines_shares_and_decisions_working() -> None:
    """It used to stop the category's consolidated share, and every other line's decision, from being counted."""

    both = store()
    both.add_document("STL", "CT-S1-FUELQTY", [_gas_record(200, "2025-01-01", "2025-01-31", plant="St Louis Plant")])
    credit = [switch(JAN, "−")]  # Kansas City nets to −35,000
    shares = {"fac-kc01": 100.0, GAS_STL.rsplit(":", 1)[1]: 50.0}
    result = run(both, line_decisions=credit, consolidated_shares=shares)
    stl = line_of(result, GAS_STL)
    assert stl["consolidated_share_pct"] == 50.0
    assert result["categories"]["stationary_combustion"]["total_co2e"] == pytest.approx(
        stl["results"]["sum_co2e_t"] / 2, rel=1e-12)
    edited = run(both, line_decisions=[*credit, event(GAS_STL, "input|activity.total|recomputed", "edited", 400, "MMBtu")],
                 consolidated_shares=shares)
    assert line_of(edited, GAS_STL)["decisions"]["not_applied"] == []
    assert edited["categories"]["stationary_combustion"]["total_co2e"] == pytest.approx(
        stl["results"]["sum_co2e_t"], rel=1e-12)


def test_the_ascii_hyphen_is_read_as_minus_and_a_plus_switches_a_negative_record_back_to_its_size() -> None:
    assert decisions.operator_of("-") == "−" and decisions.operator_of("−") == "−" and decisions.operator_of(" + ") == "+"
    assert decisions.operator_of("x") is None and decisions.operator_of(None) is None and decisions.operator_of(1) is None
    after = run(store(), line_decisions=[switch(FEB, "-")])
    assert rows_of(line_of(after, GAS_KC)["trace"])[FEB]["operator"] == "−"
    credit = FakeStore()
    credit.add_document("JAN", "CT-S1-FUELQTY", [_gas_record(40000, "2025-01-01", "2025-01-31")])
    credit.add_document("FEB", "CT-S1-FUELQTY", [_gas_record(-5000, "2025-02-01", "2025-02-28")])
    before = line_of(run(credit), GAS_KC)["trace"]
    assert rows_of(before)[FEB]["operator"] == "−" and block(before, "activity")["recomputed"]["result"]["value"] == 35000
    flipped = line_of(run(credit, line_decisions=[switch(FEB, "+")]), GAS_KC)["trace"]
    assert rows_of(flipped)[FEB]["operator"] == "+"
    assert block(flipped, "activity")["recomputed"]["result"]["value"] == 45000  # counted at its size


def test_reverting_the_operator_gives_the_default_back_everywhere() -> None:
    default = run(store())
    reverted = run(store(), line_decisions=[event(GAS_KC, operator_stream(FEB), "pending", None)])
    assert total_of(reverted) == total_of(default)
    assert reverted["scope_totals"] == default["scope_totals"] and reverted["categories"] == default["categories"]
    trace = line_of(reverted, GAS_KC)["trace"]
    assert rows_of(trace)[FEB]["operator"] == "+"
    assert "operator_decision" not in rows_of(trace)[FEB]


def test_an_operator_and_an_edited_value_on_the_same_record_work_together() -> None:
    events = [switch(FEB, "−"), event(GAS_KC, f"input|activity.total/{FEB}|recomputed", "edited", 2000, "MMBtu")]
    trace = line_of(run(store(), line_decisions=events), GAS_KC)["trace"]
    assert block(trace, "activity")["recomputed"]["result"]["value"] == 38000
    assert rows_of(trace)[FEB]["recomputed"]["value"] == 2000 and rows_of(trace)[FEB]["operator"] == "−"


def test_an_operator_is_not_used_when_the_activity_total_is_decided_or_the_row_is_gone() -> None:
    total = event(GAS_KC, "input|activity.total|recomputed", "edited", 50000, "MMBtu")
    line = line_of(run(store(), line_decisions=[total, switch(FEB, "−")]), GAS_KC)
    assert line["step1"]["total"]["quantity"] == 50000
    refused = {(n["id"], n["side"]): n["reason"] for n in line["decisions"]["not_applied"]}
    assert refused[(f"activity.total/{FEB}", "operator")] == "total_decided"
    assert any(a["id"] == "activity.total" for a in line["decisions"]["applied"])
    gone = line_of(run(store(), line_decisions=[switch("OLD/OLD:1:activity_quantity", "−")]), GAS_KC)
    assert [n["reason"] for n in gone["decisions"]["not_applied"]] == ["not_on_this_line"]
    assert line_of(run(store()), GAS_KC)["results"]["total_co2e_t"] == gone["results"]["total_co2e_t"]


def test_a_stored_operator_that_is_not_plus_or_minus_is_reported_not_used() -> None:
    line = line_of(run(store(), line_decisions=[switch(FEB, "×")]), GAS_KC)
    assert [n["reason"] for n in line["decisions"]["not_applied"]] == ["invalid_value"]
    assert line["step1"]["total"]["quantity"] == 45000


# --- the decision rules (the POST's) ----------------------------------------------------------------------------------
ITEM = {"id": "activity.total", "label": "Activity data", "recomputed": {"value": 45000, "unit": "MMBtu"}}
ROW = {"id": FEB, "label": "FEB.pdf", "recomputed": {"value": 5000, "unit": "MMBtu"}}


def decide(action: str, value: Any = None, reason: str | None = "Credit memo, not a bill", record: dict | None = None,
           panel: str = "stationary", row: dict | None = ROW, item: dict = ITEM) -> dict[str, Any]:
    return review.decide_input(record or review.new_record("x"), item, row, "operator", action, value=value,
                               reason=reason, actor=ACTOR, now=NOW, panel=panel)


def test_the_operator_decision_needs_a_reason_and_records_who_and_when() -> None:
    made = decide("edit", "−")
    assert made["decision"]["status"] == "edited" and made["decision"]["value"] == "−"
    assert made["decision"]["reason"] == "Credit memo, not a bill"
    assert made["decision"]["by"]["name"] == "Ann Reviewer" and made["decision"]["at"]
    assert decide("edit", "-")["decision"]["value"] == "−"  # the hyphen on the keyboard
    for missing in (None, "", "   "):
        with pytest.raises(ReviewInvalid, match="reason is required"):
            decide("edit", "−", reason=missing)
    for bad in (None, "x", "×", 1, True, ""):
        with pytest.raises(ReviewInvalid):
            decide("edit", bad)


def test_the_operator_decision_reverts_to_the_previous_value_then_to_the_records_own_sign() -> None:
    first = decide("edit", "−")
    second = decide("edit", "+", record=first)
    back = decide("revert", record=second)
    assert back["decision"]["value"] == "−" and back["history"][-1]["restored"] == "previous"
    default = decide("revert", record=back)
    assert default["decision"]["status"] == "pending" and default["history"][-1]["restored"] == "empty"
    with pytest.raises(review.ReviewConflict):
        decide("revert", record=default)  # already pending


def test_only_edit_and_revert_apply_to_an_operator_and_only_to_a_step1_record_of_a_stationary_line() -> None:
    for action in ("accept", "reject"):
        with pytest.raises(ReviewInvalid, match="not an action on an operator"):
            decide(action, "−")
    with pytest.raises(review.Refused) as other:
        decide("edit", "−", panel="steam")
    assert other.value.code == "not_decidable"
    with pytest.raises(ReviewInvalid, match="one record of Step 1"):
        decide("edit", "−", row=None)
    with pytest.raises(ReviewInvalid, match="one record of Step 1"):
        decide("edit", "−", item={**ITEM, "id": "ef.CO2"})


def test_the_stream_of_an_operator_is_its_own_and_the_trace_shows_who_switched_it() -> None:
    assert review.stream_of("input", f"activity.total/{FEB}", "operator") == f"input|activity.total/{FEB}|operator"
    trace = line_of(run(store(), line_decisions=[switch(FEB, "−")]), GAS_KC)["trace"]
    shown = review.with_decisions(trace, {operator_stream(FEB): {"decision": {
        "status": "edited", "value": "−", "reason": "Credit", "by": {"name": "Ann Reviewer"}, "at": "2026-12-21T09:00:00Z"}}})
    row = rows_of(shown)[FEB]
    assert row["operator_decision"]["value"] == "−" and row["operator_decision"]["by"] == "Ann Reviewer"
    assert row["recomputed"].get("decision") is None  # the value's own decision is another stream
    assert "operator_decision" not in rows_of(shown)[JAN]
    jsonschema.validate(shown, SCHEMA)


# --- the equation of each box -------------------------------------------------------------------------------------------
def fields(tokens: list[dict[str, Any]]) -> list[str]:
    return [t["field"] if t["kind"] == "term" else t["symbol"] for t in tokens]


def roles(tokens: list[dict[str, Any]], role: str) -> list[str]:
    return [t["field"] for t in tokens if t["kind"] == "term" and t["role"] == role]


def test_the_equations_are_the_sheets_rows_term_by_term() -> None:
    trace = line_of(run(store()), GAS_KC)["trace"]
    boxes = trace["box_equations"]
    jsonschema.validate(trace, SCHEMA)
    assert fields(boxes["step1"]["tokens"]) == ["Value", "+", "Value", "=", "Total"]
    assert roles(boxes["step1"]["tokens"], "calculated") == ["Total"]
    assert fields(boxes["step2"]["tokens"]) == ["Activity data", "×", "Unit conversion", "=",
                                                  "Activity data (unit converted)"]
    assert roles(boxes["step2"]["tokens"], "unit_conversion") == ["Unit conversion"]
    assert roles(boxes["step2"]["tokens"], "calculated") == ["Activity data (unit converted)"]
    eq = boxes["step3"]["templates"]
    assert fields(eq["eq_1"]["tokens"]) == [
        "Activity data (unit converted)", "×", "Emission factor", "×", "Unit conversion", "=", "Mass (mt)", "×", "GWP",
        "=", "[Gas] (mtCO₂e)"]
    assert fields(eq["eq_2"]["tokens"]) == [
        "Activity data (unit converted)", "×", "Heat content (HHV)", "×", "Emission factor", "×", "Unit conversion",
        "=", "Mass (mt)", "×", "GWP", "=", "[Gas] (mtCO₂e)"]
    assert fields(eq["eq_3"]["tokens"]) == [
        "Activity data (unit converted)", "×", "Carbon content (CC)", "×", "44/12", "×", "Unit conversion", "=",
        "Mass (mt)", "×", "GWP", "=", "CO₂ (mtCO₂e)"]
    assert eq["eq_3"]["gases"] == ["CO2"] and "gases" not in eq["eq_1"]
    for template in eq.values():  # blue: the results; green: the unit conversion; the rest are inputs
        assert roles(template["tokens"], "unit_conversion") == ["Unit conversion"]
        assert set(roles(template["tokens"], "calculated")) <= {"Mass (mt)", "[Gas] (mtCO₂e)", "CO₂ (mtCO₂e)"}
        assert roles(template["tokens"], "calculated")[0] == "Mass (mt)"
    assert boxes["step3"]["selected"] == {"CO2": "eq_1", "CH4": "eq_1", "N2O": "eq_1"}
    assert fields(boxes["results"]["tokens"]) == [
        "Mass (mt)", "mtCO₂e", "×", "Consolidated share (%)", "=", "Mass (mt) (share-adjusted)",
        "mtCO₂e (share-adjusted)"]
    assert roles(boxes["results"]["tokens"], "calculated") == ["Mass (mt) (share-adjusted)", "mtCO₂e (share-adjusted)"]
    assert fields(boxes["total"]["tokens"]) == [
        "CO₂ (mtCO₂e) (share-adjusted)", "+", "CH₄ (mtCO₂e) (share-adjusted)", "+", "N₂O (mtCO₂e) (share-adjusted)",
        "=", "Total (mtCO₂e)"]
    assert roles(boxes["total"]["tokens"], "calculated") == ["Total (mtCO₂e)"]


def test_the_equation_of_step1_follows_each_records_operator_and_its_terms_point_at_the_records() -> None:
    trace = line_of(run(store(), line_decisions=[switch(FEB, "−")]), GAS_KC)["trace"]
    tokens = trace["box_equations"]["step1"]["tokens"]
    assert fields(tokens) == ["Value", "−", "Value", "=", "Total"]
    assert [t["row_id"] for t in tokens if t["kind"] == "term" and "row_id" in t] == [JAN, FEB]
    assert {t["ref"] for t in tokens if t["kind"] == "term" and "row_id" in t} == {
        f"activity.total/{JAN}", f"activity.total/{FEB}"}
    first = line_of(run(store(feb=60000), line_decisions=[switch(JAN, "−")]), GAS_KC)["trace"]
    assert fields(first["box_equations"]["step1"]["tokens"]) == ["−", "Value", "+", "Value", "=", "Total"]


def test_step3_names_the_equation_each_gas_uses_and_the_refs_point_at_the_trace() -> None:
    from backend.tests.services.calc_trace.test_stationary_equations import COAL, coal_store, hhv, pick, worked

    trace = line_of(worked(coal_store(), COAL, [hhv(), pick("CO2", "eq_2")]), COAL)["trace"]
    assert trace["box_equations"]["step3"]["selected"] == {"CO2": "eq_2", "CH4": "eq_1", "N2O": "eq_1"}
    blocks = {b["id"] for s in trace["steps"] for b in s["blocks"]}
    boxes = trace["box_equations"]
    refs = {t["ref"] for box in (boxes["step2"], boxes["results"], boxes["total"], *boxes["step3"]["templates"].values())
            for t in box["tokens"] if t["kind"] == "term" and "ref" in t}
    for ref in refs:
        for gas in ("CO2", "CH4", "N2O"):
            found = ref.replace("{gas}", gas)
            if found.startswith("block:"):
                assert found[6:] in blocks, found
            else:
                assert found in trace["inputs"], found
    assert {"hhv", "cc", "co2_per_c", "ef2.{gas}", "gwp.{gas}", "share", "unit_conversion"} <= refs


def test_the_line_total_is_unchanged_by_the_equations() -> None:
    """The equations only describe: the figures of a line are what they were."""

    with_boxes = line_of(run(store()), GAS_KC)
    assert with_boxes["results"]["total_co2e_t"] == pytest.approx(
        45000 * (CO2_T_PER_MMBTU + 0.001e-3 * 28 + 0.0001e-3 * 265), rel=1e-12)


def test_an_operator_on_a_line_with_rows_but_no_step1_working_is_not_applied() -> None:
    from backend.app.services.calc_trace import _built

    line = line_of(run(store(), with_traces=False), GAS_KC)
    trace = _built("stationary", line, None)
    assert trace is not None and trace.inputs["activity.total"].rows
    activity = next(b for st in trace.steps for b in st.blocks if b.id == "activity")
    activity.recomputed = None  # rows, but no Step 1 working
    record = switch(FEB, "−")["record"]
    _, outcome, figures = decisions.apply(trace, {operator_stream(FEB): record}, "stationary", None)
    assert outcome.applied == [] and figures is None
    assert [(n["id"], n["side"], n["reason"]) for n in outcome.not_applied] == [
        (f"activity.total/{FEB}", "operator", "line_has_no_working")]
