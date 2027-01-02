"""BE-11i and BE-15f: a stationary line's equation follows the company's method, and an accepted heat content printed
on a bill feeds Eq. 2.

The natural gas line: 10,000 ccf = 1,000,000 scf, Hub 2025 Table 1 row 38: CO2 0.05444 kg/scf, CH4 0.00103 g/scf,
N2O 0.0001 g/scf (Eq. 1); 53.06 kg, 1 g and 0.1 g per MMBtu (Eq. 2); typical heat content 0.001026 MMBtu/scf.

  Eq. 1                     CO2 = 1e6 x 0.05444 / 1e3                    = 54.44 t
  Eq. 2, the bill's HHV     1e6 x 0.00103 = 1,030 MMBtu;  x 53.06 / 1e3  = 54.6518 t   (CH4 0.00103 t, N2O 0.000103 t)
  Eq. 2, the default HHV    1e6 x 0.001026 = 1,026 MMBtu; x 53.06 / 1e3  = 54.43956 t  (CH4 0.001026 t, N2O 0.0001026 t)
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import jsonschema
import pytest

from backend.app.services.calc_trace import company_method as method_source
from backend.app.services.calc_trace.company_method import CompanyMethod
from backend.tests.services.calc_trace.recalc_scenarios import run
from backend.tests.services.calc_trace.test_calc_trace_decisions import block, event, line_of
from backend.tests.services.test_calculation_lines import GAS_KC
from backend.tests.services.test_calculation_lines import _gas as _gas_record
from backend.tests.services.test_engagement_recalculation_service import FakeStore

SCHEMA = json.loads((Path(__file__).parents[4] / "contracts" / "calculation_trace.schema.json").read_text())
HHV = "input|hhv|recomputed"
ALL_EQ2 = {"CO2": "eq_2", "CH4": "eq_2", "N2O": "eq_2"}


def pick(gas: str, option: str) -> dict[str, Any]:
    made = event(GAS_KC, f"choice|equation:{gas}|", "edited", option)
    made["record"]["decision"]["basis"] = json.dumps({"chosen": "eq_1", "eq2_typical_hhv": True})  # as a POST stores it
    return made


def hhv_source(option: str) -> dict[str, Any]:
    return event(GAS_KC, "choice|hhv_source|", "edited", option)


def bill(document_id: str, ccf: float, heat: tuple[Any, str | None] | None, month: int = 1) -> dict[str, Any]:
    record = {**_gas_record(ccf, f"2025-{month:02d}-01", f"2025-{month:02d}-28", fuel="natural_gas"),
              "activity_quantity": (ccf, "ccf"), "activity_unit": ("ccf", None)}
    if heat is not None:
        record["heat_content"] = heat
    return record


def store_of(*bills: tuple[str, float, tuple[Any, str | None] | None], accepted: bool = True) -> FakeStore:
    store = FakeStore()
    for month, (document_id, ccf, heat) in enumerate(bills, start=1):
        store.add_document(document_id, "CT-S1-FUELQTY", [bill(document_id, ccf, heat, month)])
        if not accepted:  # the heat content was read, nobody accepted it
            store.reviews[document_id] = [r for r in store.reviews[document_id] if r["field_name"] != "heat_content"]
    return store


ONE = ("B1", 10_000, (0.00103, "MMBtu/scf"))
THERM = ("B1", 10_000, (1.03, "therm/ccf"))  # the same, as printed


def mass(line: dict[str, Any], gas: str) -> float:
    return float(block(line["trace"], f"emissions.{gas}")["recomputed"]["result"]["value"])


def choice(line: dict[str, Any], choice_id: str) -> dict[str, Any]:
    return next(c for c in line["trace"]["choices"] if c["id"] == choice_id)


def reasons(line: dict[str, Any]) -> list[str]:
    return [n["reason"] for n in line.get("decisions", {}).get("not_applied", [])]


def company(monkeypatch: pytest.MonkeyPatch, method: CompanyMethod) -> None:
    monkeypatch.setattr(method_source, "company_method", lambda line: method)


# --- Eq. 1 vs Eq. 2 with the bill's HHV vs Eq. 2 with the default HHV, a natural gas line, worked by hand ----------
def test_eq1_eq2_on_the_bills_hhv_and_eq2_on_the_default_hhv_are_worked_by_hand() -> None:
    store = store_of(ONE)
    eq1 = line_of(run(store), GAS_KC)
    assert (mass(eq1, "CO2"), mass(eq1, "CH4"), mass(eq1, "N2O")) == pytest.approx((54.44, 0.00103, 0.0001), rel=1e-12)

    on_bill = line_of(run(store, line_decisions=[*(pick(g, "eq_2") for g in ALL_EQ2), hhv_source("bill")]), GAS_KC)
    assert mass(on_bill, "CO2") == pytest.approx(1030 * 53.06 / 1e3, rel=1e-12)  # 54.6518
    assert mass(on_bill, "CH4") == pytest.approx(1030 * 1 / 1e6, rel=1e-12)
    assert mass(on_bill, "N2O") == pytest.approx(1030 * 0.1 / 1e6, rel=1e-12)
    used = on_bill["trace"]["inputs"]["hhv"]["recomputed"]
    assert used["value"] == pytest.approx(0.00103, rel=1e-12) and used["unit"] == "MMBtu/scf"
    assert used["source"]["kind"] == "document" and used["source"]["document_id"] == "B1"
    assert used["source"]["candidate_id"] == "B1:1:heat_content" and used["source"]["file_name"] == "B1.pdf"
    assert "assumption" not in on_bill["trace"]["inputs"]["hhv"]

    on_default = line_of(run(store, line_decisions=[*(pick(g, "eq_2") for g in ALL_EQ2), hhv_source("default")]),
                         GAS_KC)  # E4: the typical heat content is now the reviewer's pick, not the default
    assert mass(on_default, "CO2") == pytest.approx(1026 * 53.06 / 1e3, rel=1e-12)  # 54.43956
    assert mass(on_default, "CH4") == pytest.approx(1026 * 1 / 1e6, rel=1e-12)
    used = on_default["trace"]["inputs"]["hhv"]
    assert used["recomputed"]["value"] == pytest.approx(0.001026, rel=1e-12)
    assert used["recomputed"]["source"]["kind"] == "reference" and "Table 1" in used["recomputed"]["source"]["citation"]
    assert used["assumption"].startswith("Default: 0.001026 MMBtu/scf")
    for line in (eq1, on_bill, on_default):
        jsonschema.validate(line["trace"], SCHEMA)


def test_a_bill_printed_in_therms_per_ccf_gives_the_same_number() -> None:
    line = line_of(run(store_of(THERM), line_decisions=[pick("CO2", "eq_2"), hhv_source("bill")]), GAS_KC)
    assert mass(line, "CO2") == pytest.approx(1030 * 53.06 / 1e3, rel=1e-12)


def test_the_category_follows_the_line_and_adds_up() -> None:
    store = store_of(ONE)
    after = run(store, line_decisions=[pick("CO2", "eq_2"), hhv_source("bill")])
    line = line_of(after, GAS_KC)
    assert after["categories"]["stationary_combustion"]["total_mass_t"]["CO2"] == pytest.approx(54.6518, rel=1e-12)
    assert line["results"]["mass_t"]["CO2"] == pytest.approx(54.6518, rel=1e-12)


# --- bills that differ: Σ(q·h)/Σq, so Eq. 2 is Σ q·h·EF2 ------------------------------------------------------------
def test_bills_with_different_heat_contents_are_weighted_by_their_quantities() -> None:
    store = store_of(("B1", 10_000, (0.00103, "MMBtu/scf")), ("B2", 30_000, (1.05, "therm/ccf")))
    line = line_of(run(store, line_decisions=[pick("CO2", "eq_2"), hhv_source("bill")]), GAS_KC)
    energy = 1e6 * 0.00103 + 3e6 * 0.00105  # 1,030 + 3,150 = 4,180 MMBtu
    assert mass(line, "CO2") == pytest.approx(energy * 53.06 / 1e3, rel=1e-12)  # 221.7908
    used = line["trace"]["inputs"]["hhv"]["recomputed"]
    assert used["value"] == pytest.approx(energy / 4e6, rel=1e-12)  # 0.001045
    assert used["source"]["kind"] == "derived" and used["source"]["from"] == ["B1", "B2"]
    assert "B1.pdf: 0.00103" in used["source"]["label"] and "B2.pdf: 0.00105" in used["source"]["label"]


def test_records_without_an_accepted_heat_content_use_the_sources_and_the_others_their_own() -> None:
    # 2 bills with an HHV and 1 without: 10,000 ccf at 0.00103, 30,000 at 0.00105, 20,000 at the default 0.001026
    store = store_of(("B1", 10_000, (0.00103, "MMBtu/scf")), ("B2", 30_000, (1.05, "therm/ccf")), ("B3", 20_000, None))
    line = line_of(run(store, line_decisions=[pick("CO2", "eq_2"), hhv_source("bill")]), GAS_KC)
    energy = 1e6 * 0.00103 + 3e6 * 0.00105 + 2e6 * 0.001026  # 1,030 + 3,150 + 2,052 = 6,232 MMBtu
    assert mass(line, "CO2") == pytest.approx(energy * 53.06 / 1e3, rel=1e-12)  # 330.67...
    hhv = line["trace"]["inputs"]["hhv"]
    assert hhv["recomputed"]["value"] == pytest.approx(energy / 6e6, rel=1e-12)
    assert "B3.pdf (record" not in hhv["assumption"] and "B3.pdf" in hhv["assumption"]
    assert "use the source's typical one" in hhv["assumption"] and "B1" not in hhv["assumption"]
    assert "(source default)" in hhv["recomputed"]["source"]["label"]
    assert reasons(line) == []


def test_a_line_with_no_bill_heat_content_cannot_choose_the_bills() -> None:
    store = store_of(("B1", 10_000, (1030, "MMBtu/scf")))  # refused by the band: nothing usable
    line = line_of(run(store, line_decisions=[pick("CO2", "eq_2"), hhv_source("bill")]), GAS_KC)
    option = next(o for o in choice(line, "hhv_source")["options"] if o["id"] == "bill")
    assert option["available"] is False and "option_not_available" in reasons(line)


# --- an unaccepted heat content never counts -------------------------------------------------------------------------
def test_an_unaccepted_bill_hhv_is_ignored() -> None:
    store = store_of(ONE, accepted=False)
    plain = run(store_of(("B1", 10_000, None)))
    assert run(store)["categories"] == plain["categories"]  # nothing moves
    line = line_of(run(store, line_decisions=[pick("CO2", "eq_2")]), GAS_KC)
    assert [c["id"] for c in line["trace"]["choices"]].count("hhv_source") == 0  # nothing accepted: nothing to choose
    assert mass(line, "CO2") == pytest.approx(1026 * 53.06 / 1e3, rel=1e-12)  # Eq. 2 on the default HHV, not the bill's
    # a pick that relied on the bills' heat content is stale once it is no longer accepted (a re-read voided it)
    gone = line_of(run(store, line_decisions=[pick("CO2", "eq_2"), hhv_source("bill")]), GAS_KC)
    assert "stale" in reasons(gone) and mass(gone, "CO2") == pytest.approx(54.44, rel=1e-12)


def test_a_rejected_bill_hhv_is_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    store = store_of(ONE)
    store.reviews["B1"] = [{**r, "decision": "rejected", "reviewed_value": None, "reviewed_unit": None}
                           if r["field_name"] == "heat_content" else r for r in store.reviews["B1"]]
    company(monkeypatch, CompanyMethod(known=True, equations=ALL_EQ2, hhv_basis="bill"))
    line = line_of(run(store), GAS_KC)
    assert mass(line, "CO2") == pytest.approx(1026 * 53.06 / 1e3, rel=1e-12)


def test_accepting_an_hhv_alone_does_not_switch_the_line_to_eq2() -> None:
    with_hhv = run(store_of(ONE))
    without = run(store_of(("B1", 10_000, None)))
    assert with_hhv["categories"] == without["categories"]
    line = line_of(with_hhv, GAS_KC)
    assert [choice(line, f"equation:{g}")["chosen"] for g in ALL_EQ2] == ["eq_1"] * 3
    assert mass(line, "CO2") == pytest.approx(54.44, rel=1e-12)
    assert line["trace"]["inputs"]["hhv"]["recomputed"]["value"] is None  # not used, so not shown as used


def test_choosing_the_bills_heat_content_alone_does_not_switch_the_line_either() -> None:
    line = line_of(run(store_of(ONE), line_decisions=[hhv_source("bill")]), GAS_KC)
    assert mass(line, "CO2") == pytest.approx(54.44, rel=1e-12)
    assert choice(line, "hhv_source")["chosen"] == "bill" and choice(line, "hhv_source")["chosen_by"] == "reviewer"


@pytest.mark.parametrize("heat", [(1030, "MMBtu/scf"), (0.0000010, "MMBtu/scf"), (0.00103, None), (0.00103, "kWh/scf"),
                                  (0.00103, "☃"), (-0.00103, "MMBtu/scf"), (0.00103, "MMBtu/gal"), ("n/a", "MMBtu/scf")])
def test_a_bill_hhv_that_is_hostile_never_reaches_the_math(heat: tuple[Any, str | None]) -> None:
    store = store_of(("B1", 10_000, heat))
    line = line_of(run(store, line_decisions=[pick("CO2", "eq_2")]), GAS_KC)
    assert mass(line, "CO2") == pytest.approx(1026 * 53.06 / 1e3, rel=1e-12)  # the source's HHV, as if none were read
    with_bill = line_of(run(store, line_decisions=[pick("CO2", "eq_2"), hhv_source("bill")]), GAS_KC)
    assert mass(with_bill, "CO2") == pytest.approx(54.44, rel=1e-12) and {"option_not_available", "not_on_this_line"} & set(reasons(with_bill))
    assert run(store)["categories"] == run(store_of(("B1", 10_000, None)))["categories"]


def test_a_btu_for_mmbtu_slip_on_a_bill_is_refused_with_the_band() -> None:
    line = line_of(run(store_of(("B1", 10_000, (1030, "MMBtu/scf"))), line_decisions=[hhv_source("bill")]), GAS_KC)
    option = next(o for o in choice(line, "hhv_source")["options"] if o["id"] == "bill")
    assert option["available"] is False and "outside 0.000513 to 0.002052" in option["why_unavailable"]


def test_a_line_measured_in_energy_has_no_heat_content_input() -> None:
    store = FakeStore()
    store.add_document("B1", "CT-S1-FUELQTY", [{**_gas_record(300), "heat_content": (0.00103, "MMBtu/scf")}])
    line = line_of(run(store), GAS_KC)
    assert "hhv" not in line["trace"]["inputs"]
    assert "hhv_source" not in [c["id"] for c in line["trace"]["choices"]]


# --- the company's method --------------------------------------------------------------------------------------------
def test_an_unknown_company_method_defaults_every_gas_to_eq1() -> None:
    line = line_of(run(store_of(ONE)), GAS_KC)
    assert [(choice(line, f"equation:{g}")["chosen"], choice(line, f"equation:{g}")["chosen_by"]) for g in ALL_EQ2] == [
        ("eq_1", "default")] * 3
    assert all("company" not in choice(line, f"equation:{g}") for g in ALL_EQ2)
    assert method_source.company_method({}) is method_source.UNKNOWN and not method_source.UNKNOWN.known
    assert [method_source.UNKNOWN.equation(g) for g in ALL_EQ2] == ["eq_1"] * 3


def test_a_company_that_gave_no_hhv_used_eq1(monkeypatch: pytest.MonkeyPatch) -> None:
    for method in (CompanyMethod(known=True), CompanyMethod(known=True, hhv_basis=None, equations={})):
        company(monkeypatch, method)
        line = line_of(run(store_of(ONE)), GAS_KC)
        assert mass(line, "CO2") == pytest.approx(54.44, rel=1e-12)
        assert [choice(line, f"equation:{g}")["company"] for g in ALL_EQ2] == ["eq_1"] * 3
        assert [choice(line, f"equation:{g}")["chosen_by"] for g in ALL_EQ2] == ["default"] * 3
        assert "reviewer_decisions_applied" not in line["flags"]


def test_a_company_on_eq2_with_the_bills_hhv_puts_every_gas_on_eq2_with_the_bills_hhv(monkeypatch: pytest.MonkeyPatch) -> None:
    company(monkeypatch, CompanyMethod(known=True, equations=ALL_EQ2, hhv_basis="bill"))
    after = run(store_of(ONE))
    line = line_of(after, GAS_KC)
    assert [(choice(line, f"equation:{g}")["chosen"], choice(line, f"equation:{g}")["chosen_by"]) for g in ALL_EQ2] == [
        ("eq_2", "company")] * 3
    assert (mass(line, "CO2"), mass(line, "CH4"), mass(line, "N2O")) == pytest.approx(
        (54.6518, 0.00103, 0.000103), rel=1e-12)
    assert (choice(line, "hhv_source")["chosen"], choice(line, "hhv_source")["chosen_by"]) == ("bill", "company")
    used = line["trace"]["inputs"]["hhv"]["recomputed"]
    assert used["source"]["document_id"] == "B1" and used["value"] == pytest.approx(0.00103, rel=1e-12)
    # the line, its category and the scope follow in the same run, and the company's method is not a reviewer's decision
    assert line["results"]["mass_t"]["CO2"] == pytest.approx(54.6518, rel=1e-12)
    assert after["categories"]["stationary_combustion"]["total_mass_t"]["CO2"] == pytest.approx(54.6518, rel=1e-12)
    assert "reviewer_decisions_applied" not in line["flags"] and line["decisions"] == {"applied": [], "not_applied": []}
    jsonschema.validate(line["trace"], SCHEMA)


def test_a_company_on_eq2_with_the_default_hhv_uses_the_sources_heat_content(monkeypatch: pytest.MonkeyPatch) -> None:
    company(monkeypatch, CompanyMethod(known=True, equations=ALL_EQ2, hhv_basis="default"))
    line = line_of(run(store_of(ONE)), GAS_KC)  # the bill's accepted HHV is there, and not used
    assert mass(line, "CO2") == pytest.approx(1026 * 53.06 / 1e3, rel=1e-12)
    assert line["trace"]["inputs"]["hhv"]["recomputed"]["source"]["kind"] == "reference"
    assert choice(line, "hhv_source")["chosen"] == "default"


def test_a_company_on_eq2_with_no_basis_named_uses_the_sources_heat_content(monkeypatch: pytest.MonkeyPatch) -> None:
    company(monkeypatch, CompanyMethod(known=True, equations=ALL_EQ2))
    line = line_of(run(store_of(("B1", 10_000, None))), GAS_KC)
    assert mass(line, "CO2") == pytest.approx(1026 * 53.06 / 1e3, rel=1e-12)


def test_a_company_on_the_bills_hhv_with_one_bill_unaccepted_uses_each_records_own_and_says_which_did_not(
        monkeypatch: pytest.MonkeyPatch) -> None:
    company(monkeypatch, CompanyMethod(known=True, equations=ALL_EQ2, hhv_basis="bill"))
    line = line_of(run(store_of(("B1", 10_000, (0.00103, "MMBtu/scf")), ("B2", 30_000, None))), GAS_KC)
    energy = 1e6 * 0.00103 + 3e6 * 0.001026
    assert mass(line, "CO2") == pytest.approx(energy * 53.06 / 1e3, rel=1e-12)
    assert choice(line, "hhv_source")["chosen"] == "bill"
    assert "B2.pdf" in line["trace"]["inputs"]["hhv"]["assumption"]


def test_the_company_method_defaults_per_gas(monkeypatch: pytest.MonkeyPatch) -> None:
    company(monkeypatch, CompanyMethod(known=True, equations={"CO2": "eq_1", "CH4": "eq_2", "N2O": "eq_2"},
                                       hhv_basis="bill"))
    line = line_of(run(store_of(ONE)), GAS_KC)
    assert (mass(line, "CO2"), mass(line, "CH4"), mass(line, "N2O")) == pytest.approx((54.44, 0.00103, 0.000103), rel=1e-12)


def test_a_company_equation_the_line_cannot_be_worked_on_stays_on_eq1(monkeypatch: pytest.MonkeyPatch) -> None:
    # Eq. 3 needs a carbon content nobody has decided, and CH4 has no Eq. 3
    company(monkeypatch, CompanyMethod(known=True, equations={"CO2": "eq_3", "CH4": "eq_3", "N2O": "eq_9"}))
    line = line_of(run(store_of(ONE)), GAS_KC)
    assert [choice(line, f"equation:{g}")["chosen"] for g in ALL_EQ2] == ["eq_1"] * 3
    assert mass(line, "CO2") == pytest.approx(54.44, rel=1e-12)


def test_a_line_measured_in_energy_stays_on_eq1_whatever_the_company_used(monkeypatch: pytest.MonkeyPatch) -> None:
    company(monkeypatch, CompanyMethod(known=True, equations=ALL_EQ2, hhv_basis="bill"))
    store = FakeStore()
    store.add_document("B1", "CT-S1-FUELQTY", [_gas_record(300)])
    assert run(store)["categories"] == _plain(store)["categories"]


def _plain(store: FakeStore) -> dict[str, Any]:
    return run(store)


# --- a reviewer's choice always wins ---------------------------------------------------------------------------------
def test_a_reviewer_choosing_eq1_beats_the_companys_eq2(monkeypatch: pytest.MonkeyPatch) -> None:
    company(monkeypatch, CompanyMethod(known=True, equations=ALL_EQ2, hhv_basis="bill"))
    line = line_of(run(store_of(ONE), line_decisions=[pick("CO2", "eq_1")]), GAS_KC)
    assert (mass(line, "CO2"), mass(line, "CH4"), mass(line, "N2O")) == pytest.approx((54.44, 0.00103, 0.000103), rel=1e-12)
    assert (choice(line, "equation:CO2")["chosen"], choice(line, "equation:CO2")["chosen_by"]) == ("eq_1", "reviewer")
    assert choice(line, "equation:CH4")["chosen_by"] == "company" and reasons(line) == []


def test_a_reviewer_choice_made_before_the_company_method_was_known_is_not_stale(monkeypatch: pytest.MonkeyPatch) -> None:
    decided = pick("CO2", "eq_1")
    decided["record"]["decision"]["basis"] = json.dumps({"chosen": "eq_1"})  # the default then: Eq. 1
    company(monkeypatch, CompanyMethod(known=True, equations=ALL_EQ2, hhv_basis="bill"))
    line = line_of(run(store_of(ONE), line_decisions=[decided]), GAS_KC)
    assert mass(line, "CO2") == pytest.approx(54.44, rel=1e-12) and reasons(line) == []


def test_a_reviewer_choosing_eq2_with_a_company_on_eq1_is_taken() -> None:
    line = line_of(run(store_of(ONE), line_decisions=[pick("CO2", "eq_2")]), GAS_KC)
    assert mass(line, "CO2") == pytest.approx(1030 * 53.06 / 1e3, rel=1e-12)  # E4: the accepted bill's 0.00103 is the default
    assert choice(line, "equation:CO2")["chosen_by"] == "reviewer"


def test_a_reviewer_choosing_the_default_hhv_beats_the_companys_bill_basis(monkeypatch: pytest.MonkeyPatch) -> None:
    company(monkeypatch, CompanyMethod(known=True, equations=ALL_EQ2, hhv_basis="bill"))
    line = line_of(run(store_of(ONE), line_decisions=[hhv_source("default")]), GAS_KC)
    assert mass(line, "CO2") == pytest.approx(1026 * 53.06 / 1e3, rel=1e-12)
    assert (choice(line, "hhv_source")["chosen"], choice(line, "hhv_source")["chosen_by"]) == ("default", "reviewer")


def test_an_hhv_a_reviewer_entered_beats_the_bills_and_the_companys(monkeypatch: pytest.MonkeyPatch) -> None:
    company(monkeypatch, CompanyMethod(known=True, equations=ALL_EQ2, hhv_basis="bill"))
    entered = event(GAS_KC, HHV, "edited", 0.00104, "MMBtu/scf")
    line = line_of(run(store_of(ONE), line_decisions=[entered]), GAS_KC)
    assert mass(line, "CO2") == pytest.approx(1040 * 53.06 / 1e3, rel=1e-12)
    assert line["trace"]["inputs"]["hhv"]["recomputed"]["status"] == "edited"


def test_an_hhv_a_reviewer_entered_that_is_refused_does_not_fall_back_to_another_hhv(monkeypatch: pytest.MonkeyPatch) -> None:
    entered = event(GAS_KC, HHV, "edited", 1.03, "MMBtu/scf")  # a Btu / MMBtu kind of slip
    after = run(store_of(ONE), line_decisions=[entered, pick("CO2", "eq_2")])
    line = line_of(after, GAS_KC)
    assert sorted(reasons(line)) == ["invalid_value", "no_route_for_option"]
    assert mass(line, "CO2") == pytest.approx(54.44, rel=1e-12)


# --- existing engagements: the output is identical ---------------------------------------------------------------------
@pytest.mark.parametrize("name", ["plain", "with_bill_hhv", "with_unaccepted_bill_hhv", "known_no_hhv", "decisions"])
def test_the_default_output_is_identical_to_today(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """No company method is read yet, so every gas is on Eq. 1, as it was. A bill's accepted HHV, or one read and not
    accepted, moves nothing (the same response, to the last bit, as the same engagement with no heat content)."""

    base = run(store_of(("B1", 10_000, None), ("B2", 30_000, None)))
    stores = {
        "plain": store_of(("B1", 10_000, None), ("B2", 30_000, None)),
        "with_bill_hhv": store_of(("B1", 10_000, (0.00103, "MMBtu/scf")), ("B2", 30_000, (1.05, "therm/ccf"))),
        "with_unaccepted_bill_hhv": store_of(("B1", 10_000, (0.00103, "MMBtu/scf")), ("B2", 30_000, (1.05, "therm/ccf")),
                                             accepted=False),
        "known_no_hhv": store_of(("B1", 10_000, (0.00103, "MMBtu/scf")), ("B2", 30_000, None)),
        "decisions": store_of(("B1", 10_000, (0.00103, "MMBtu/scf")), ("B2", 30_000, None)),
    }
    if name == "known_no_hhv":
        company(monkeypatch, CompanyMethod(known=True))
    events = [pick("CO2", "eq_1"), hhv_source("default")] if name == "decisions" else []
    after = run(stores[name], line_decisions=events)
    assert after["categories"] == base["categories"]
    assert after["scope_totals"] == base["scope_totals"]
    assert line_of(after, GAS_KC)["results"] == line_of(base, GAS_KC)["results"]
    assert line_of(after, GAS_KC)["step3"] == line_of(base, GAS_KC)["step3"]
    assert line_of(after, GAS_KC)["trace"]["result"] == line_of(base, GAS_KC)["trace"]["result"]


def test_the_trace_without_a_bill_hhv_is_what_it_was() -> None:
    """With no heat content on any bill the trace has no new choice, and the heat content input is untouched."""

    line = line_of(run(store_of(("B1", 10_000, None))), GAS_KC)
    assert [c["id"] for c in line["trace"]["choices"]] == [
        "method", "equation:CO2", "equation:CH4", "equation:N2O", "ef_source", "gwp_set", "unit_conversion"]
    hhv = line["trace"]["inputs"]["hhv"]
    assert hhv["recomputed"] == {"value": None, "unit": "MMBtu/scf", "status": "awaiting_review"}
    assert "assumption" not in hhv


def test_the_same_run_twice_gives_the_same_response(monkeypatch: pytest.MonkeyPatch) -> None:
    company(monkeypatch, CompanyMethod(known=True, equations=ALL_EQ2, hhv_basis="bill"))
    assert run(store_of(ONE)) == run(store_of(ONE))


# --- the line's figure and its category use the same HHV, the per-record mix included ----------------------------------
@pytest.mark.parametrize("via", ["reviewer", "company"])
def test_the_line_and_its_category_total_agree_on_a_mixed_bill_and_default_line(
        via: str, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.services import line_totals

    store = store_of(("B1", 10_000, (0.00103, "MMBtu/scf")), ("B2", 30_000, (1.05, "therm/ccf")), ("B3", 20_000, None))
    events: list[dict[str, Any]] = []
    if via == "reviewer":
        events = [*(pick(g, "eq_2") for g in ALL_EQ2), hhv_source("bill")]
    else:
        company(monkeypatch, CompanyMethod(known=True, equations=ALL_EQ2, hhv_basis="bill"))
    after = run(store, line_decisions=events)
    line, category = line_of(after, GAS_KC), after["categories"]["stationary_combustion"]
    energy = 1e6 * 0.00103 + 3e6 * 0.00105 + 2e6 * 0.001026  # the per-record mix: 6,232 MMBtu
    expected = {"CO2": energy * 53.06 / 1e3, "CH4": energy * 1 / 1e6, "N2O": energy * 0.1 / 1e6}
    for gas, value in expected.items():
        assert mass(line, gas) == pytest.approx(value, rel=1e-12)  # the figure the trace shows
        assert line["results"]["mass_t"][gas] == pytest.approx(value, rel=1e-12)  # the line's result
        assert category["total_mass_t"][gas] == pytest.approx(value, rel=1e-12)  # what the category counted of it
    assert category["total_co2e"] == pytest.approx(line["results"]["total_co2e_t"], rel=1e-12)
    assert line["trace"]["inputs"]["hhv"]["recomputed"]["value"] == pytest.approx(energy / 6e6, rel=1e-12)
    assert line_totals.adds_up(line_totals.line_sums([*after["calculation_lines"], *after["calculation_unplaced"]],
                                                     "stationary"), category)


def test_a_bill_hhv_refused_by_the_shared_range_check_is_named_once() -> None:
    line = line_of(run(store_of(("B1", 10_000, (1030, "MMBtu/scf"))), line_decisions=[hhv_source("bill")]), GAS_KC)
    why = next(o for o in choice(line, "hhv_source")["options"] if o["id"] == "bill")["why_unavailable"]
    assert why.count("is outside") == 1 and "Check the unit" in why


# --- review fixes ----------------------------------------------------------------------------------------------------
def test_an_eq2_pick_saved_before_the_typical_heat_content_could_be_used_needs_reconfirming() -> None:
    old = event(GAS_KC, "choice|equation:CO2|", "edited", "eq_2")  # no marker in its basis: made while it was refused
    old["record"]["decision"]["basis"] = json.dumps({"chosen": "eq_1"})
    after = run(store_of(ONE), line_decisions=[old])
    line = line_of(after, GAS_KC)
    assert mass(line, "CO2") == pytest.approx(54.44, rel=1e-12)  # still Eq. 1: no Eq. 2 figure until confirmed
    assert reasons(line) == ["needs_reconfirm"] and "Choose it again" in line["decisions"]["not_applied"][0]["message"]
    assert after["categories"] == run(store_of(ONE))["categories"]
    assert any(n["kind"] == "eq2_reconfirm" and n["key"] == GAS_KC for n in after["needs_input"])
    again = line_of(run(store_of(ONE), line_decisions=[pick("CO2", "eq_2")]), GAS_KC)  # choosing it again confirms
    assert mass(again, "CO2") == pytest.approx(1030 * 53.06 / 1e3, rel=1e-12) and reasons(again) == []  # E4: bill's
    entered = event(GAS_KC, HHV, "edited", 0.00104, "MMBtu/scf")  # an old pick with an HHV decided was applied: still is
    kept = line_of(run(store_of(ONE), line_decisions=[old, entered]), GAS_KC)
    assert mass(kept, "CO2") == pytest.approx(1040 * 53.06 / 1e3, rel=1e-12)


def test_a_refused_bill_hhv_is_named_even_when_another_bill_is_usable() -> None:
    store = store_of(("B1", 10_000, (0.00103, "MMBtu/scf")), ("B2", 30_000, (1030, "MMBtu/scf")))  # a Btu slip on B2
    line = line_of(run(store, line_decisions=[pick("CO2", "eq_2"), hhv_source("bill")]), GAS_KC)
    energy = 1e6 * 0.00103 + 3e6 * 0.001026  # B2 uses the source's typical heat content
    assert mass(line, "CO2") == pytest.approx(energy * 53.06 / 1e3, rel=1e-12)
    note = line["trace"]["inputs"]["hhv"]["assumption"]
    assert "B2.pdf" in note and "outside" in note and "Check the unit" in note
    assert "no accepted heat content" not in note and "use the source's typical heat content" in note
    assert "B1.pdf" not in note.split("outside")[0]


# --- E4 (R39): the accepted bill heat contents are the default; the typical one is the fallback -------------------
def _eq2(store: FakeStore, *extra: dict[str, Any]) -> dict[str, Any]:
    return line_of(run(store, line_decisions=[*(pick(g, "eq_2") for g in ALL_EQ2), *extra]), GAS_KC)


def test_eq2_uses_the_accepted_bill_heat_content_with_no_pick() -> None:
    line = _eq2(store_of(ONE))
    assert mass(line, "CO2") == pytest.approx(1030 * 53.06 / 1e3, rel=1e-12)  # 54.6518, was 54.43956
    assert (choice(line, "hhv_source")["chosen"], choice(line, "hhv_source")["chosen_by"]) == ("bill", "default")
    assert line["trace"]["inputs"]["hhv"]["recomputed"]["source"]["kind"] == "document"


def test_the_reviewer_can_still_switch_to_the_typical_heat_content() -> None:
    line = _eq2(store_of(ONE), hhv_source("default"))
    assert mass(line, "CO2") == pytest.approx(1026 * 53.06 / 1e3, rel=1e-12)
    assert (choice(line, "hhv_source")["chosen"], choice(line, "hhv_source")["chosen_by"]) == ("default", "reviewer")


def test_bills_not_accepted_leave_the_typical_heat_content_and_an_accepted_one_counts_for_its_own_bill() -> None:
    typical = 1026 * 53.06 / 1e3
    assert mass(_eq2(store_of(ONE, accepted=False)), "CO2") == pytest.approx(typical, rel=1e-12)  # read, not accepted
    partial = store_of(("B1", 10_000, (0.00103, "MMBtu/scf")), ("B2", 30_000, None))  # one bill has none
    # B1 on its own 0.00103, B2 on the typical one: never the typical one for both as if nothing was accepted
    assert mass(_eq2(partial), "CO2") == pytest.approx((1e6 * 0.00103 + 3e6 * 0.001026) * 53.06 / 1e3, rel=1e-12)
    out_of_band = store_of(("B1", 10_000, (1030, "MMBtu/scf")))  # a Btu slip: outside the band, refused
    assert mass(_eq2(out_of_band), "CO2") == pytest.approx(typical, rel=1e-12)


def test_an_entered_heat_content_still_wins_over_the_bills() -> None:
    entered = event(GAS_KC, HHV, "edited", 0.00104, "MMBtu/scf")
    assert mass(_eq2(store_of(ONE), entered), "CO2") == pytest.approx(1040 * 53.06 / 1e3, rel=1e-12)


def test_eq1_lines_do_not_move() -> None:
    line = line_of(run(store_of(ONE)), GAS_KC)
    assert mass(line, "CO2") == pytest.approx(54.44, rel=1e-12)


def test_e4_worked_example_on_the_therm_factor_of_a_real_bill_shape() -> None:
    """1,000 ccf = 100,000 scf, Eq. 2 on all gases, CO2e = E x (53.06 + 1e-3 x 28 + 1e-4 x 265) / 1e3
    = E x 0.0531145 (AR5 GWPs): typical 0.001026 -> E = 102.6 -> 5.4495477 t; the bill's 1.037 therm/ccf
    (0.001037 MMBtu/scf) -> E = 103.7 -> 5.50797365 t."""

    store = store_of(("B1", 1_000, (1.037, "therm/ccf")))
    on_bill = _eq2(store)
    on_typical = _eq2(store, hhv_source("default"))
    assert on_typical["results"]["total_co2e_t"] == pytest.approx(5.4495477, rel=1e-12)
    assert on_bill["results"]["total_co2e_t"] == pytest.approx(5.50797365, rel=1e-12)


# --- E4 review: the automatic default needs bill heat contents within 0.85 to 1.20 x the typical one ----------------
def _assumption(line: dict[str, Any]) -> str:
    return str(line["trace"]["inputs"]["hhv"].get("assumption") or "")


def test_a_bill_heat_content_far_from_the_typical_one_is_not_the_default() -> None:
    typical = 1026 * 53.06 / 1e3
    for far in (0.00126, 0.00085):  # 1.228 x and 0.828 x of 0.001026: inside the 0.5 to 2 guard, outside the default band
        line = _eq2(store_of(("B1", 10_000, (far, "MMBtu/scf"))))
        assert mass(line, "CO2") == pytest.approx(typical, rel=1e-12)
        assert (choice(line, "hhv_source")["chosen"], choice(line, "hhv_source")["chosen_by"]) == ("default", "default")
        assert "outside 0.85 to 1.2 times" in _assumption(line) and "B1.pdf" in _assumption(line)
    # the reviewer can still choose the bill's value
    picked = _eq2(store_of(("B1", 10_000, (0.00126, "MMBtu/scf"))), hhv_source("bill"))
    assert mass(picked, "CO2") == pytest.approx(1260 * 53.06 / 1e3, rel=1e-12)  # 66.8556


def test_a_bill_heat_content_at_the_edge_of_the_band_is_the_default() -> None:
    line = _eq2(store_of(("B1", 10_000, (0.00123, "MMBtu/scf"))))  # 1.1988 x typical
    assert mass(line, "CO2") == pytest.approx(1230 * 53.06 / 1e3, rel=1e-12)  # 65.2638
    assert choice(line, "hhv_source")["chosen"] == "bill"


def test_the_trace_says_why_the_bills_were_not_the_default() -> None:
    none = line_of(run(store_of(ONE, accepted=False), line_decisions=[pick(g, "eq_2") for g in ALL_EQ2]), GAS_KC)
    assert "bills have no" not in _assumption(none)  # no accepted heat content at all: the line offers no choice to explain
    partial = _eq2(store_of(("B1", 10_000, (0.00103, "MMBtu/scf")), ("B2", 30_000, None)))
    assert "These records have no accepted heat content and use the source's typical one: B2.pdf." in _assumption(partial)
    mixed = _eq2(store_of(("B1", 10_000, (0.00126, "MMBtu/scf")), ("B2", 30_000, None)))
    text = _assumption(mixed)
    assert "1 of 2 bills have no usable" in text and "outside 0.85 to 1.2 times" in text
    default = _eq2(store_of(ONE))
    assert "outside" not in _assumption(default) and "bills have no" not in _assumption(default)
