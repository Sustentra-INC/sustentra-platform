"""The stationary calculation panel after its review (PRO-108, PRO-112, PRO-114): the company's figures stay the company's
when a reviewer types a share, a mixed line shows one conversion per unit, a line that nets to 0 or less keeps the
company's figure and leaves nothing behind, a GWP waits for the GWP set, and a stale GWP says which set changed.
Fictional data."""

from __future__ import annotations

import json
from typing import Any

import jsonschema
import pytest

from backend.app.services import calc_line_review as review
from backend.app.services import ef_source, share_totals
from backend.app.services import methodology_gate
from backend.app.services.calc_trace import decisions
from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.app.services.methodology_gwp import no_choice
from backend.tests.methodology_gate_support import ef_accepted, gwp_accepted
from backend.tests.services.calc_trace.recalc_scenarios import run
from backend.tests.services.calc_trace.test_calc_trace_decisions import block, event, line_of
from backend.tests.services.calc_trace.test_stationary_equations import COAL_KW, SCHEMA, solid_store
from backend.tests.services.calc_trace.test_stationary_step1_equations import ACTOR, FEB, NOW, store, switch
from backend.tests.services import test_share_totals as boundary
from backend.tests.services.share_basis import with_equity_shares
from backend.tests.services.test_calculation_lines import GAS_KC, GAS_STL, KC, STL, _gas
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _own

SHARE = "input|share|recomputed"
GASES = ("CO2", "CH4", "N2O")
COMPANY = {"reported_activity": {GAS_KC: {"quantity": 46000, "unit": "MMBtu"}}, "reported_lines": {GAS_KC: 2500.0}}


def share_of(value: float, key: str = GAS_KC) -> dict[str, Any]:
    return event(key, SHARE, "edited", value, "%")


def gated(records: FakeStore, *, gwp: str | None, ef: bool, events: list[dict] | None = None, **recalculation: Any) -> dict:
    """A recalculation with these Methodology choices accepted (``gwp``: the set; None: nothing accepted)."""

    engagement = {"id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
                  "settings": {"facilities": [KC, STL], "recalculation": recalculation},
                  "methodology_gwp": gwp_accepted(gwp) if gwp else no_choice(),
                  "methodology_ef_sources": ef_accepted() if ef else ef_source.choice_from_records({})}
    return EngagementRecalculationService(records, records, records).recalculate(
        engagement, _own, None, with_traces=True, line_decisions=events)


# --- C1: a typed share is Sustentra's side only ----------------------------------------------------------------------
@pytest.mark.parametrize("share", [60.0, 0.0])
def test_a_typed_share_on_a_line_with_a_company_figure_keeps_every_block_and_the_companys_share(share: float) -> None:
    before = line_of(run(store(), **COMPANY), GAS_KC)
    line = line_of(run(store(), line_decisions=[share_of(share)], **COMPANY), GAS_KC)
    trace = line["trace"]
    jsonschema.validate(trace, SCHEMA)
    assert [b["id"] for s in trace["steps"] for b in s["blocks"]] == \
        [b["id"] for s in before["trace"]["steps"] for b in s["blocks"]]
    for gas in GASES:
        for kind in ("mass", "co2e"):
            shown = block(trace, f"results.gas.{gas}.{kind}")
            was = block(before["trace"], f"results.gas.{gas}.{kind}")
            assert shown["recomputed"]["terms"][1]["operand"]["value"] == share / 100
            assert shown["recomputed"]["result"]["value"] == pytest.approx(
                was["recomputed"]["result"]["value"] * share / 100, rel=1e-12)
            theirs = shown["company"]["terms"][1]["operand"]
            assert theirs["value"] == 1.0 and "input_id" not in theirs  # 100%, not the reviewer's own share
            assert shown["company"]["result"]["value"] == was["company"]["result"]["value"]
            assert shown["recomputed"]["result"]["difference"] == pytest.approx(
                shown["recomputed"]["result"]["value"] - was["company"]["result"]["value"], rel=1e-12)
    total = block(trace, "results.gas_total")
    assert total["company"]["result"]["value"] == pytest.approx(before["results"]["company_total_co2e_t"], rel=1e-12)
    assert total["recomputed"]["result"]["value"] == line["results"]["total_co2e_t"]


def test_the_companys_share_stays_the_engagements_when_it_is_below_100() -> None:
    line = line_of(run(store(), line_decisions=[share_of(60)], consolidated_shares={"fac-kc01": 50.0}, **COMPANY), GAS_KC)
    shown = block(line["trace"], "results.gas.CO2.mass")
    assert shown["company"]["terms"][1]["operand"]["value"] == 0.5
    assert shown["recomputed"]["terms"][1]["operand"]["value"] == 0.6


def test_a_biogenic_line_with_a_company_figure_keeps_its_blocks_under_a_typed_share() -> None:
    default = run(solid_store("wood", 1000), **COAL_KW)
    key = next(ln["key"] for ln in default["calculation_lines"] if "biogenic_co2_reported_separately" in ln["flags"])
    line = line_of(run(solid_store("wood", 1000), line_decisions=[share_of(60, key)], **COAL_KW,
                       reported_activity={key: {"quantity": 900, "unit": "short tons"}}), key)
    shown = block(line["trace"], "results.gas.CO2.biogenic")
    assert shown["recomputed"]["terms"][1]["operand"]["value"] == 0.6
    assert shown["company"]["terms"][1]["operand"]["value"] == 1.0


def test_the_difference_to_the_company_follows_a_decision() -> None:
    before = line_of(run(store(), **COMPANY), GAS_KC)
    line = line_of(run(store(), line_decisions=[share_of(60), event(GAS_KC, "input|gwp.CH4|recomputed", "edited", 50,
                                                                    "t CO2e/t")], **COMPANY), GAS_KC)
    results = line["results"]
    assert results["company_total_co2e_t"] == before["results"]["company_total_co2e_t"]
    assert results["difference_to_company_t"] == pytest.approx(
        results["total_co2e_t"] - results["company_total_co2e_t"], rel=1e-12)
    assert results["difference_to_company_t"] != pytest.approx(before["results"]["difference_to_company_t"], rel=1e-6)
    assert line["difference_t"] == pytest.approx(results["total_co2e_t"] - 2500.0, rel=1e-12)
    for row in line["step3"]["gases"]:
        assert row["difference_to_company_t"] == pytest.approx(row["co2e_t"] - row["company_co2e_t"], rel=1e-12)


# --- I7: a share of 0 is a decision ------------------------------------------------------------------------------------
def test_a_share_of_0_can_be_typed_and_the_line_counts_0() -> None:
    default = run(store(), **COMPANY)
    item = line_of(default, GAS_KC)["trace"]["inputs"]["share"]
    made = review.decide_input({}, item, None, "recomputed", "edit", value=0, unit="%", reason="No interest held",
                               actor=ACTOR, now=NOW, panel="stationary")
    assert made["decision"]["value"] == 0
    with pytest.raises(review.ReviewInvalid):
        review.decide_input({}, item, None, "recomputed", "edit", value=-1, unit="%", reason="x", actor=ACTOR, now=NOW,
                            panel="stationary")
    after = run(store(), line_decisions=[share_of(0)], **COMPANY)
    line = line_of(after, GAS_KC)
    assert line["decisions"]["not_applied"] == [] and line["consolidated_share_pct"] == 0
    assert line["results"]["total_co2e_t"] == 0 and line["trace"]["result"]["recomputed"] == 0
    assert line["results"]["share_adjusted"]["mass_t"] == {g: 0 for g in GASES}
    assert after["categories"]["stationary_combustion"]["total_co2e"] == 0
    assert after["scope_totals"]["scope1"]["total_co2e"] == 0
    zero_factor = event(GAS_KC, "input|ef.CO2|recomputed", "edited", 0, "kg/MMBtu")
    assert line_of(run(store(), line_decisions=[zero_factor]), GAS_KC)["decisions"]["not_applied"][0][
        "reason"] == "invalid_value"  # only the share may be 0


def test_a_share_typed_on_a_facility_outside_the_boundary_is_not_used() -> None:
    """Equity Share with 0% entered (outside the boundary), and a facility whose share is not entered yet."""

    for shares, key, code in (({boundary.A: 100.0, boundary.B: 50.0, boundary.C: 0.0}, "excluded_from_boundary", "excluded"),
                              ({boundary.A: 100.0, boundary.B: 50.0}, "share_unmapped", "unmapped")):
        chosen = boundary.basis("Equity Share", shares)
        before = boundary.run(boundary.gas_store(), chosen, with_traces=True)
        was = boundary.line(before, boundary.C, "natural-gas")
        assert was[key] is True
        # with no share entered there is no share-adjusted figure, so its working is withheld
        assert was["trace"] is None if code == "unmapped" else was["trace"]["inputs"]["share"]["decidable"] is False
        after = boundary.run(boundary.gas_store(), chosen, with_traces=True, line_decisions=[share_of(60, was["key"])])
        line = boundary.line(after, boundary.C, "natural-gas")
        assert line["decisions"]["applied"] == []
        assert [n["message"] for n in line["decisions"]["not_applied"]] == [f"Not applied: {decisions.SHARE_FIXED[code]}."]
        assert line["results"] == was["results"] and line["consolidated_share_pct"] == was["consolidated_share_pct"]
        assert after["categories"] == before["categories"]


# --- I6: one conversion per unit of a mixed line ------------------------------------------------------------------------
def mixed_store() -> FakeStore:
    out = FakeStore()
    out.add_document("A", "CT-S1-FUELQTY", [_gas(750, "2025-01-01", "2025-01-31")])
    out.add_document("B", "CT-S1-FUELQTY", [{**_gas(1000, "2025-02-01", "2025-02-28"),
                                             "activity_quantity": (1000, "ccf"), "activity_unit": ("ccf", None)}])
    return out


def test_a_mixed_line_has_one_conversion_per_unit_and_each_leads_to_its_own_emissions() -> None:
    line = line_of(run(mixed_store()), GAS_KC)
    trace = line["trace"]
    jsonschema.validate(trace, SCHEMA)
    [step] = [s for s in trace["steps"] if s["id"] == "conversion"]
    assert [b["id"] for b in step["blocks"]] == ["conversion", "conversion#natural-gas.scf"]
    energy, volume = (b["recomputed"] for b in step["blocks"])
    assert [t["operand"]["value"] for t in energy["terms"]] == [750, 1] and energy["result"]["value"] == 750
    assert [(t["operand"]["value"], t["operand"]["unit"]) for t in volume["terms"]] == [(1000, "ccf"), (100, "scf/ccf")]
    assert (volume["result"]["value"], volume["result"]["unit"]) == (100000, "scf")
    for block_id, converted in (("emissions.CO2#natural-gas.MMBtu", 750), ("emissions.CO2#natural-gas.scf", 100000)):
        assert block(trace, block_id)["recomputed"]["terms"][0]["operand"]["value"] == converted
    own = trace["inputs"]["unit_conversion#natural-gas.scf"]
    assert own["decidable"] is True  # PRO-128: each part's own
    assert [b["id"] for s in line_of(run(store()), GAS_KC)["trace"]["steps"] for b in s["blocks"]
            if b["id"].startswith("conversion")] == ["conversion"]


# --- I1: a line that nets to 0 or less --------------------------------------------------------------------------------
def test_a_line_that_nets_to_0_or_less_keeps_the_companys_figure_and_has_no_difference() -> None:
    line = line_of(run(store(jan=5000, feb=9000), line_decisions=[switch(FEB, "−")], **COMPANY), GAS_KC)
    assert line["results"] is None and line["status"] == "negative_activity_total"
    assert line["reported_total_co2e_t"] == 2500.0
    assert line["difference_t"] is None and line["difference_pct_of_base"] is None
    assert line["company_source"] == "typed"
    plain = line_of(run(store(jan=5000, feb=9000), with_traces=False, line_decisions=[switch(FEB, "−")]), GAS_KC)
    for shown in (line, plain):  # the list's own response says the switch and the total it leaves, without the trace
        assert shown["step1"]["total"] == {"quantity": -4000.0, "unit": "MMBtu"}
        assert [(a["side"], a["value"]) for a in shown["decisions"]["applied"]] == [("operator", "−")]
    assert "trace" not in plain
    without = line_of(run(store(jan=5000, feb=9000), line_decisions=[switch(FEB, "−")]), GAS_KC)
    assert without["reported_total_co2e_t"] is None


def test_an_uncounted_lines_working_leaves_no_open_item_no_decided_figure_and_no_part(
        monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Any] = []
    real = share_totals.apply

    def spy(categories: Any, built: Any, **kw: Any) -> Any:
        seen.append((dict(built.parts), dict(built.sources), list(built.decided)))
        return real(categories, built, **kw)

    monkeypatch.setattr(share_totals, "apply", spy)
    both = store(jan=5000, feb=9000)
    both.add_document("STL", "CT-S1-FUELQTY", [_gas(200, "2025-01-01", "2025-01-31", plant="St Louis Plant")])
    result = run(both, line_decisions=[switch(FEB, "−")],  # the company's unit cannot be converted: a worked line asks
                 reported_activity={GAS_KC: {"quantity": 5, "unit": "short tons"}})
    assert line_of(result, GAS_KC)["trace"] and line_of(result, GAS_STL)["results"]
    assert [i["kind"] for i in result["needs_input"] if i.get("key") == GAS_KC] == ["negative_activity_total"]
    parts, sources, decided = seen[-1]
    assert len(parts) == len(sources) == 1 and decided == []  # St Louis only


# --- M1, M5: while no GWP set is accepted --------------------------------------------------------------------------------
def test_with_no_gwp_set_accepted_a_gwp_cannot_be_typed_and_one_stored_before_is_reported() -> None:
    typed = event(GAS_KC, "input|gwp.CH4|recomputed", "edited", 50, "t CO2e/t")
    line = line_of(gated(store(), gwp=None, ef=True, events=[typed]), GAS_KC)
    for gas in GASES:
        item = line["trace"]["inputs"][f"gwp.{gas}"]
        assert item["decidable"] is False and item["why_not"] == methodology_gate.MESSAGES[methodology_gate.GWP]
        assert item["recomputed"]["value"] is None
    [said] = line["decisions"]["not_applied"]
    assert (said["id"], said["reason"]) == ("gwp.CH4", "set_elsewhere")
    after = line_of(gated(store(), gwp="AR5", ef=True, events=[typed]), GAS_KC)
    assert after["trace"]["inputs"]["gwp.CH4"]["decidable"] is True
    assert after["trace"]["inputs"]["gwp.CH4"]["recomputed"]["value"] == 50


def test_with_no_gwp_set_accepted_the_share_adjusted_mass_shows_and_no_co2e_does() -> None:
    full = line_of(gated(store(), gwp="AR5", ef=True), GAS_KC)
    for events in ([], [share_of(60)]):
        line = line_of(gated(store(), gwp=None, ef=True, events=events), GAS_KC)
        share = 0.6 if events else 1.0
        for gas in GASES:
            shown = block(line["trace"], f"results.gas.{gas}.mass")["recomputed"]["result"]["value"]
            assert shown == pytest.approx(full["results"]["mass_t"][gas] * share, rel=1e-12)
            assert "recomputed" not in block(line["trace"], f"results.gas.{gas}.co2e")
        assert "recomputed" not in block(line["trace"], "results.gas_total")
        adjusted = line["results"]["share_adjusted"]
        assert adjusted["mass_t"] == pytest.approx({g: full["results"]["mass_t"][g] * share for g in GASES}, rel=1e-12)
        assert adjusted["co2e_t"] == {g: None for g in GASES}
    waiting = line_of(gated(store(), gwp=None, ef=False), GAS_KC)  # the mass needs the factor source
    assert "recomputed" not in block(waiting["trace"], "results.gas.CO2.mass")
    assert waiting["results"]["share_adjusted"] is None


# --- M2: which set changed ----------------------------------------------------------------------------------------------
def based(line: dict, input_id: str, value: float, unit: str) -> dict[str, Any]:
    """The decision as the POST stores it: with what it replaced."""

    made = event(line["key"], f"input|{input_id}|recomputed", "edited", value, unit)
    made["record"]["decision"]["basis"] = review.basis_of(line["trace"], line["trace"]["inputs"][input_id])
    return made


def test_a_gwp_typed_under_another_set_says_which_set_changed() -> None:
    old = line_of(gated(store(), gwp="AR5", ef=True), GAS_KC)
    typed = [based(old, "gwp.CO2", 1.5, "t CO2e/t"), based(old, "gwp.CH4", 50, "t CO2e/t")]
    assert line_of(gated(store(), gwp="AR5", ef=True, events=typed), GAS_KC)["decisions"]["not_applied"] == []
    line = line_of(gated(store(), gwp="AR6", ef=True, events=typed), GAS_KC)
    said = {n["id"]: n for n in line["decisions"]["not_applied"]}
    assert set(said) == {"gwp.CO2", "gwp.CH4"}
    for entry in said.values():
        assert entry["reason"] == "stale"
        assert "the GWP set changed from IPCC AR5 to IPCC AR6 after this GWP was entered" in entry["message"]
    assert said["gwp.CO2"]["automatic_then"]["value"] == said["gwp.CO2"]["automatic_now"]["value"] == 1


def test_a_value_typed_while_its_factor_is_unknown_stays_in_use_until_a_source_is_accepted() -> None:
    """The unknown factor is NaN in the working and in what the decision stored (``basis_of`` the working before it is
    served): NaN is not equal to itself, and the entry must not read as stale for that."""

    unknown = line_of(gated(store(), gwp="AR5", ef=False), GAS_KC)
    assert unknown["trace"]["inputs"]["ef.CO2"]["recomputed"]["value"] is None
    typed = event(GAS_KC, "input|ef.CO2|recomputed", "edited", 50.0, "kg/MMBtu")
    typed["record"]["decision"]["basis"] = json.dumps({
        "value": float("nan"), "unit": "kg/MMBtu", "source": "no emission factor source, Table 1, row 38",
        "grid_region": None})
    kept = line_of(gated(store(), gwp="AR5", ef=False, events=[typed]), GAS_KC)
    assert [a["id"] for a in kept["decisions"]["applied"]] == ["ef.CO2"] and kept["decisions"]["not_applied"] == []
    moved = line_of(gated(store(), gwp="AR5", ef=True, events=[typed]), GAS_KC)
    assert [n["reason"] for n in moved["decisions"]["not_applied"]] == ["stale"]


# --- what a decision says about itself ------------------------------------------------------------------------------------
def test_a_gwp_typed_on_a_biogenic_gas_is_reported_not_applied() -> None:
    default = run(solid_store("wood", 1000), **COAL_KW)
    key = next(ln["key"] for ln in default["calculation_lines"] if "biogenic_co2_reported_separately" in ln["flags"])
    line = line_of(run(solid_store("wood", 1000), line_decisions=[
        event(key, "input|gwp.CO2|recomputed", "edited", 2, "t CO2e/t")], **COAL_KW), key)
    assert line["decisions"]["applied"] == []
    assert [(n["id"], n["message"]) for n in line["decisions"]["not_applied"]] == [
        ("gwp.CO2", f"Not applied: {decisions.BIOGENIC_GWP}.")]
    assert line["results"] == next(ln for ln in default["calculation_lines"] if ln["key"] == key)["results"]


def test_values_entered_on_a_line_say_a_reviewer_entered_them() -> None:
    after = run(store(), line_decisions=[share_of(60), event(GAS_KC, "input|gwp.CH4|recomputed", "edited", 50,
                                                             "t CO2e/t")])
    row = next(r for r in line_of(after, GAS_KC)["step3"]["gases"] if r["gas"] == "CH4")
    assert row["gwp"] == {"value": 50, "source": "Entered by a reviewer for this line"}
    steps = [s for ln in after["categories"]["stationary_combustion"]["lines"] for s in ln["steps"]]
    assert "entered by a reviewer for this line" in str([s for s in steps if "consolidated share" in str(s)])


def test_a_facility_with_no_share_has_no_company_total_either() -> None:
    """Unknown is empty, never 0: the company's own total takes the same share as ours."""

    basis = boundary.basis("Equity Share", {boundary.A: 100.0, boundary.B: 50.0})  # no share for Chicago
    key = boundary.line(boundary.run(boundary.gas_store(), basis), boundary.C, "natural-gas")["key"]
    result = boundary.run(boundary.gas_store(), basis, reported_activity={key: {"quantity": 250, "unit": "MMBtu"}})
    line = boundary.line(result, boundary.C, "natural-gas")
    assert line["company"]["results"]["total_co2e_t"] is None and line["results"]["company_total_co2e_t"] is None
    assert line["company"]["results"]["sum_co2e_t"] > 0  # what the company did give stays



@pytest.mark.parametrize("quantities, switched, total", [((4000, -5000), False, -1000), ((5000, 9000), True, -4000)])
def test_a_line_at_0_or_less_with_no_share_has_no_share_and_no_working(quantities: tuple[int, int], switched: bool,
                                                                       total: float) -> None:
    """Its share is unknown (null), never 0, so no view can draw "x 0% = 0.00". It stays "not counted", and Step 1
    keeps the reviewer's switch, so its total is the one that is 0 or less."""

    basis = boundary.basis("Equity Share", {boundary.A: 100.0, boundary.B: 50.0})  # no share for Chicago
    records = FakeStore()
    records.add_document("JAN", "CT-S1-FUELQTY", [_gas(quantities[0], "2025-01-01", "2025-01-31", plant="Chicago Plant")])
    records.add_document("FEB", "CT-S1-FUELQTY", [_gas(quantities[1], "2025-02-01", "2025-02-28", plant="Chicago Plant")])
    key = boundary.line(boundary.run(boundary.gas_store(), basis), boundary.C, "natural-gas")["key"]
    events = [{**switch(FEB, "−"), "line_key": key}] if switched else []
    for with_traces in (True, False):
        result = boundary.run(records, basis, with_traces=with_traces, line_decisions=events,
                              reported_activity={key: {"quantity": 46000, "unit": "MMBtu"}})
        line = boundary.line(result, boundary.C, "natural-gas")
        assert line["consolidated_share_pct"] is None and line["results"] is None and line.get("trace") is None
        assert line["status"] == "negative_activity_total" and line["difference_t"] is None
        assert line["step1"]["total"] == {"quantity": total, "unit": "MMBtu"}
        assert [e["value"] for e in (line.get("decisions") or {}).get("applied", [])] == (["−"] if switched else [])
        assert {"negative_activity_total", "consolidated_share_unmapped"} <= {i["kind"] for i in result["needs_input"]}



@pytest.mark.parametrize("entered", [None, 0.0])
def test_a_line_at_0_or_less_of_another_type_shows_a_share_only_when_there_is_one(entered: float | None) -> None:
    """Electricity, steam and a refrigerant: no share entered is null, and a share that is 0 stays 0. A mobile line
    belongs to a vehicle group, not to a facility, so it always has a share."""

    shares = {boundary.A: 100.0, boundary.B: 50.0, **({} if entered is None else {boundary.C: entered})}
    records = FakeStore()
    records.add_document("E", "CT-S2-ELEC", [boundary._elec(-800, plant="Chicago Plant")])
    records.add_document("S", "CT-S2-THERMAL", [{
        "energy_type": ("steam", None), "activity_quantity": (-500, "MMBtu"), "activity_unit": ("MMBtu", None),
        "facility_name": ("Chicago Plant", None), "service_period_start": ("2025-03-01", None),
        "service_period_end": ("2025-03-31", None), "account_number": ("S-1", None)}])
    records.add_document("R", "CT-S1-REFRSVC", [boundary.rec("R-410A", "2025-04-09", added=-40, plant="Chicago Plant")])
    for with_traces in (True, False):
        lines = boundary.run(records, boundary.basis("Equity Share", shares), with_traces=with_traces)["calculation_lines"]
        assert {ln["counts_toward"] for ln in lines} == {"purchased_energy", "steam", "fugitive"}
        assert [ln["consolidated_share_pct"] for ln in lines] == [entered] * 3


# --- a record edited while its operator is switched keeps its own sign -----------------------------------------------
@pytest.mark.parametrize("automatic, earlier, typed, stored", [
    (5000, None, -4800, 4800), (5000, None, 4800, 4800), (-5000, None, 4800, -4800), (5000, -4900, 4800, -4800)])
def test_an_edit_under_a_switch_keeps_the_records_own_sign(automatic: float, earlier: float | None, typed: float,
                                                           stored: float) -> None:
    item = {"id": "activity.total", "label": "Activity data", "recomputed": {"value": 45000, "unit": "MMBtu"}}
    row = {"id": FEB, "label": "FEB.pdf", "recomputed": {"value": automatic, "unit": "MMBtu"}}

    def edit(record: dict, value: float, switched: bool) -> dict:
        return review.decide_input(record, item, row, "recomputed", "edit", value=value, unit="MMBtu", reason="Read again",
                                   actor=ACTOR, now=NOW, panel="stationary", switched=switched)

    record = edit({}, earlier, False) if earlier is not None else {}
    assert edit(record, typed, True)["decision"]["value"] == stored
    assert edit(record, typed, False)["decision"]["value"] == typed


# --- PRO-117 on this panel: no factor in the accepted source ----------------------------------------------------------
@pytest.mark.parametrize("share, scope1", [(None, None), (50.0, None), (0.0, 21.2458)])
def test_a_missing_factor_empties_the_total_unless_the_facility_has_a_share_of_zero(share: float | None,
                                                                                  scope1: float | None) -> None:
    """1,000 gal of fuel oil on Subpart C, which has no per-gallon factor, beside 400 MMBtu of gas (21.2458 t)."""

    oil = {**_gas(1000, fuel="Distillate Fuel Oil No. 2"), "activity_quantity": (1000, "gal"), "activity_unit": ("gal", None)}
    fake = FakeStore()
    fake.add_document("OIL", "CT-S1-FUELQTY", [oil])
    fake.add_document("GAS", "CT-S1-FUELQTY", [_gas(400, plant=STL["name"])])
    engagement: dict[str, Any] = {
        "id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
        "methodology_ef_sources": ef_accepted(s1=("epa_40cfr98_subpart_c",)), "methodology_gwp": gwp_accepted("AR5"),
        "settings": {"facilities": [KC, STL], "recalculation": {}}}
    if share is not None:
        engagement = with_equity_shares(engagement, {"fac-kc01": share})
    response = EngagementRecalculationService(fake, fake, fake).recalculate(engagement, _own, None, with_traces=True)
    line = next(ln for ln in response["calculation_lines"] if "distillate" in ln["key"])
    assert line["results"]["total_co2e_t"] is None and line["trace"]["result"]["recomputed"] is None
    assert [r["no_factor"] for r in line["failed_runs"]] == [True]
    assert line["failed_runs"][0]["why"] == line["trace"]["blocking"][0]["message"]  # the panel's reason
    total = (response["scope_totals"]["scope1"] or {}).get("total_co2e")
    assert total is None if scope1 is None else total == pytest.approx(scope1, rel=1e-9)
