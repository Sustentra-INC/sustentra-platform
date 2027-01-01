"""Recomputed figures wait for Accept on Methodology review (Claire's Q2), one GWP set per engagement (Q5), and a line
with nothing accepted is empty, never 0 (16 Dec)."""

from __future__ import annotations

import io
import json
from typing import Any

import pytest
from openpyxl import load_workbook

from backend.app.services import ef_source, methodology_gate, methodology_gwp
from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.app.services.methodology_gwp import choice_from_records, no_choice
from backend.app.services.workpaper_export_service import build_workbook
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _own, _refrigerant
from backend.tests.services.test_engagement_recalculation_service import _engagement as _plain_engagement
from backend.tests.services.test_engagement_recalculation_service import _service as _plain_service
from backend.tests.services.test_recalculation_lines import GAS_KC, GAS_STL, _by_key, _engagement, _gas_store, _service

# Kansas City Plant natural gas, 65,000 MMBtu on Hub 2025 and AR5: CO2 3,448.9 t, CH4 0.065 x 28, N2O 0.0065 x 265
KC_TOTAL_AR5 = 3448.9 + 0.065 * 28 + 0.0065 * 265  # 3,452.4425 t CO2e


def _gwp_row(gwp_set: str = "AR5", applies_to: str | None = None, status: str = "accepted") -> dict[str, Any]:
    value: dict[str, Any] = {"set": gwp_set, "horizon": "100-year"}
    if applies_to is not None:
        value["applies_to"] = applies_to
    return {"decision": {"status": status, "value": value}}


def _ef_rows(*scopes: str) -> dict[str, dict[str, Any]]:
    return {f"{ef_source.ROW_PREFIX[s]}:row{s}": {"decision": {"status": "accepted", "value": {
        "database": "EPA GHG Emission Factors Hub", "edition": "2025", "source_id": "epa_ghg_hub_2025"}}}
        for s in scopes}


def _run(store: FakeStore, *, gwp: bool, ef: tuple[str, ...], traces: bool = True, **recalculation: Any) -> dict:
    engagement = _engagement(recalculation=recalculation)
    engagement["methodology_gwp"] = choice_from_records({"gwp": _gwp_row()}) if gwp else no_choice()
    engagement["methodology_ef_sources"] = ef_source.choice_from_records(_ef_rows(*ef))
    return _service(store).recalculate(engagement, _own, with_traces=traces)


def _inputs(line: dict, prefix: str) -> list[dict]:
    return [v for k, v in line["trace"]["inputs"].items() if k.startswith(prefix)]


def _block(line: dict, block_id: str) -> dict:
    return next(b for s in line["trace"]["steps"] for b in s["blocks"] if b["id"] == block_id)


def test_nothing_accepted_shows_no_recomputed_number_anywhere() -> None:
    result = _run(_gas_store(), gwp=False, ef=())
    kc = _by_key(result)[GAS_KC]
    assert result["methodology_gate"]["awaiting"] == ["gwp_set", "ef_source_s1", "ef_source_s2"]
    assert result["categories"]["stationary_combustion"] is None and result["scope_totals"]["scope1"] is None
    assert kc["results"]["total_co2e_t"] is None and kc["results"]["sum_co2e_t"] is None
    assert set(kc["results"]["mass_t"].values()) == {None} and set(kc["results"]["gas_co2e_t"].values()) == {None}
    assert kc["recomputed_awaiting"]["reason"] == "methodology_not_accepted"
    for item in _inputs(kc, "gwp.") + _inputs(kc, "ef."):
        assert item["recomputed"] == {"value": None, "unit": item["recomputed"]["unit"], "status": "awaiting_review"}
    assert kc["trace"]["result"]["recomputed"] is None
    assert "recomputed" not in _block(kc, "results.total") and "recomputed" not in _block(kc, "emissions.CO2")
    assert {b["input_id"] for b in kc["trace"]["blocking"]} >= {"methodology.gwp_set", "methodology.ef_source_s1"}
    # the reviewed activity still shows: it depends on no Methodology choice
    assert kc["trace"]["inputs"]["activity.total"]["recomputed"]["value"] == pytest.approx(65000)
    scope1 = next(c for c in result["comparisons"] if c["key"] == "scope1_total")
    assert (scope1["status"], scope1["reason"], scope1["recalculated"]) == ("not_recalculated",
                                                                            "methodology_not_accepted", None)
    assert all(n["co2e_t"] is None for n in result["rollup"]["nodes"].values())


def test_gwp_accepted_but_not_the_emission_factor_source() -> None:
    result = _run(_gas_store(), gwp=True, ef=())
    kc = _by_key(result)[GAS_KC]
    assert result["methodology_gate"]["awaiting"] == ["ef_source_s1", "ef_source_s2"]
    assert result["categories"]["stationary_combustion"] is None
    assert kc["results"]["total_co2e_t"] is None and kc["results"]["mass_t"]["CO2"] is None
    assert all(i["recomputed"]["status"] == "awaiting_review" for i in _inputs(kc, "ef."))
    assert {i["recomputed"]["value"] for i in _inputs(kc, "gwp.")} >= {28.0, 265.0}  # the accepted set shows
    assert "recomputed" not in _block(kc, "emissions.CH4")


def test_emission_factor_source_accepted_but_not_the_gwp_set() -> None:
    result = _run(_gas_store(), gwp=False, ef=("s1", "s2"))
    kc = _by_key(result)[GAS_KC]
    assert result["methodology_gate"]["awaiting"] == ["gwp_set"]
    assert result["categories"]["stationary_combustion"] is None and result["scope_totals"]["scope1"] is None
    # the mass depends on the factor only: it shows; CO2e waits for the GWP set
    assert kc["results"]["mass_t"]["CO2"] == pytest.approx(3448.9)
    assert kc["results"]["gas_co2e_t"]["CO2"] is None and kc["results"]["total_co2e_t"] is None
    assert all(i["recomputed"]["value"] is not None for i in _inputs(kc, "ef."))
    assert all(i["recomputed"]["status"] == "awaiting_review" for i in _inputs(kc, "gwp."))
    assert "recomputed" in _block(kc, "emissions.CO2") and "recomputed" not in _block(kc, "gwp.CH4")
    assert kc["trace"]["result"]["recomputed"] is None


def test_both_accepted_gives_the_hand_worked_figures() -> None:
    result = _run(_gas_store(), gwp=True, ef=("s1", "s2"))
    kc = _by_key(result)[GAS_KC]
    assert result["methodology_gate"]["awaiting"] == [] and result["methodology_gate"]["categories"] == {}
    assert kc["results"]["total_co2e_t"] == pytest.approx(KC_TOTAL_AR5)
    assert kc["trace"]["result"]["recomputed"] == pytest.approx(KC_TOTAL_AR5)
    assert "recomputed_awaiting" not in kc
    stl = _by_key(result)[GAS_STL]["results"]["total_co2e_t"]
    assert result["categories"]["stationary_combustion"]["total_co2e"] == pytest.approx(KC_TOTAL_AR5 + stl)
    assert result["scope_totals"]["scope1"]["total_co2e"] == pytest.approx(KC_TOTAL_AR5 + stl)


def test_scope1_source_accepted_does_not_open_scope2() -> None:
    gate = methodology_gate.gate_of(choice_from_records({"gwp": _gwp_row()}),
                                    ef_source.choice_from_records(_ef_rows("s1")))
    assert gate.for_category("stationary_combustion") == []
    assert gate.for_category("purchased_electricity_location_based") == ["ef_source_s2"]
    assert gate.for_category("fugitive_refrigerants") == []  # refrigerants read no emission factor source


def test_refrigerants_wait_only_for_the_gwp_set() -> None:
    def run(gwp: bool, ef: tuple[str, ...]) -> dict:
        store = FakeStore()
        store.add_document("R410A", "CT-S1-REFRSVC", [_refrigerant("R-410A", "2025-03-01", added=10)])
        engagement = _plain_engagement()
        engagement["methodology_gwp"] = choice_from_records({"gwp": _gwp_row()}) if gwp else no_choice()
        engagement["methodology_ef_sources"] = ef_source.choice_from_records(_ef_rows(*ef))
        return _plain_service(store).recalculate(engagement, _own)

    assert run(True, ())["categories"]["fugitive_refrigerants"] is not None
    assert run(False, ("s1", "s2"))["categories"]["fugitive_refrigerants"] is None


def test_a_line_with_only_the_company_figure_has_no_recomputed_total_not_zero() -> None:
    store = FakeStore()  # no bill for Kansas City: only the company's figure for its line
    result = _run(store, gwp=True, ef=("s1", "s2"), reported_lines={GAS_KC: 12.5})
    kc = _by_key(result)[GAS_KC]
    assert "no_evidence" in kc["flags"]
    assert kc["results"]["total_co2e_t"] is None and kc["results"]["sum_co2e_t"] is None
    if kc.get("trace"):
        assert kc["trace"]["result"]["recomputed"] is None


def test_a_trace_with_no_accepted_activity_has_empty_results() -> None:
    trace = {"steps": [{"id": "results", "blocks": [{"id": "results.sum", "recomputed": {"x": 1}}]}],
             "result": {"recomputed": 0.0, "difference": -3.0}}
    methodology_gate.empty_results(trace)
    assert "recomputed" not in trace["steps"][0]["blocks"][0]
    assert trace["result"] == {"recomputed": None, "difference": None}


def test_a_value_a_reviewer_entered_on_the_line_is_not_emptied() -> None:
    trace = {"inputs": {"gwp.R-410A": {"kind": "reviewer_entered", "recomputed": {"value": 2088, "status": "edited"}},
                        "gwp.CH4": {"kind": "reference", "recomputed": {"value": 28, "unit": "t CO2e/t",
                                                                        "status": "reference"}, "difference": 1}},
             "steps": [], "result": {"recomputed": 1.0, "difference": None}}
    methodology_gate.mask_trace(trace, ["gwp_set"])
    assert trace["inputs"]["gwp.R-410A"]["recomputed"]["value"] == 2088
    assert trace["inputs"]["gwp.CH4"] == {"kind": "reference", "recomputed": {"value": None, "unit": "t CO2e/t",
                                                                              "status": "awaiting_review"}}


# --- Q5: one GWP set per engagement ----------------------------------------------------------------------------------

def test_a_refrigerant_only_row_never_makes_a_second_set() -> None:
    only = choice_from_records({"gwp": _gwp_row("AR6", "for refrigerants")})
    assert only["supported"] is False and only["message"] == methodology_gwp.REFRIGERANT_ONLY
    assert not methodology_gwp.accepted(only)
    other = choice_from_records({"gwp": _gwp_row("AR5"), "gwp:aa11": _gwp_row("AR6", "HFCs only")})
    assert other["supported"] is False and other["message"] == methodology_gwp.KEEP_ONE_REFRIGERANT
    same = choice_from_records({"gwp": _gwp_row("AR5"), "gwp:aa11": _gwp_row("AR5", "for refrigerants")})
    assert same["supported"] and (same["set"], same["refrigerant_set"], same["refrigerant_row"]) == ("AR5", "AR5", "gwp")
    assert methodology_gwp.accepted(same)


def test_the_deprecated_refrigerant_set_field_equals_the_one_set() -> None:
    engagement = _engagement(recalculation={})
    engagement["methodology_gwp"] = choice_from_records({"gwp": _gwp_row("AR6"), "gwp:b": _gwp_row("AR6", "for R-410A")})
    result = _service(_gas_store()).recalculate(engagement, _own)
    assert (result["gwp_set"], result["gwp_refrigerant_set"]) == ("AR6", "AR6")
    assert result["gwp_refrigerant_row"] == result["gwp_row"] == "gwp"
    engagement["methodology_gwp"] = choice_from_records({"gwp": _gwp_row("AR5"), "gwp:b": _gwp_row("AR6", "for HFCs")})
    blocked = _service(_gas_store()).recalculate(engagement, _own)
    assert blocked["gwp_set"] is None and blocked["gwp_refrigerant_set"] is None and blocked["gwp_blocked"]


@pytest.mark.parametrize("gwp,ef", [(False, ()), (True, ()), (False, ("s1", "s2"))])
def test_the_workpaper_export_builds_with_every_waiting_figure_empty(gwp: bool, ef: tuple[str, ...]) -> None:
    import io

    from openpyxl import load_workbook

    from backend.app.services.workpaper_export_service import build_workbook

    store = _gas_store()
    store.add_document("R410A", "CT-S1-REFRSVC", [_refrigerant("R-410A", "2025-03-01", added=10)])
    result = _run(store, gwp=gwp, ef=ef, reported_lines={GAS_KC: 3000.0})
    book = load_workbook(io.BytesIO(build_workbook(engagement={"name": "E", "settings": {}}, recalculation=result,
                                                   register={}, items=[], exported_by="x")))
    assert book.sheetnames


def test_sustentra_ai_is_told_why_the_figures_are_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio
    import json
    from collections.abc import AsyncIterator
    from contextlib import asynccontextmanager

    from backend.app.api import recalculation as recalculation_api
    from backend.app.services import ask_tools
    from backend.app.services.ask_sustentra import Evidence, ToolCall

    result = _run(_gas_store(), gwp=False, ef=(), traces=False)

    async def get_recalculation(*_: Any, **__: Any) -> dict[str, Any]:
        return result

    class Ctx(ask_tools.Context):
        @asynccontextmanager
        async def db(self) -> AsyncIterator[Any]:
            yield None

    monkeypatch.setattr(recalculation_api, "get_recalculation", get_recalculation)
    ctx = Ctx({"id": "b339bc32-b18d-4c98-90c4-8aa645f80358", "org_id": "ea5ab819-9dcd-459e-952f-731151737987",
               "settings": {}}, None, None)  # type: ignore[arg-type]
    text = asyncio.run(ask_tools.look(ctx, ToolCall.model_validate({"tool": "get_recalculation", "arguments": {}}),
                                      Evidence()))
    assert "Awaiting Accept on Methodology review" in text
    assert "methodology_not_accepted" in text and "recomputed_awaiting" in text
    out = json.loads(text) if text.lstrip().startswith("{") else {}
    if out:
        assert "Awaiting Accept on Methodology review" in str(out.get("blocked"))


def test_a_scope1_factor_row_typed_but_not_accepted_keeps_stationary_empty() -> None:
    typed = {"factor:scope1:r": {"decision": {"status": "edited", "value": {
        "database": "EPA GHG Emission Factors Hub", "edition": "2025", "source_id": "epa_ghg_hub_2025"}}}}
    engagement = _engagement(recalculation={})
    engagement["methodology_gwp"] = choice_from_records({"gwp": _gwp_row()})
    engagement["methodology_ef_sources"] = ef_source.choice_from_records(typed)
    result = _service(_gas_store()).recalculate(engagement, _own)
    assert result["methodology_gate"]["ef_source_accepted"]["s1"] is False
    assert _by_key(result)[GAS_KC]["results"]["total_co2e_t"] is None
    assert result["categories"]["stationary_combustion"] is None and result["scope_totals"]["scope1"] is None


def test_the_rollup_waits_per_scope_so_scope1_shows_while_scope2_waits() -> None:
    result = _run(_gas_store(), gwp=True, ef=("s1",), traces=False)
    nodes = result["rollup"]["nodes"]
    assert nodes["scope1_total"]["co2e_t"] is not None and nodes["stationary_combustion_total"]["co2e_t"] is not None
    assert nodes["scope2_location_total"]["co2e_t"] is None and nodes["inventory_location_total"]["co2e_t"] is None
    assert result["scope_totals"]["scope1"] is not None and result["scope_totals"]["scope2_location"] is None


def test_waiting_totals_have_no_check_sum_and_no_counted_as_zero_note() -> None:
    import io

    from openpyxl import load_workbook

    from backend.app.services.workpaper_export_service import build_workbook

    result = _run(_gas_store(), gwp=True, ef=("s1",), traces=False)
    checks = {c["key"]: c for c in result["rollup"]["checks"]}
    waiting = checks.get("inventory_location_equals_scope_sum")
    if waiting is not None:
        assert (waiting["total"], waiting["sum"], waiting["reason"]) == (None, None, "methodology_not_accepted")
    assert all(c["total"] is None for k, c in checks.items() if k.startswith(("scope2_location", "inventory")))
    assert checks["scope1_total_equals_gas_sum"]["total"] is not None  # Scope 1 is accepted: checked as before
    zero = result["totals_counted_as_zero"]
    assert zero["scope2_location"]["counted_as_zero"] == [] and not zero["scope2_location"]["includes_counted_as_zero"]
    assert zero["inventory_location"]["counted_as_zero"] == []

    nothing = _run(_gas_store(), gwp=False, ef=(), traces=False)
    book = load_workbook(io.BytesIO(build_workbook(engagement={"name": "E", "settings": {}}, recalculation=nothing,
                                                   register={}, items=[], exported_by="x")))
    summary = [" ".join(str(c) for c in row if c is not None) for row in book["Summary"].iter_rows(values_only=True)]
    assert any("Awaiting Accept on Methodology review: Stationary combustion" in r for r in summary)
    assert not any("counted as 0" in r for r in summary if "Scope 1" in r)


def test_a_closed_gate_reads_awaiting_methodology_not_no_evidence_and_keeps_every_line() -> None:
    """17 Dec: with the gate closed the evidence was still worked. The rollup category says it waits for Accept (not
    ``no_evidence``), every calculation line is still served with its Step 1 activity, and its CO2e is empty."""

    result = _run(_gas_store(), gwp=False, ef=(), traces=False)
    stationary = result["rollup"]["categories"]["stationary_combustion"]
    assert stationary["status"] == "awaiting_methodology" and stationary["reason"] == "methodology_not_accepted"
    assert stationary["message"].startswith("Awaiting Accept on Methodology review")
    # a category with no evidence at all keeps its own word
    assert result["rollup"]["categories"]["mobile_combustion"]["status"] == "no_evidence"
    keys = {line["key"] for line in result["calculation_lines"]}
    assert {GAS_KC, GAS_STL} <= keys
    for key in (GAS_KC, GAS_STL):
        line = _by_key(result)[key]
        assert line["step1"]["total"]["quantity"] > 0 and line["step1"]["total"]["unit"]
        assert line["results"]["total_co2e_t"] is None


def test_a_closed_gate_with_no_reporting_period_still_says_awaiting_where_evidence_exists() -> None:
    """A period-blocked run produces no category figures at all, yet the gas bills are accepted evidence: the category
    waits for Methodology review (not ``no_evidence``). A category with no records is not claimed."""

    engagement = _engagement(recalculation={})
    engagement["reporting_period_start"] = engagement["reporting_period_end"] = None
    engagement["methodology_gwp"] = no_choice()
    engagement["methodology_ef_sources"] = ef_source.choice_from_records({})
    result = _service(_gas_store()).recalculate(engagement, _own)
    assert result["period_blocked"]
    categories = result["rollup"]["categories"]
    assert categories["stationary_combustion"]["status"] == "awaiting_methodology"
    # no records there: the gate does not claim them (a period-blocked run reads them as awaiting inputs)
    assert categories["mobile_combustion"]["status"] != "awaiting_methodology"
    assert categories["purchased_electricity"]["status"] != "awaiting_methodology"


def test_an_open_gate_keeps_the_statuses_as_before() -> None:
    result = _run(_gas_store(), gwp=True, ef=("s1", "s2"), traces=False)
    assert result["rollup"]["categories"]["stationary_combustion"]["status"] in ("calculated", "partial")
    assert not any(c["status"] == "awaiting_methodology" for c in result["rollup"]["categories"].values())


def _awaiting_status(lines: list[dict[str, Any]], source: str = "purchased_electricity",
                     backend: str = "purchased_electricity_location_based") -> str:
    """The rollup status a category reads when the gate is closed and only ``lines`` could say it has records."""

    response: dict[str, Any] = {"rollup": {"categories": {source: {
        "status": "no_evidence", "backend_categories": {"location": backend}}}}}
    EngagementRecalculationService._mark_awaiting_methodology(response, {backend: [methodology_gate.EF_S2]}, set(), lines)
    return response["rollup"]["categories"][source]["status"]


def _record_line(key: str = "s2:purchased_energy:electricity:fac-a", **over: Any) -> dict[str, Any]:
    return {"key": key, "counts_toward": "purchased_energy", "category": "purchased_energy",
            "level2_key": "electricity", "step1": {"rows": [{"quantity": 100.0}]}, **over}


def test_a_line_the_panel_skips_does_not_make_a_category_read_has_records() -> None:
    assert _awaiting_status([_record_line()]) == "awaiting_methodology"
    for skipped in ({"locked": True}, {"excluded_from_boundary": True}, {"share_unmapped": True}, {"key": None},
                    {"key": ""}, {"category": "biogenic"}, {"step1": {"rows": []}}):
        assert _awaiting_status([_record_line(**skipped)]) == "no_evidence", skipped
    # a skipped line next to a listed one: the listed one still counts
    assert _awaiting_status([_record_line("a", locked=True), _record_line("b")]) == "awaiting_methodology"


@pytest.mark.parametrize("name", ["Acme Carbon Factors 2031", "EPA GHG Emission Factors Hub 2023"])
def test_an_accepted_source_sustentra_does_not_have_says_so_and_calculates_nothing(name: str) -> None:
    rows = {f"{ef_source.ROW_PREFIX[s]}:x": {"decision": {"status": "accepted", "value": {"database": name}}}
            for s in ("s1", "s2")}
    engagement = _engagement(recalculation={})
    engagement["methodology_gwp"] = choice_from_records({"gwp": _gwp_row()})
    engagement["methodology_ef_sources"] = ef_source.choice_from_records(rows)
    result = _service(_gas_store()).recalculate(engagement, _own, with_traces=True)
    kc = _by_key(result)[GAS_KC]
    said = f"The accepted source “{name}” isn't one Sustentra has."
    assert kc["ef_source"]["id"] is None and kc["ef_source"]["message"] == said
    assert kc["recomputed_awaiting"]["message"] == said
    assert result["methodology_gate"]["categories"]["stationary_combustion"]["message"] == said
    assert result["methodology_gate"]["awaiting"] == ["ef_source_s1", "ef_source_s2"]  # the gate stays closed
    assert "Awaiting Accept" not in json.dumps(result, default=str)
    assert result["categories"]["stationary_combustion"] is None and result["scope_totals"]["scope1"] is None
    assert kc["results"]["total_co2e_t"] is None and set(kc["results"]["mass_t"].values()) == {None}
    assert kc["trace"]["result"]["recomputed"] is None
    assert all(n["co2e_t"] is None for n in result["rollup"]["nodes"].values())
    book = load_workbook(io.BytesIO(build_workbook(engagement={"name": "E", "settings": {}}, recalculation=result,
                                                   register={}, items=[], exported_by="x")))
    cells = " ".join(str(c.value) for sheet in book for row in sheet.iter_rows() for c in row if c.value)
    assert "Awaiting Accept" not in cells


@pytest.mark.parametrize("words, message", [
    *[(name, f"The year of the accepted source “{name}” is unclear.") for name in (
        "EPA Hub", "EPA GHG Emission Factors Hub", "GHG Emission Factors Hub (April 2024, January 2025)",
        "EPA Hub 2024 and 2025", "EPA Hub (eGRID2023)", "EPA eGRID (June 2025)")],
    *[(name, f"It isn't clear which source the accepted “{name}” means.") for name in (
        "EPA", "EPA Emission Factors", "U.S. EPA emission factors 2025", "Emission factors",
        "EPA Hub 2025 or eGRID2023", "Hub 2025 or 40 CFR 98")],
    *[(name, f"The accepted source “{name}” isn't one Sustentra has.") for name in (
        "EPA GHG Emission Factors Hub 2023", "DEFRA conversion factors 2023", "Our own factors",
        "EPA AP-42", "IPCC Emission Factor Database", "eGRID2021")],
])
def test_why_an_accepted_row_gives_no_source(words: str, message: str) -> None:
    rows = {f"{ef_source.ROW_PREFIX['s1']}:x": {"decision": {"status": "accepted", "value": {"database": words}}}}
    found = ef_source.scope_choice(rows, "s1")
    assert found["source_id"] is None and found["tables"]["stationary"]["message"] == message


def test_an_accepted_row_that_names_nothing_still_waits() -> None:
    rows = {f"{ef_source.ROW_PREFIX['s1']}:x": {"decision": {"status": "accepted", "value": {"database": "  "}}}}
    found = ef_source.scope_choice(rows, "s1")
    assert found["origin"] == "none" and found["tables"]["stationary"].get("message") is None


def test_a_gwp_set_accepted_with_no_horizon_says_to_choose_the_horizon() -> None:
    engagement = _engagement(recalculation={})
    engagement["methodology_gwp"] = choice_from_records(
        {"gwp": {"decision": {"status": "accepted", "value": {"set": "AR5", "horizon": "Not stated"}}}})
    engagement["methodology_ef_sources"] = ef_source.choice_from_records(_ef_rows("s1", "s2"))
    result = _service(_gas_store()).recalculate(engagement, _own, with_traces=True)
    said = "Choose the GWP time horizon on Methodology review."
    assert result["methodology_gate"]["awaiting"] == ["gwp_set"]
    assert result["methodology_gate"]["messages"] == [said]
    kc = _by_key(result)[GAS_KC]
    assert kc["recomputed_awaiting"]["message"] == said and kc["results"]["total_co2e_t"] is None
    served = json.dumps(result, default=str)
    assert said in served and "accept the GWP set there" not in served


def test_a_gwp_set_not_accepted_still_asks_for_the_accept() -> None:
    gate = methodology_gate.gate_of(no_choice(), ef_source.choice_from_records(_ef_rows("s1", "s2")))
    assert gate.why(methodology_gate.GWP) == methodology_gate.MESSAGES[methodology_gate.GWP]
