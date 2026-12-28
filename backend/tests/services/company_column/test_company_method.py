"""The company's method read from its workbook (``company_column.method``) and what it does to a line (flag 6). The two sample
workbooks are fictional; the figures below are worked by hand from their cells and the 2025 Hub's factors."""

from __future__ import annotations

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


def record(line: LineLocated, at: str = T0, before: dict[str, Any] | None = None, document: str = "WB-1") -> dict[str, Any]:
    return method.carry(before, column.located_record(
        line, document_id=document, file_name="a.xlsx", at=at, by={"name": "Sustentra", "login": ""}, ai="off",
        read_in_part=False, level=cv.LINE))


def cells(hhv: Any = 0.091, total_unit: str = "gal", ef_unit: str = "kg/MMBtu", origin: str = "rules",
          **more: tuple[float, str]) -> LineLocated:
    given = {"activity.total": (385.0, total_unit), "ef.CO2": (62.87, ef_unit), "ef.CH4": (0.003, ef_unit),
             "ef.N2O": (0.0006, ef_unit), **({"hhv.1": (hhv, "MMBtu/gal")} if hhv is not None else {}), **more}
    return LineLocated({k: Found(k, v, u, "Calc", f"C{i}", str(v), origin if k.startswith("hhv") else "rules", "x")
                        for i, (k, (v, u)) in enumerate(given.items(), 1)})


def seen(line: LineLocated) -> CompanyMethod:
    return method.identify({"located": record(line), "decisions": {}})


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
    assert seen(cells(origin="ai")) == UNKNOWN  # placed by Sustentra's AI, accepted by nobody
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
    before, after = line_of(run(propane_store()), PROPANE), line_of(run(propane_store(), seen(cells(hhv=0.092))), PROPANE)
    assert before["results"]["mass_t"]["CO2"] == pytest.approx(385 * 5.72 / 1e3, rel=1e-12)  # 2.2022 t, Eq. 1
    assert after["results"]["mass_t"]["CO2"] == pytest.approx(385 * 0.092 * 62.87 / 1e3, rel=1e-12)  # 2.2268554 t, Eq. 2
    assert equations(before)["CO2"] == ("eq_1", "default", None)
    assert equations(after) == dict.fromkeys(cv.GASES, ("eq_2", "company", "eq_2"))
    used = after["trace"]["inputs"]["hhv"]["recomputed"]
    assert used["value"] == pytest.approx(0.092) and used["source"]["kind"] == "workbook_cell"
    assert "company's workbook" in after["trace"]["inputs"]["hhv"]["assumption"]
    assert "reviewer_decisions_applied" not in after["flags"]
    jsonschema.validate(after["trace"], SCHEMA)


def test_the_category_and_the_line_agree() -> None:
    after = run(propane_store(), seen(cells(hhv=0.092)))
    assert after["categories"]["stationary_combustion"]["total_mass_t"]["CO2"] == pytest.approx(
        line_of(after, PROPANE)["results"]["mass_t"]["CO2"], rel=1e-12)


def test_never_the_companys_equation_on_somebody_elses_heat_content() -> None:
    plain = line_of(run(propane_store()), PROPANE)["results"]
    for hhv in (91.0, 0.0091):  # Btu for MMBtu, a slip: outside the check every heat content passes
        slipped = line_of(run(propane_store(), seen(cells(hhv=hhv))), PROPANE)
        assert slipped["results"] == plain and equations(slipped)["CO2"] == ("eq_1", "default", "eq_2")
    # bills with an accepted heat content that is not the company's: which one is not specified, so nothing changes
    bill = (0.0905, "MMBtu/gal")
    differs = line_of(run(propane_store(bill), seen(cells())), PROPANE)
    assert differs["results"] == line_of(run(propane_store(bill)), PROPANE)["results"]
    same = line_of(run(propane_store((0.091, "MMBtu/gal")), seen(cells())), PROPANE)
    assert equations(same)["CO2"] == ("eq_2", "company", "eq_2")
    assert same["trace"]["inputs"]["hhv"]["recomputed"]["source"]["kind"] == "document"  # the bill's, which says the same


def test_nothing_is_calculated_before_the_source_and_the_gwp_are_accepted() -> None:
    from backend.app.services import ef_source
    from backend.app.services.methodology_gwp import no_choice

    for waiting in ({"methodology_ef_sources": ef_source.no_choice()}, {"methodology_gwp": no_choice()}):
        line = line_of(run(propane_store(), seen(cells()), engagement=waiting), PROPANE)
        assert (line["results"] or {}).get("total_co2e_t") is None


def test_a_reviewers_equation_wins() -> None:
    chosen = event(PROPANE, "choice|equation:CO2|", "edited", "eq_1")
    line = line_of(run(propane_store(), seen(cells(hhv=0.092)), line_decisions=[chosen]), PROPANE)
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


# --- a line already decided on ----------------------------------------------------------------------------------------
def company_events(rec: dict[str, Any], **decided: Any) -> list[dict[str, Any]]:
    return [{"target": "company", "line_key": PROPANE, "target_id": "located", "record": rec},
            *({"target": "company", "line_key": PROPANE, "target_id": k, "record": v} for k, v in decided.items())]


def decided(at: str, status: str = "accepted", first: str | None = None) -> list[dict[str, Any]]:
    return [{"line_key": PROPANE, "stream": "input|share|recomputed", "record": {
        "decision": {"status": status, "at": at}, "history": [{"at": first or at, "action": status}]}}]


def test_a_line_decided_on_or_signed_before_the_workbook_was_read_does_not_move() -> None:
    events = company_events(record(cells(), at=T1))
    assert PROPANE in method.in_force(events, [], {})
    assert method.in_force(events, decided(T0), {}) == {}
    assert method.in_force(events, [], {PROPANE: T0}) == {}
    assert method.in_force(events, decided(T3, first=T0), {}) == {}  # decided again since: still the reviewer's line
    assert PROPANE in method.in_force(events, decided(T0, status="pending"), {})  # reverted: no decision stands
    assert PROPANE in method.in_force(events, decided(T2), {PROPANE: T2})  # decided with the company's method on it


def test_a_line_decided_on_keeps_the_method_it_had_when_the_workbook_is_replaced() -> None:
    first = record(cells(hhv=0.091), at=T0)
    second = record(cells(hhv=None, ef_unit="kg/gal"), at=T2, before=first, document="WB-2")
    events = company_events(second)
    assert dict(method.in_force(events, [], {})[PROPANE].equations) == EQ1
    kept = method.in_force(events, decided(T1), {})[PROPANE]
    assert dict(kept.equations) == EQ2 and kept.heat is not None and dict(kept.heat.source)["document_id"] == "WB-1"
    again = record(cells(hhv=0.091), at=T3, before=first)  # the same method read again: since when it was first read
    assert again[method.SINCE] == T0 and method.EARLIER not in again


def test_a_reviewers_own_company_value_after_the_line_was_decided_leaves_the_line() -> None:
    edited = {"hhv.1": {"decision": {"status": "edited", "value": 0.093, "unit": "MMBtu/gal", "at": T2, "kind": "entered",
                                     "by": {"name": "Rita"}}}}
    events = company_events(record(cells(), at=T0), **edited)
    now, before = method.in_force(events, [], {})[PROPANE], method.in_force(events, decided(T1), {})[PROPANE]
    assert now.heat is not None and now.heat.value == 0.093 and before.heat is not None and before.heat.value == 0.091


