"""The company column as the panel shows it, and the reviewer's moves on it (BE-11c): statuses, the link to the cell,
the cell check at confirm time, revert, and the comparison with the recomputed value against the tolerance."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from backend.app.services.company_column import column
from backend.app.services.company_column import values as cv
from backend.app.services.company_column.values import Found, LineLocated
from backend.app.services.request_service import Actor
from backend.app.services.review_field import ReviewConflict, ReviewInvalid

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)
ACTOR = Actor(user_id="U-1", name="Rita Reviewer", login="rita@example.test")
CELLS = {("DOC-1", "Calc", "C25"): "IRV", ("DOC-1", "Calc", "G25"): "33599.33", ("DOC-1", "Calc", "G26"): "805", ("DOC-1", "Calc", "M29"): "0.6",
         ("DOC-1", "EF", "D5"): "53.06"}


def read(document_id: str, sheet: str, cell: str) -> str | None:
    return CELLS.get((document_id, sheet, cell))


def located(found: dict[str, Found], ambiguous: dict[str, list[tuple[str, str]]] | None = None) -> dict[str, Any]:
    return column.located_record(LineLocated(found, ambiguous or {}), document_id="DOC-1", file_name="calc.xlsx",
                                 at="2026-12-04T12:00:00.000Z", by={"name": "Rita", "login": "r"}, ai="off",
                                 read_in_part=False, level=cv.LINE)


TOTAL = Found("activity.total", 33599.33, "therm", "Calc", "G25", "33599.33", "rules", "the line's activity total")
SHARE = Found("share", 0.6, "fraction", "Calc", "M29", "0.6", "rules", "the line's consolidated share")
EF = Found("ef.CO2", 53.06, "kg/MMBtu", "EF", "D5", "53.06", "rules", "factor table", (("Calc", "M4"),))


def trace() -> dict[str, Any]:
    """The recomputed side as a stationary trace carries it (only what the comparisons read)."""

    return {"panel": "stationary",
            "inputs": {"activity.total": {"recomputed": {"value": 33600.0, "unit": "therm"}},
                       "share": {"recomputed": {"value": 60.0, "unit": "%"}},
                       "ef.CO2": {"recomputed": {"value": 5.306, "unit": "kg/therm"}},
                       "ef2.CO2": {"recomputed": {"value": 53.06, "unit": "kg/MMBtu"}}},
            "steps": [], "result": {"recomputed": 171.6, "unit": "t CO2e"}}


def decide(record: dict[str, Any], value_id: str, action: str, **kw: Any) -> dict[str, Any]:
    spec = cv.spec(value_id, cv.LINE)
    assert spec is not None
    return column.decide(record, spec, action, read_cell=read, actor=ACTOR, now=NOW, **kw)


def by_id(values: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {v["id"]: v for v in values}


def test_statuses_before_any_decision() -> None:
    never = by_id(column.company_values(None, None, trace(), 5.0))
    assert never["activity.total"]["status"] == "not_searched" and never["gwp.CO2"]["level"] == "engagement"
    state = {"located": located({"activity.total": TOTAL}, {"total": [("Calc", "Q1"), ("Calc", "Q2")]}),
             "decisions": {}}
    shown = by_id(column.company_values(state, None, trace(), 5.0))
    assert shown["activity.total"]["status"] == "suggested" and shown["activity.total"]["value"] is None
    assert shown["activity.total"]["suggestion"]["source"] == {
        "kind": "workbook_cell", "document_id": "DOC-1", "sheet": "Calc", "cell": "G25", "quote": "33599.33",
        "file_name": "calc.xlsx"}
    assert "comparison" not in shown["activity.total"]  # a suggestion is not yet the company's value
    assert shown["mass.CO2"]["status"] == "not_found"
    assert shown["total"]["ambiguous"] == [{"sheet": "Calc", "cell": "Q1"}, {"sheet": "Calc", "cell": "Q2"}]


def test_accept_links_the_cell_after_reading_it_again_and_compares_against_the_tolerance() -> None:
    state = {"located": located({"activity.total": TOTAL}), "decisions": {}}
    record = column.seeded(None, "activity.total", state["located"])
    accepted = decide(record, "activity.total", "accept")
    assert accepted["decision"] | {"by": None, "at": None} == {
        "status": "accepted", "value": 33599.33, "unit": "therm", "kind": "workbook_cell", "document_id": "DOC-1",
        "sheet": "Calc", "cell": "G25", "by": None, "at": None}
    state["decisions"]["activity.total"] = accepted
    shown = by_id(column.company_values(state, None, trace(), 5.0))["activity.total"]
    assert shown["status"] == "accepted" and shown["source"]["cell"] == "G25"
    comparison = shown["comparison"]
    # 33,600 − 33,599.33 = 0.67 therm, 0.67 / 33,599.33 × 100 % of the company's value: within 5 %
    assert comparison["difference"] == pytest.approx(33600.0 - 33599.33, rel=1e-12)
    assert comparison["difference_pct"] == pytest.approx((33600.0 - 33599.33) / 33599.33 * 100, rel=1e-12)
    assert comparison["status"] == "within_tolerance" and comparison["tolerance_pct"] == 5.0


def test_accept_is_refused_when_the_cell_no_longer_holds_the_number() -> None:
    moved = Found("activity.total", 805.0, "therm", "Calc", "G25", "805", "rules", "moved")
    record = column.seeded(None, "activity.total", located({"activity.total": moved}))
    with pytest.raises(ReviewInvalid, match="holds '33599.33'"):
        decide(record, "activity.total", "accept")
    with pytest.raises(ReviewConflict, match="nothing to accept"):
        decide(column.seeded(None, "mass.CO2", located({})), "mass.CO2", "accept")


def test_a_share_held_as_a_fraction_is_compared_as_a_percentage() -> None:
    state = {"located": located({"share": SHARE}), "decisions": {}}
    state["decisions"]["share"] = decide(column.seeded(None, "share", state["located"]), "share", "accept")
    comparison = by_id(column.company_values(state, None, trace(), 5.0))["share"]["comparison"]
    assert comparison["company"] == pytest.approx(60.0, rel=1e-12) and comparison["recomputed_unit"] == "%"
    assert comparison["status"] == "within_tolerance"


def test_a_factor_is_compared_with_the_recomputed_factor_in_the_same_unit_only() -> None:
    state = {"located": located({"ef.CO2": EF}), "decisions": {}}
    state["decisions"]["ef.CO2"] = decide(column.seeded(None, "ef.CO2", state["located"]), "ef.CO2", "accept")
    comparison = by_id(column.company_values(state, None, trace(), 5.0))["ef.CO2"]["comparison"]
    assert (comparison["recomputed"], comparison["recomputed_unit"], comparison["difference"]) == (
        53.06, "kg/MMBtu", 0.0)
    no_twin = {**trace(), "inputs": {"ef.CO2": {"recomputed": {"value": 5.306, "unit": "kg/therm"}}}}
    other = by_id(column.company_values(state, None, no_twin, 5.0))["ef.CO2"]["comparison"]
    assert other["status"] == "not_comparable" and other["difference"] is None


def test_edit_links_a_cell_by_hand_or_keeps_a_value_entered_without_one() -> None:
    record = column.seeded(None, "activity.total", located({}))
    linked = decide(record, "activity.total", "edit", document_id="DOC-1", sheet="Calc", cell="$g$26", unit="gal")
    assert (linked["decision"]["value"], linked["decision"]["cell"], linked["decision"]["kind"]) == (
        805.0, "G26", "workbook_cell")
    with pytest.raises(ReviewInvalid, match="that cell holds"):
        decide(record, "activity.total", "edit", value=806, document_id="DOC-1", sheet="Calc", cell="G26")
    with pytest.raises(ReviewInvalid, match="empty"):
        decide(record, "activity.total", "edit", value=1, document_id="DOC-1", sheet="Calc", cell="Z99")
    entered = decide(record, "activity.total", "edit", value="1,250.5", unit="therm", reason="from the email")
    assert (entered["decision"]["value"], entered["decision"]["kind"]) == (1250.5, "entered")
    state = {"located": located({}), "decisions": {"activity.total": entered}}
    shown = by_id(column.company_values(state, None, trace(), 5.0))["activity.total"]
    assert shown["status"] == "edited" and shown["entered_by_reviewer"] is True and "source" not in shown
    # 33,600 − 1,250.5 against 1,250.5: far beyond 5 %
    assert shown["comparison"]["status"] == "exceeds_tolerance"


def test_reject_then_revert_restores_the_earlier_link() -> None:
    record = column.seeded(None, "activity.total", located({"activity.total": TOTAL}))
    accepted = decide(record, "activity.total", "accept")
    edited = decide(accepted, "activity.total", "edit", value=1.5)
    back = decide(edited, "activity.total", "revert")
    assert (back["decision"]["status"], back["decision"]["cell"], back["decision"]["kind"]) == (
        "accepted", "G25", "workbook_cell")
    pending = decide(back, "activity.total", "revert")
    assert pending["decision"]["status"] == "pending"
    rejected = decide(pending, "activity.total", "reject", reason="the quarterly total, not the year")
    state = {"located": located({"activity.total": TOTAL}), "decisions": {"activity.total": rejected}}
    shown = by_id(column.company_values(state, None, trace(), 5.0))["activity.total"]
    assert shown["status"] == "rejected" and shown["value"] is None


def test_records_and_heat_contents_take_their_place_in_panel_order() -> None:
    found = {f"activity.record.{n}": Found(f"activity.record.{n}", float(n), "therm", "Calc", f"G{n}", str(n),
                                           "rules", "a record") for n in (1, 2, 10)}
    ids = [v["id"] for v in column.company_values({"located": located(found), "decisions": {}}, None, None, 5.0)]
    assert ids[:5] == ["identity", "activity.record.1", "activity.record.2", "activity.record.10", "activity.total"]


def test_a_rerun_that_finds_the_same_writes_nothing() -> None:
    first = located({"activity.total": TOTAL})
    again = column.located_record(LineLocated({"activity.total": TOTAL}), document_id="DOC-1", file_name="calc.xlsx",
                                  at="2026-12-05T08:00:00.000Z", by={"name": "Sam", "login": "s"}, ai="off",
                                  read_in_part=False, level=cv.LINE)
    assert column.same_located(first, again)
    assert not column.same_located(first, located({"activity.total": TOTAL, "share": SHARE}))


def test_engagement_totals_are_compared_with_the_recalculations_own() -> None:
    result = {"categories": {"stationary_combustion": {"total_co2e": 670.0, "total_mass_t": {"CO2": 669.0}}},
              "scope_totals": {"scope1": {"total_co2e": 835.0}}}
    total = Found("category.stationary.co2e", 670.2273511159, "t CO2e", "Summary", "I12", "670.2273511159", "rules",
                  "row")
    record = column.located_record(LineLocated({"category.stationary.co2e": total}), document_id="DOC-1",
                                   file_name=None, at="t", by={}, ai="off", read_in_part=False, level=cv.ENGAGEMENT)
    decided = column.decide(column.seeded(None, "category.stationary.co2e", record),
                            cv.spec("category.stationary.co2e", cv.ENGAGEMENT),  # type: ignore[arg-type]
                            "edit", value=670.2273511159, unit="t CO2e", read_cell=read, actor=ACTOR, now=NOW)
    shown = by_id(column.company_values(None, {"located": record, "decisions": {"category.stationary.co2e": decided}},
                                        None, 5.0, levels=(cv.ENGAGEMENT,),
                                        totals=column.engagement_totals(result)))
    assert shown["category.stationary.co2e"]["comparison"]["difference"] == pytest.approx(670.0 - 670.2273511159,
                                                                                          rel=1e-12)
    assert set(shown) == {v[0] for v in cv.ENGAGEMENT_VALUES}


def test_the_identity_is_the_facility_cells_own_text_and_can_be_accepted() -> None:
    identity = Found("identity", "IRV", None, "Calc", "C25", "IRV", "rules",
                     "the row or column naming the line: IRV / Natural gas",
                     parts=(("facility", "Calc", "C25"), ("fuel", "Calc", "E25")))
    accepted = decide(column.seeded(None, "identity", located({"identity": identity})), "identity", "accept")
    assert (accepted["decision"]["value"], accepted["decision"]["cell"]) == ("IRV", "C25")


def test_a_kg_mass_is_kept_in_kg_and_compared_with_tonnes_after_an_exact_conversion() -> None:
    kg = Found("mass.CO2", 5300.0, "kg", "Calc", "G25", "5300", "rules", "mass")
    state = {"located": located({"mass.CO2": kg}), "decisions": {}}
    CELLS[("DOC-1", "Calc", "G25")] = "5300"
    try:
        state["decisions"]["mass.CO2"] = decide(column.seeded(None, "mass.CO2", state["located"]), "mass.CO2", "accept")
    finally:
        CELLS[("DOC-1", "Calc", "G25")] = "33599.33"
    traced = {**trace(), "steps": [{"id": "emissions", "blocks": [
        {"id": "emissions.CO2", "recomputed": {"result": {"value": 5.3, "unit": "t"}}}]}]}
    shown = by_id(column.company_values(state, None, traced, 5.0))["mass.CO2"]
    assert (shown["value"], shown["unit"]) == (5300.0, "kg")
    # E3: kg and t are one dimension: 5,300 kg = 5.3 t exactly, so the difference to the recomputed 5.3 t is 0
    comparison = shown["comparison"]
    assert (comparison["company"], comparison["recomputed_unit"], comparison["difference"]) == (5.3, "t", 0.0)
    assert comparison["converted_from"] == {"value": 5300.0, "unit": "kg"} and comparison["status"] == "within_tolerance"


def test_the_company_total_in_therms_is_compared_with_the_recomputed_mmbtu() -> None:
    """E3 (R70), the e2e repro: a confirmed 33,599.33 therm against a recomputed total in MMBtu was `not_comparable`.
    33,599.33 therm x 0.1 = 3,359.933 MMBtu; against a recomputed 3,360.0 MMBtu the difference is 0.067 MMBtu."""

    judged = column.compare(33599.33, "therm", [(3360.0, "MMBtu")], 5.0)
    assert judged is not None
    assert judged["status"] == "within_tolerance" and judged["recomputed_unit"] == "MMBtu"
    assert judged["company"] == pytest.approx(3359.933, rel=1e-12)
    assert judged["difference"] == pytest.approx(0.067, rel=1e-9)
    assert judged["difference_pct"] == pytest.approx(0.067 / 3359.933 * 100, rel=1e-9)
    assert judged["converted_from"] == {"value": 33599.33, "unit": "therm"}
    # a gap past the tolerance is judged on the converted number: 33,599.33 therm vs 4,000 MMBtu = +640.067 (19.05 %)
    over = column.compare(33599.33, "therm", [(4000.0, "MMBtu")], 5.0)
    assert over is not None and over["status"] == "exceeds_tolerance"
    assert over["difference"] == pytest.approx(640.067, rel=1e-9)
    # the same unit is untouched: no conversion block
    same = column.compare(3359.933, "MMBtu", [(3360.0, "MMBtu")], 5.0)
    assert same is not None and "converted_from" not in same


@pytest.mark.parametrize(("value", "unit", "mine", "mine_unit", "expected"), [
    (10.0, "therm", 1.0, "Dth", 1.0),  # 10 therm = 1 Dth = 1 MMBtu
    (1500.0, "kWh", 2.0, "MWh", 1.5),  # 1,500 kWh = 1.5 MWh
    (100.0, "L", 30.0, "gal", 26.41720524),  # 100 x 0.2641720524 gal
    (2000.0, "lb", 2.0, "short_ton", 1.0),  # 2,000 x 0.45359237 kg = 907.18474 kg = 1 short ton
    (3.0, "Mcf", 3000.0, "scf", 3000.0),
    (1.0, "MMBtu", 2.0, "therm", 10.0),  # the other direction
])
def test_units_of_one_dimension_are_converted_exactly(value: float, unit: str, mine: float, mine_unit: str,
                                                      expected: float) -> None:
    judged = column.compare(value, unit, [(mine, mine_unit)], 5.0)
    assert judged is not None and judged["status"] != "not_comparable"
    assert judged["company"] == pytest.approx(expected, rel=1e-12)
    assert judged["difference"] == pytest.approx(mine - expected, rel=1e-12, abs=1e-12)


@pytest.mark.parametrize(("unit", "mine_unit"), [
    ("therm", "gal"),  # energy vs volume
    ("lb", "MMBtu"),  # mass vs energy
    ("GGE", "DGE"),  # fuel equivalents are never converted
    ("kg", "t CO2e"),  # a compound unit
    ("kg/MMBtu", "kg/therm"),  # factors keep the same-unit rule
    ("widget", "MMBtu"),
])
def test_units_of_different_dimensions_stay_not_comparable(unit: str, mine_unit: str) -> None:
    judged = column.compare(100.0, unit, [(5.0, mine_unit)], 5.0)
    assert judged is not None and judged["status"] == "not_comparable" and judged["difference"] is None
    assert "converted_from" not in judged


def test_the_confirmed_therm_total_shows_its_difference_through_company_values() -> None:
    state = {"located": located({"activity.total": TOTAL}), "decisions": {}}
    state["decisions"]["activity.total"] = decide(column.seeded(None, "activity.total", state["located"]),
                                                 "activity.total", "accept")
    in_mmbtu = {**trace(), "inputs": {**trace()["inputs"],
                                      "activity.total": {"recomputed": {"value": 3360.0, "unit": "MMBtu"}}}}
    shown = by_id(column.company_values(state, None, in_mmbtu, 5.0))["activity.total"]
    assert (shown["value"], shown["unit"]) == (33599.33, "therm")  # the company's number stays as the company wrote it
    assert shown["comparison"]["status"] == "within_tolerance"
    assert shown["comparison"]["difference"] == pytest.approx(0.067, rel=1e-9)


@pytest.mark.parametrize(("value", "unit", "mine", "mine_unit", "expected"), [
    (5300.0, "kg CO2e", 5.3, "t CO2e", 5.3),  # 5,300 x 1 / 1,000
    (5.3, "tCO2e", 5300.0, "kg CO2e", 5300.0),
    (2.0, "mtCO2e", 2000.0, "kg CO2e", 2000.0),  # mt = metric tonne
    (1500000.0, "g", 1.5, "t", 1.5),  # 1,500,000 g = 1,500 kg = 1.5 t
    (0.002, "kt", 2.0, "t", 2.0),
    (2.0, "tonnes", 2000.0, "kg", 2000.0),
    (2000.0, "lb", 1.0, "short ton", 1.0),
    (1.0, "metric tons", 1000.0, "kg", 1000.0),
])
def test_mass_and_co2e_mass_units_convert_with_the_table_factors(value: float, unit: str, mine: float, mine_unit: str,
                                                                 expected: float) -> None:
    judged = column.compare(value, unit, [(mine, mine_unit)], 5.0)
    assert judged is not None and judged["status"] != "not_comparable"
    assert judged["company"] == pytest.approx(expected, rel=1e-12)
    assert judged["difference"] == pytest.approx(mine - expected, rel=1e-12, abs=1e-12)


@pytest.mark.parametrize(("unit", "mine_unit"), [
    ("tons", "t"), ("ton", "kg"), ("t", "tons"),  # a bare ton is no unit (short or metric?)
    ("kg", "kg CO2e"), ("t CO2e", "t"),  # fuel mass is not CO2e mass
])
def test_a_bare_ton_and_fuel_mass_against_co2e_mass_stay_not_comparable(unit: str, mine_unit: str) -> None:
    judged = column.compare(100.0, unit, [(5.0, mine_unit)], 5.0)
    assert judged is not None and judged["status"] == "not_comparable" and judged["difference"] is None
