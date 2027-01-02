"""The company's method read from its workbook (``company_column.method``) and what it does to a line (flag 6). The two sample
workbooks are fictional; the figures below are worked by hand from their cells and the 2025 Hub's factors."""

from __future__ import annotations

import json
from typing import Any

import jsonschema
import pytest

from backend.app.services.calc_trace.company_method import UNKNOWN, CompanyMethod
from backend.app.services.company_column import column, method
from backend.app.services.company_column import values as cv
from backend.app.services.company_column.values import Found, LineLocated
from backend.tests.methodology_gate_support import ef_accepted, gwp_accepted
from backend.tests.services.calc_trace.test_calc_trace_decisions import event, line_of
from backend.tests.services.calc_trace.test_stationary_equations import SCHEMA
from backend.tests.services.company_column.test_company_column_rules import (
    GVL_DIESEL, GVL_GAS, GVL_PROPANE, IRV_DIESEL, IRV_GAS, SAMPLE_A, SAMPLE_B, located,
)
from backend.tests.services.test_calculation_lines import KC, STL, _gas
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _own
from backend.app.services.engagement_recalculation_service import EngagementRecalculationService

PROPANE = "s1:stationary:propane:fac-kc01"
T0, T1, T2, T3 = (f"2026-12-28T1{n}:00:00.000Z" for n in range(4))
EQ1, EQ2 = dict.fromkeys(cv.GASES, "eq_1"), dict.fromkeys(cv.GASES, "eq_2")


def record(line: LineLocated, at: str = T0, document: str = "WB-1") -> dict[str, Any]:
    return column.located_record(
        line, document_id=document, file_name="a.xlsx", at=at, by={"name": "Sustentra", "login": ""}, ai="off",
        read_in_part=False, level=cv.LINE)


def cells(hhv: Any = 0.091, total_unit: str = "gal", ef_unit: str = "kg/MMBtu", origin: str = "rules",
          hhv_unit: str | None = "MMBtu/gal", **more: tuple[float, str]) -> LineLocated:
    given = {"activity.total": (385.0, total_unit), "ef.CO2": (62.87, ef_unit), "ef.CH4": (0.003, ef_unit),
             "ef.N2O": (0.0006, ef_unit), **({"hhv.1": (hhv, hhv_unit)} if hhv is not None else {}), **more}
    return LineLocated({k: Found(k, v, u, "Calc", f"C{i}", str(v), origin if k.startswith("hhv") else "rules", "x")
                        for i, (k, (v, u)) in enumerate(given.items(), 1)})


def seen(line: LineLocated) -> CompanyMethod:
    return method.identify({"located": record(line), "decisions": {}})


def value_event(value_id: str, status: str, at: str, seq: int = 1, value: Any = None, unit: str = "MMBtu/gal",
                line: LineLocated | None = None, before: dict[str, Any] | None = None) -> dict[str, Any]:
    """One reviewer's move on a company value, as the decide route stores it."""

    found = (line or cells()).found.get(value_id)
    link = {"kind": "entered"} if value is not None or found is None else {
        "kind": "workbook_cell", "document_id": "WB-1", "sheet": found.sheet, "cell": found.cell}
    decision = {"status": status, "value": value if value is not None else found.value if found else None,
                "unit": unit if value is not None or found is None else found.unit, "at": at, "by": {"name": "Rita", "login": "r"}, **link}
    if status == "pending":
        decision = {"status": "pending", "at": at}
    action = {"accepted": "accept", "edited": "edit", "rejected": "reject", "pending": "revert"}[status]
    move = {"at": at, "action": action, **({"restored": "detected"} if status == "pending" else {})}
    return {"target": "company", "line_key": PROPANE, "target_id": value_id, "seq": seq, "record": {
        "decision": decision, "history": [*((before or {}).get("record", {}).get("history", [])), move]}}


def ok(line: LineLocated) -> CompanyMethod:
    """The method once a reviewer has accepted the workbook's heat content."""

    return method.identify({"located": record(line), "decisions": {
        "hhv.1": value_event("hhv.1", "accepted", T1, line=line)["record"]}})


# --- what the workbook shows ----------------------------------------------------------------------------------------
@pytest.mark.parametrize("sample", [SAMPLE_A, SAMPLE_B])
def test_the_sample_workbooks(sample: Any) -> None:
    a = located(sample)
    for key in (IRV_GAS, GVL_GAS, GVL_DIESEL):  # therms on a per-MMBtu factor; gallons on a per-gallon one
        found = seen(a.line(key))
        assert found.known and dict(found.equations) == EQ1 and found.heat is None, key
    propane = seen(a.line(GVL_PROPANE))
    assert dict(propane.equations) == EQ2 and propane.heat is not None and propane.heat.value == 0.091
    assert seen(a.line(IRV_DIESEL)) == UNKNOWN  # two heat contents, 0.1374 and 0.1371: no one value to take


def test_only_what_leaves_no_doubt() -> None:
    assert dict(seen(cells()).equations) == EQ2
    assert dict(seen(cells(hhv=None, ef_unit="kg/gal")).equations) == EQ1  # Claire, 30 Nov: no HHV is Eq. 1
    assert seen(cells(hhv=None)) == UNKNOWN  # gallons on a per-MMBtu factor with no heat content found: something is missed
    assert seen(cells(total_unit="MMBtu")) == UNKNOWN  # energy beside a heat content
    by_ai = seen(cells(origin="ai"))  # placed by Sustentra's AI: there to accept, like the rules'
    assert by_ai.heat is not None and not by_ai.heat.accepted
    factor = cells()
    factor.found["ef.CO2"] = Found("ef.CO2", 62.87, "kg/MMBtu", "Calc", "C2", "62.87", "ai", "x")
    assert seen(factor) == UNKNOWN  # any other value it placed has to be accepted first
    for unit in (None, "MBtu/gal", "MJ/gal", "Btu/lb", "Btu/gal (LHV)"):
        assert seen(cells(hhv=91000, hhv_unit=unit)) == UNKNOWN, unit
    assert seen(cells(hhv=20, hhv_unit="MMBtu/ton", total_unit="short ton")) == UNKNOWN  # short or metric: not said
    assert seen(cells(ef_unit="kg/MMBtu (LHV)")) == UNKNOWN  # a net-basis factor is never used with a gross heat content
    assert seen(cells(**{"lhv.1": (0.0843, "MMBtu/gal")})) == UNKNOWN
    assert seen(cells(**{"hhv.2": (0.092, "MMBtu/gal")})) == UNKNOWN
    assert seen(cells(**{"carbon_content": (0.8, "%")})) == UNKNOWN  # and a CO2 factor too
    missing = cells()
    del missing.found["ef.N2O"]
    assert seen(missing) == UNKNOWN
    twice = cells()
    twice.ambiguous["hhv.2"] = [("Calc", "A1"), ("Calc", "A2")]
    assert method.identify({"located": record(twice)}) == UNKNOWN
    per_gas = cells(**{"ef.CO2": (5.72, "kg/gal")})  # CO2 per gallon, the others per MMBtu: Eq. 1 and Eq. 2
    assert dict(seen(per_gas).equations) == {"CO2": "eq_1", "CH4": "eq_2", "N2O": "eq_2"}
    assert method.identify({"located": None}) == UNKNOWN


# --- what it does to a line -----------------------------------------------------------------------------------------
def propane_store(heat: Any = None) -> FakeStore:
    store = FakeStore()
    store.add_document("P1", "CT-S1-FUELQTY", [{
        **_gas(385, fuel="propane"), "activity_quantity": (385, "gal"), "activity_unit": ("gal", None),
        **({"heat_content": heat} if heat else {})}])
    return store


def run(store: FakeStore, found: CompanyMethod | None = None, **more: Any) -> dict[str, Any]:
    engagement = {"id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
                  "settings": {"facilities": [KC, STL], "recalculation": {}},
                  "methodology_gwp": gwp_accepted(), "methodology_ef_sources": ef_accepted(),
                  method.ATTACHED: {PROPANE: found} if found else {}}
    engagement.update(more.pop("engagement", {}))
    return EngagementRecalculationService(store, store, store).recalculate(engagement, _own, None, with_traces=True, **more)


def equations(line: dict[str, Any]) -> dict[str, tuple[Any, Any, Any]]:
    return {c["id"].split(":")[1]: (c["chosen"], c["chosen_by"], c.get("company")) for c in line["trace"]["choices"]
            if c["id"].startswith("equation:")}


def test_a_company_on_eq2_puts_the_line_on_eq2_with_its_own_heat_content() -> None:
    before, after = line_of(run(propane_store()), PROPANE), line_of(run(propane_store(), ok(cells(hhv=0.092))), PROPANE)
    assert before["results"]["mass_t"]["CO2"] == pytest.approx(385 * 5.72 / 1e3, rel=1e-12)  # 2.2022 t, Eq. 1
    assert after["results"]["mass_t"]["CO2"] == pytest.approx(385 * 0.092 * 62.87 / 1e3, rel=1e-12)  # 2.2268554 t, Eq. 2
    assert equations(before)["CO2"] == ("eq_1", "default", None)
    assert equations(after) == dict.fromkeys(cv.GASES, ("eq_2", "company", "eq_2"))
    used = after["trace"]["inputs"]["hhv"]["recomputed"]
    assert used["value"] == pytest.approx(0.092) and used["source"]["kind"] == "workbook_cell"
    assert not after["trace"]["inputs"]["hhv"].get("assumption")  # no sentence: the value's source says it
    assert "reviewer_decisions_applied" not in after["flags"]
    jsonschema.validate(after["trace"], SCHEMA)


def test_the_category_and_the_line_agree() -> None:
    after = run(propane_store(), ok(cells(hhv=0.092)))
    assert after["categories"]["stationary_combustion"]["total_mass_t"]["CO2"] == pytest.approx(
        line_of(after, PROPANE)["results"]["mass_t"]["CO2"], rel=1e-12)


def test_never_the_companys_equation_on_somebody_elses_heat_content() -> None:
    plain = line_of(run(propane_store()), PROPANE)["results"]
    for hhv in (91.0, 0.0091):  # Btu for MMBtu, a slip: outside the check every heat content passes
        slipped = line_of(run(propane_store(), ok(cells(hhv=hhv))), PROPANE)
        assert slipped["results"] == plain and equations(slipped)["CO2"] == ("eq_1", "default", "eq_2")


# Panel spec, stationary row 16: on Eq. 2 the recomputed heat content is the company's; the bills have no role in it.
@pytest.mark.parametrize("bill", [(0.0905, "MMBtu/gal"), (0.091, "MMBtu/gal")])
def test_an_accepted_company_heat_content_is_used_whatever_the_bills_print(bill: tuple[float, str]) -> None:
    line = line_of(run(propane_store(bill), ok(cells(hhv=0.095))), PROPANE)
    assert line["results"]["mass_t"]["CO2"] == pytest.approx(385 * 0.095 * 62.87 / 1e3, rel=1e-12)  # 2.29947 t
    assert equations(line) == dict.fromkeys(cv.GASES, ("eq_2", "company", "eq_2"))
    used = line["trace"]["inputs"]["hhv"]["recomputed"]
    assert used["value"] == pytest.approx(0.095) and used["source"]["kind"] == "workbook_cell"
    jsonschema.validate(line["trace"], SCHEMA)
    # until it is accepted it moves nothing, and is still there to accept
    waiting = line_of(run(propane_store(bill), seen(cells(hhv=0.095))), PROPANE)
    assert waiting["results"] == line_of(run(propane_store(bill)), PROPANE)["results"]
    assert awaits(waiting) == {"hhv.1"}


def test_a_heat_content_or_a_pick_the_reviewer_made_on_the_line_still_wins() -> None:
    bill = (0.0905, "MMBtu/gal")
    picked = event(PROPANE, "choice|hhv_source|", "edited", "bill")
    line = line_of(run(propane_store(bill), ok(cells(hhv=0.095)), line_decisions=[picked]), PROPANE)
    assert line["results"]["mass_t"]["CO2"] == pytest.approx(385 * 0.0905 * 62.87 / 1e3, rel=1e-12)
    typed = event(PROPANE, "input|hhv|recomputed", "edited", 0.093)
    line = line_of(run(propane_store(bill), ok(cells(hhv=0.095)), line_decisions=[typed]), PROPANE)
    assert line["results"]["mass_t"]["CO2"] == pytest.approx(385 * 0.093 * 62.87 / 1e3, rel=1e-12)


@pytest.mark.parametrize("second", [(91, "MMBtu/gal"), (0.12, "MMBtu/gal")])
def test_a_bill_heat_content_that_cannot_be_the_default_takes_the_typical_one_for_that_bill_only(second: Any) -> None:
    store = propane_store((0.0905, "MMBtu/gal"))
    store.add_document("P2", "CT-S1-FUELQTY", [{**_gas(200, fuel="propane"), "activity_quantity": (200, "gal"),
                                               "activity_unit": ("gal", None), "heat_content": second}])
    chosen = event(PROPANE, "choice|equation:CO2|", "edited", "eq_2")
    chosen["record"]["decision"]["basis"] = json.dumps({"eq2_typical_hhv": True})  # picked on today's Eq. 2
    line = line_of(run(store, line_decisions=[chosen]), PROPANE)
    assert line["results"]["mass_t"]["CO2"] == pytest.approx((385 * 0.0905 + 200 * 0.091) * 62.87 / 1e3, rel=1e-9)  # 3.334782
    assert "P2.pdf" in line["trace"]["inputs"]["hhv"]["assumption"]


def mixed_store(fuel: str, first: tuple[float, str], second: tuple[float, str]) -> FakeStore:
    store = FakeStore()
    for name, (quantity, unit) in (("M1", first), ("M2", second)):
        store.add_document(name, "CT-S1-FUELQTY", [{**_gas(quantity, fuel=fuel), "activity_quantity": (quantity, unit),
                                                    "activity_unit": (unit, None)}])
    return store


def adds_up(response: dict[str, Any], key: str) -> float:
    """Step 3 as shown, the line, its trace and Results are one figure."""

    line = line_of(response, key)
    shown = sum(b["recomputed"]["result"]["value"] * {"CO2": 1, "CH4": 28, "N2O": 265}[b["id"].split(".")[1][:3]]
                for s in line["trace"]["steps"] for b in s["blocks"] if b["id"].startswith("emissions."))
    total = line["results"]["total_co2e_t"]
    for found in (shown, line["trace"]["result"]["recomputed"], response["scope_totals"]["scope1"]["total_co2e"],
                  sum(g["co2e_t"] for g in line["step3"]["gases"])):
        assert found == pytest.approx(total, rel=1e-9)
    return total


def test_a_line_in_volume_and_energy_totals_the_parts_as_shown() -> None:
    response = run(mixed_store("propane", (385, "gal"), (50, "MMBtu")), ok(cells(hhv=0.095)))
    assert adds_up(response, PROPANE) == pytest.approx(
        (385 * 0.095 + 50) * (62.87 + 0.003 * 28 + 0.0006 * 265) / 1e3, rel=1e-9)
    assert response["scope_totals"]["scope1"]["mass_t"]["CO2"] == pytest.approx(5.44297025, rel=1e-9)


def test_an_applied_pick_on_a_part_adds_up_too() -> None:
    picked = event(PROPANE, "choice|equation:CO2#propane.gal|", "edited", "eq_2")
    picked["record"]["decision"]["basis"] = json.dumps({"eq2_typical_hhv": True, "named": True})
    response = run(mixed_store("propane", (385, "gal"), (50, "MMBtu")), line_decisions=[picked])
    assert adds_up(response, PROPANE) > 0
    assert line_of(response, PROPANE)["decisions"]["applied"]


@pytest.mark.parametrize("option", ["eq_2", "eq_3"])  # eq_2 with no basis waits to be confirmed; eq_3 is not available
def test_a_pick_on_a_part_that_is_refused_does_not_move_the_total(option: str) -> None:
    store = mixed_store("propane", (385, "gal"), (50, "MMBtu"))
    plain = adds_up(run(store, ok(cells(hhv=0.095))), PROPANE)
    refused = event(PROPANE, "choice|equation:CO2#propane.gal|", "edited", option)
    response = run(store, ok(cells(hhv=0.095)), line_decisions=[refused])
    assert adds_up(response, PROPANE) == pytest.approx(plain, rel=1e-12)
    assert line_of(response, PROPANE)["decisions"]["not_applied"]


def test_nothing_is_calculated_before_the_source_and_the_gwp_are_accepted() -> None:
    from backend.app.services import ef_source
    from backend.app.services.methodology_gwp import no_choice

    for waiting in ({"methodology_ef_sources": ef_source.no_choice()}, {"methodology_gwp": no_choice()}):
        line = line_of(run(propane_store(), ok(cells()), engagement=waiting), PROPANE)
        assert (line["results"] or {}).get("total_co2e_t") is None


def test_a_reviewers_equation_wins() -> None:
    chosen = event(PROPANE, "choice|equation:CO2|", "edited", "eq_1")
    line = line_of(run(propane_store(), ok(cells(hhv=0.092)), line_decisions=[chosen]), PROPANE)
    assert line["results"]["mass_t"]["CO2"] == pytest.approx(385 * 5.72 / 1e3, rel=1e-12)


def test_an_eq1_company_moves_nothing() -> None:
    store = FakeStore()
    store.add_document("G", "CT-S1-FUELQTY", [{**_gas(650000), "activity_quantity": (650000, "therm")}])
    key = "s1:stationary:natural-gas:fac-kc01"
    plain = run(store)
    after = run(store, engagement={method.ATTACHED: {key: seen(located(SAMPLE_A).line(IRV_GAS))}})
    assert after["categories"] == plain["categories"]
    assert line_of(after, key)["results"] == line_of(plain, key)["results"]
    unit = next(c for c in line_of(after, key)["trace"]["choices"] if c["id"] == "unit_conversion")
    assert (unit["chosen"], unit["chosen_by"], unit["company"]) == ("therm_to_mmbtu", "company", "therm_to_mmbtu")


# --- the heat content moves a figure only once it is accepted (3B) ---------------------------------------------------------
def awaits(line: dict[str, Any]) -> set[Any]:
    return {c.get("company_awaits") for c in line["trace"]["choices"] if c["id"].startswith("equation:")}


@pytest.mark.parametrize("hhv", [0.18, 0.091])  # 0.18: a typo, inside the 0.5x to 2x check; it gave 4.3737 t
def test_an_unaccepted_heat_content_is_offered_and_moves_nothing(hhv: float) -> None:
    plain, line = line_of(run(propane_store()), PROPANE), line_of(run(propane_store(), seen(cells(hhv=hhv))), PROPANE)
    assert line["results"] == plain["results"]
    assert line["results"]["total_co2e_t"] == pytest.approx(2.2102, abs=5e-5)
    assert equations(line) == dict.fromkeys(cv.GASES, ("eq_1", "default", "eq_2")) and awaits(line) == {"hhv.1"}
    jsonschema.validate(line["trace"], SCHEMA)
    after = line_of(run(propane_store(), ok(cells(hhv=hhv))), PROPANE)
    assert after["results"]["mass_t"]["CO2"] == pytest.approx(385 * hhv * 62.87 / 1e3, rel=1e-12) and awaits(after) == {None}
    assert not after["trace"]["inputs"]["hhv"].get("assumption")  # no sentence: the value's source says it


def test_a_btu_workbook_reaches_the_same_figure() -> None:
    line = cells(hhv=91000, hhv_unit="Btu/gal")
    assert awaits(line_of(run(propane_store(), seen(line)), PROPANE)) == {"hhv.1"}
    after = line_of(run(propane_store(), ok(line)), PROPANE)
    assert after["results"]["mass_t"]["CO2"] == pytest.approx(385 * 0.091 * 62.87 / 1e3, rel=1e-12)
    assert after["trace"]["inputs"]["hhv"]["recomputed"]["value"] == pytest.approx(0.091)
    assert not after["trace"]["inputs"]["hhv"].get("assumption")  # no sentence: the value's source says it
    thousand = ok(cells(hhv=91, hhv_unit="kBtu/gal"))
    assert line_of(run(propane_store(), thousand), PROPANE)["results"] == after["results"]


def test_nothing_waits_where_accepting_would_change_nothing() -> None:
    gone = method.replace(seen(cells()), offers=False)
    for found, store in ((seen(cells(hhv=91.0)), propane_store()), (gone, propane_store())):
        assert awaits(line_of(run(store, found), PROPANE)) == {None}
    # with bills that say the same, accepting the company's names its method
    assert awaits(line_of(run(propane_store((0.091, "MMBtu/gal")), seen(cells())), PROPANE)) == {"hhv.1"}


def test_a_rejected_heat_content_goes_from_every_record_of_the_line() -> None:
    line = cells(**{"hhv.2": (0.091, "MMBtu/gal")})
    rejected = {"hhv.1": value_event("hhv.1", "rejected", T1, line=line)["record"]}
    assert method.identify({"located": record(line), "decisions": rejected}) == UNKNOWN
    accepted = {"hhv.1": value_event("hhv.1", "accepted", T1, line=line)["record"]}
    found = method.identify({"located": record(line), "decisions": accepted})
    assert found.heat is not None and found.heat.accepted
    typed = {"hhv.1": value_event("hhv.1", "edited", T1, value=0.092)["record"]}
    assert method.identify({"located": record(line), "decisions": typed}) == UNKNOWN  # 0.092 and 0.091: no one value


# --- a line already decided on (3A) ------------------------------------------------------------------------------------
def read_at(at: str, line: LineLocated | None = None, seq: int = 1, document: str = "WB-1") -> dict[str, Any]:
    return {"target": "company", "line_key": PROPANE, "target_id": "located", "seq": seq,
            "record": record(line or cells(), at=at, document=document)}


def decided(at: str, *moves: tuple[str, str], status: str = "accepted") -> list[dict[str, Any]]:
    history = [{"at": t, "action": a, **({"restored": "empty"} if a == "revert" else {})} for t, a in moves or ((at, "accept"),)]
    return [{"line_key": PROPANE, "stream": "input|share|recomputed", "record": {
        "decision": {"status": status, "at": at}, "history": history}}]


def heat_of(events: list[dict[str, Any]], line_events: list[dict[str, Any]], signed: dict[str, str]) -> Any:
    found = method.in_force(events, line_events, signed).get(PROPANE)
    return None if found is None or found.heat is None else (found.heat.value, found.heat.accepted)


def test_a_line_decided_on_or_signed_before_the_workbook_was_read_does_not_move() -> None:
    events = [read_at(T1), value_event("ef.CO2", "accepted", T2)]
    assert heat_of(events, [], {}) == (0.091, False)
    assert method.in_force(events, decided(T0), {}) == {} and method.in_force(events, [], {PROPANE: T0}) == {}
    assert method.in_force(events, decided(T3, (T0, "accept"), (T3, "edit")), {}) == {}  # decided again since
    assert heat_of(events, decided(T0, status="pending"), {}) == (0.091, False)  # reverted: no decision stands
    # taken back in full, then decided again with the company's method on the line: it counts from then
    assert heat_of(events, decided(T3, (T0, "accept"), (T1, "revert"), (T3, "accept")), {}) == (0.091, False)
    # a reviewer who accepts the heat content after that says what the line is to be worked with
    assert heat_of([read_at(T1), value_event("hhv.1", "accepted", T2)], [], {PROPANE: T0}) == (0.091, True)


def test_a_later_unrelated_accept_changes_nothing_on_a_signed_line() -> None:
    typed = value_event("hhv.1", "edited", T1, value=0.095)
    events = [read_at(T0), typed]
    assert heat_of(events, [], {PROPANE: T2}) == (0.095, True)
    events.append(value_event("ef.CO2", "accepted", T3))
    assert heat_of(events, [], {PROPANE: T2}) == (0.095, True)  # it went back to the workbook's 0.091
    shown = line_of(run(propane_store(), method.in_force(events, [], {PROPANE: T2})[PROPANE]), PROPANE)
    assert shown["results"]["mass_t"]["CO2"] == pytest.approx(385 * 0.095 * 62.87 / 1e3, rel=1e-12)
    assert not shown["trace"]["inputs"]["hhv"].get("assumption")  # no sentence: the value's source says it


def test_a_rejected_heat_content_does_not_come_back_into_force() -> None:
    events = [read_at(T0), value_event("hhv.1", "rejected", T1)]
    assert method.in_force(events, [], {PROPANE: T2}) == {}
    events.append(value_event("ef.CO2", "accepted", T3))
    assert method.in_force(events, [], {PROPANE: T2}) == {} and method.in_force(events, [], {}) == {}


def test_what_is_read_after_the_signature_does_not_reach_the_line() -> None:
    first = value_event("hhv.1", "accepted", T1)
    later = read_at(T3, cells(hhv=0.093, ef_unit="kg/gal"), seq=2, document="WB-2")
    assert heat_of([read_at(T0), first, later], [], {PROPANE: T2}) == (0.091, True)


def figure(events: list[dict[str, Any]], line_events: list[dict[str, Any]], signed: dict[str, str]) -> float:
    found = method.in_force(events, line_events, signed).get(PROPANE)
    return line_of(run(propane_store(), found), PROPANE)["results"]["total_co2e_t"]


@pytest.mark.parametrize("line_events, signed", [([], {PROPANE: T2}), (decided(T2), {}), (decided(T2), {PROPANE: T2})])
def test_a_reviewers_own_move_on_the_heat_content_reaches_a_line_already_decided_on(
        line_events: list[dict[str, Any]], signed: dict[str, str]) -> None:
    """The reviewer's case: 0.18 accepted by mistake gives 4.3737 t; it has to be possible to put right."""

    typo = cells(hhv=0.18)
    accepted = value_event("hhv.1", "accepted", T1, line=typo)
    events = [read_at(T0, typo), accepted]
    eq1 = pytest.approx(2.21021185, rel=1e-9)
    assert figure(events, line_events, signed) == pytest.approx(4.3737, abs=5e-5)
    assert figure([*events, value_event("ef.CO2", "accepted", T3, line=typo)], line_events, signed) == pytest.approx(
        4.3737, abs=5e-5)
    edited = value_event("hhv.1", "edited", T3, seq=2, value=0.091, before=accepted)
    assert figure([*events, edited], line_events, signed) == pytest.approx(2.211163955, rel=1e-9)
    reverted = value_event("hhv.1", "pending", T3, seq=2, before=accepted)
    assert figure([*events, reverted], line_events, signed) == eq1
    waiting = method.in_force([*events, reverted], line_events, signed)[PROPANE]
    assert awaits(line_of(run(propane_store(), waiting), PROPANE)) == {"hhv.1"}  # there to accept again, and that moves it
    again = value_event("hhv.1", "accepted", "2026-12-28T14:00:00.000Z", seq=3, line=typo, before=reverted)
    assert figure([*events, reverted, again], line_events, signed) == pytest.approx(4.3737, abs=5e-5)
    rejected = value_event("hhv.1", "rejected", "2026-12-28T14:00:00.000Z", seq=3, line=typo, before=reverted)
    assert figure([*events, reverted, rejected], line_events, signed) == eq1


def test_what_a_held_line_offers_is_what_can_be_accepted_now() -> None:
    old, new = read_at(T0), read_at(T3, cells(hhv=0.092), seq=2, document="WB-2")
    assert heat_of([old, new], [], {PROPANE: T1}) == (0.092, False)
    none = method.in_force([old, read_at(T3, cells(hhv=None), seq=2)], [], {PROPANE: T1})[PROPANE]
    assert not none.offers and awaits(line_of(run(propane_store(), none), PROPANE)) == {None}


# --- a workbook that no longer counts (3C) ------------------------------------------------------------------------------
@pytest.mark.parametrize("why", ["withdrawn", "duplicate", "superseded"])
def test_a_workbook_set_aside_shows_no_method_even_on_a_signed_line(why: str) -> None:
    every = [value_event(v, "accepted", T1) for v in ("hhv.1", "activity.total", "ef.CO2", "ef.CH4", "ef.N2O")]
    events = [read_at(T0), *every]
    assert PROPANE in method.moving(method.in_force(events, [], {PROPANE: T2}))
    gone = column.counted(events, {"WB-1": why})
    assert method.in_force(gone, [], {}) == {} and method.in_force(gone, [], {PROPANE: T2}) == {}
    # the workbook that replaced it is read: its own values count, to be accepted
    new = [*events, read_at(T3, cells(hhv=0.092), seq=2, document="WB-2")]
    assert heat_of(column.counted(new, {"WB-1": why}), [], {}) == (0.092, False)


def test_only_an_accepted_heat_content_moves_a_figure() -> None:
    assert method.moving({PROPANE: seen(cells())}) == {} and PROPANE in method.moving({PROPANE: ok(cells())})
    coal = LineLocated({k: v for k, v in cells(hhv=None, ef_unit="kg/gal", carbon_content=(0.8, "%")).found.items()
                        if k != "ef.CO2"})
    carbon = seen(coal)  # a carbon content nobody accepted: Eq. 3 for CO2, and no figure moves
    assert carbon.equation("CO2") == "eq_3" and method.moving({PROPANE: carbon}) == {}
    assert line_of(run(propane_store(), carbon), PROPANE)["results"] == line_of(run(propane_store()), PROPANE)["results"]


# --- a lower heating value accepted while it was still read as an HHV ------------------------------------------------------
def staging_read(line: LineLocated, at: str = T0) -> dict[str, Any]:
    """A read as the older rules stored it: no reader version, a lower value offered as ``hhv.1``."""

    found = read_at(at, line)
    del found["record"]["reader"]
    return found


def reread_as_lower(old: LineLocated, at: str = T3) -> dict[str, Any]:
    """The same workbook read again: the cell that was ``hhv.1`` is ``lhv.1``."""

    found = dict(old.found)
    found["lhv.1"] = Found("lhv.1", found["hhv.1"].value, found["hhv.1"].unit, "Calc", found["hhv.1"].cell,
                           found["hhv.1"].quote, "rules", "x")
    del found["hhv.1"]
    return read_at(at, LineLocated(found), seq=2)


def moved(value_id: str, status: str, old: LineLocated, value: Any = None) -> dict[str, Any]:
    """A reviewer's move as the decide route stores it, the suggestion it was made on kept beside it."""

    out = value_event(value_id, status, T1, value=value, line=old)
    out["record"]["suggestion"] = record(old)["found"].get(value_id)
    return out


EARLIER = {
    "accepted and signed": (("hhv.1",), None, False, True),
    "all accepted and signed": (("activity.total", "hhv.1", "ef.CO2", "ef.CH4", "ef.N2O"), None, False, True),
    "Eq. 2 chosen": (("hhv.1",), None, True, False),
    "Eq. 2 chosen and signed": (("hhv.1",), None, True, True),
    "accepted only": (("hhv.1",), None, False, False),
    "edited only": ((), 0.085, False, False),
}


@pytest.mark.parametrize("case", EARLIER)
def test_an_earlier_accept_of_a_lower_value_is_never_used(case: str) -> None:
    accepted, typed, chosen, signed = EARLIER[case]
    old = cells(hhv=0.084)
    moves = [moved(v, "accepted", old) for v in accepted]
    if typed is not None:
        moves.append(moved("hhv.1", "edited", old, value=typed))
    line_events, signatures = decided(T2) if chosen else [], {PROPANE: T2} if signed else {}
    for events in ([staging_read(old), *moves], [reread_as_lower(old), *moves]):  # the first open, then read again
        found = method.in_force(column.counted(events, {}), line_events, signatures).get(PROPANE)
        assert found is None or found.heat is None
        assert method.moving({PROPANE: found} if found else {}) == {}


def test_an_earlier_accept_of_a_lower_value_is_not_shown_beside_it() -> None:
    old = cells(hhv=0.084)
    for move in (moved("hhv.1", "accepted", old), moved("hhv.1", "edited", old, value=0.085)):
        state = column.by_line(column.counted([reread_as_lower(old), move], {}))[PROPANE]
        heats = [v["id"] for v in column.company_values(state, None, None, 0.0, levels=(cv.LINE,))
                 if v["id"].startswith(("hhv.", "lhv."))]
        assert heats == ["lhv.1"]


def test_an_earlier_accept_of_a_higher_value_counts_once_the_workbook_is_read_again() -> None:
    old = cells(hhv=0.091)
    move = moved("hhv.1", "accepted", old)
    for line_events, signatures in (([], {}), ([], {PROPANE: T2}), (decided(T2), {})):
        assert heat_of([staging_read(old), move], line_events, signatures) is None  # not yet told apart from a lower one
        assert heat_of([staging_read(old), move, read_at(T3, old, seq=2)], line_events, signatures) == (0.091, True)


def test_what_the_ai_had_as_a_higher_value_is_kept_as_the_lower_one_it_is() -> None:
    before = record(cells(hhv=0.084, origin="ai"))
    again = column.with_ai_answers(record(LineLocated({**cells(hhv=None).found, "lhv.1": Found(
        "lhv.1", 0.084, "MMBtu/gal", "Calc", cells(hhv=0.084).found["hhv.1"].cell, "0.084", "rules", "x")})), before)
    assert "hhv.1" not in again["found"] and list(k for k in again["found"] if k.startswith("lhv.")) == ["lhv.1"]
    # not placed by the rules at all, on a sheet or under a header that says lower: kept, as a lower value
    bare = record(cells(hhv=None))
    again = column.with_ai_answers(bare, before, lower=lambda sheet, cell: True)
    assert "hhv.1" not in again["found"] and again["found"]["lhv.1"]["value"] == 0.084
    assert "lhv.1" not in again["not_found"]
    assert "hhv.1" in column.with_ai_answers(record(cells(hhv=None)), before)["found"]


@pytest.mark.parametrize("stream, value, unit", [("input|hhv|recomputed", 0.093, "MMBtu/gal"),
                                                 ("choice|hhv_source|", "bill", None)])
@pytest.mark.parametrize("theirs", [None, 0.095])
def test_a_heat_content_undone_on_a_mixed_line_leaves_the_total_it_had(stream: str, value: Any, unit: Any,
                                                                      theirs: float | None) -> None:
    store = mixed_store("propane", (385, "gal"), (50, "MMBtu"))
    store.add_document("M3", "CT-S1-FUELQTY", [{**_gas(100, fuel="propane"), "activity_quantity": (100, "gal"),
                                               "activity_unit": ("gal", None), "heat_content": (0.0905, "MMBtu/gal")}])
    column = ok(cells(hhv=theirs)) if theirs else None
    plain = adds_up(run(store, column), PROPANE)
    undone = event(PROPANE, stream, "pending", None, unit)
    assert adds_up(run(store, column, line_decisions=[undone]), PROPANE) == pytest.approx(plain, rel=1e-12)


def test_a_heat_content_typed_before_parts_were_named_counts_in_the_total_too() -> None:
    typed = event(PROPANE, "input|hhv|recomputed", "edited", 0.093, "MMBtu/gal")
    store = mixed_store("propane", (385, "gal"), (50, "MMBtu"))
    response = run(store, ok(cells(hhv=0.095)), line_decisions=[typed])
    assert adds_up(response, PROPANE) == pytest.approx(
        (385 * 0.093 + 50) * (62.87 + 0.003 * 28 + 0.0006 * 265) / 1e3, rel=1e-9)
