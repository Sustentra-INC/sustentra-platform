"""E7 (R40): a bill that prints the same usage in two units keeps both, one primary and one alternate; the line's
company unit (or a person) decides which counts; only one ever counts.

Natural gas, 1,000 ccf = 100,000 scf, and the bill's 1,037 therms = 103.7 MMBtu:
  as ccf   (Hub Table 1, 0.05444 kg CO2 per scf)   100,000 x 0.05444 / 1000 = 5.444 t
  as therms (53.06 kg CO2 per MMBtu)               103.7 x 53.06 / 1000     = 5.502322 t
"""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services import bill_alternate
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.review_bulk_service import plan_accept_all
from backend.app.services.stationary_combustion_extractor import StationaryCombustionExtractor
from backend.tests.services.calc_trace.recalc_scenarios import run
from backend.tests.services.test_calculation_lines import GAS_KC, _gas
from backend.tests.services.test_engagement_recalculation_service import FakeStore
from backend.tests.services.test_stationary_combustion_extractor import _measured_output

CCF_T = 100_000 * 0.05444 / 1000  # 5.444
THERM_T = 103.7 * 53.06 / 1000  # 5.502322

TARGETS = ExtractionTargetService().get_targets_for_canonical_type("CT-S1-FUELQTY")
HEAD = [("Natural Gas Statement", 0.147, 0.135, 0.38, 0.014), ("Customer", 0.077, 0.196, 0.061, 0.013),
        ("Fictional Foods Inc", 0.293, 0.196, 0.181, 0.013), ("Account Number", 0.077, 0.219, 0.106, 0.013),
        ("ACC-1", 0.293, 0.219, 0.112, 0.013), ("Service Period", 0.077, 0.237, 0.09, 0.013),
        ("Jan 1, 2025 to Jan 31, 2025", 0.293, 0.237, 0.15, 0.013)]
USAGE = [("Usage", 0.077, 0.30, 0.05, 0.013), ("1,000 CCF", 0.293, 0.30, 0.09, 0.013)]


def _read(extra: list[tuple[str, float, float, float, float]], usage: Any = USAGE) -> dict[str, dict[str, Any]]:
    out = StationaryCombustionExtractor().extract(_measured_output(HEAD + usage + extra), TARGETS, "EV")
    return {c["field_name"]: c for c in out.candidates}


def _row(label: str, value: str, top: float = 0.34) -> list[tuple[str, float, float, float, float]]:
    return [(label, 0.077, top, 0.05, 0.013), (value, 0.293, top, 0.09, 0.013)]


# --- the reader keeps the second quantity -------------------------------------------------------------------------
def test_a_bill_with_ccf_and_billed_therms_keeps_both() -> None:
    fields = _read(_row("Billed Therms", "1,037"))
    assert (fields["activity_quantity"]["normalized_value"], fields["activity_quantity"]["unit"]) == (1000, "ccf")
    alt = fields["alternate_quantity"]
    assert (alt["raw_value"], alt["normalized_value"], alt["unit"]) == ("1,037", 103.7, "MMBtu")  # 1,037 x 0.1
    assert alt["record_index"] == fields["activity_quantity"]["record_index"]
    basis = fields["quantity_basis"]
    assert basis["normalized_value"] == "alternate"  # the bill bills in therms
    assert "two_quantities" in basis["validation_flags"]


def test_therms_count_by_default_when_neither_says_billed() -> None:
    # PRO-115: the bill's CCF is the meter reading; the therms are what is billed.
    fields = _read(_row("Total Therms", "1,037"))
    assert fields["quantity_basis"]["normalized_value"] == "alternate"


def test_the_volume_counts_when_only_the_volume_is_called_billed() -> None:
    billed = [("Billed Usage", 0.077, 0.30, 0.05, 0.013), ("1,000 CCF", 0.293, 0.30, 0.09, 0.013)]
    fields = _read(_row("Total Therms", "1,037"), usage=billed)
    assert fields["quantity_basis"]["normalized_value"] == "primary"


BILLED_CCF = [("Billed CCF", 0.077, 0.30, 0.05, 0.013), ("1,000", 0.293, 0.30, 0.09, 0.013)]


def test_a_billed_ccf_label_value_row_with_total_therms_is_read_and_therms_count_by_default() -> None:
    """Fictional layout: "Billed CCF | 1,000" with "Total Therms | 1,037" read no quantity at all."""

    fields = _read(_row("Total Therms", "1,037"), usage=BILLED_CCF)
    quantity = fields["activity_quantity"]
    assert (quantity["raw_value"], quantity["normalized_value"], quantity["unit"]) == ("1,000", 1000, "ccf")
    assert fields["alternate_quantity"]["normalized_value"] == 103.7
    assert fields["quantity_basis"]["normalized_value"] == "alternate"  # therms by default, the CCF stays beside it
    assert "two_quantities" in fields["quantity_basis"]["validation_flags"]


def test_a_billed_ccf_row_alone_is_a_single_quantity() -> None:
    fields = _read([], usage=BILLED_CCF)
    assert (fields["activity_quantity"]["normalized_value"], fields["activity_quantity"]["unit"]) == (1000, "ccf")
    assert "alternate_quantity" not in fields and "quantity_basis" not in fields


def test_the_inline_form_is_read_too() -> None:
    fields = _read([("Billed Therms: 1,037", 0.077, 0.34, 0.3, 0.013)])
    assert fields["alternate_quantity"]["normalized_value"] == 103.7


@pytest.mark.parametrize("extra", [
    [],  # one quantity
    _row("Billed Therms", "3,000"),  # not the same usage (a typical heat content gives about 103 MMBtu)
    _row("Therms Year To Date", "1,037"),
    _row("Last Year Billed Therms", "1,037"),
    _row("Therm Factor", "1.037"),
    _row("Billed Therms", "$1,037"),
    _row("Therms", "1,037"),  # a bare column header word: no usage word
    _row("Billed Therms", "1,037") + _row("Total Therms", "1,040", top=0.36),  # two candidates: not guessed
])
def test_it_stays_silent_when_unsure(extra: list[tuple[str, float, float, float, float]]) -> None:
    fields = _read(extra)
    assert "alternate_quantity" not in fields and "quantity_basis" not in fields
    assert fields["activity_quantity"]["normalized_value"] == 1000  # the first quantity is never touched


def test_only_natural_gas_with_a_volume_first() -> None:
    assert bill_alternate.find_alternate([], 1000, "ccf", "propane") is None
    assert bill_alternate.find_alternate([], 100, "MMBtu", "natural_gas") is None


# --- the record: one primary, one alternate, only one counts ------------------------------------------------------
def _store(basis: str | None = "primary", decided: str | None = None) -> FakeStore:
    """One bill. ``basis``: the reader's default; ``decided``: a person's decision on it (accepted or edited)."""

    record = {**_gas(1000), "activity_quantity": (1000, "ccf"), "activity_unit": ("ccf", None),
              "alternate_quantity": (103.7, "MMBtu")}
    if basis:
        record["quantity_basis"] = (basis, None)
    store = FakeStore()
    store.add_document("D1", "CT-S1-FUELQTY", [record])
    kept = []
    for review in store.reviews["D1"]:
        if review["field_name"] == "quantity_basis":
            if decided is None:
                continue
            if decided != basis:
                review = {**review, "decision": "edited", "reviewed_value": decided}
        kept.append(review)
    store.reviews["D1"] = kept
    return store


def _co2(response: dict[str, Any]) -> float:
    return float(response["categories"]["stationary_combustion"]["total_mass_t"]["CO2"])


def test_the_default_is_the_readers_choice() -> None:
    assert _co2(run(_store("primary"))) == pytest.approx(CCF_T, rel=1e-12)
    assert _co2(run(_store("alternate"))) == pytest.approx(THERM_T, rel=1e-12)


def test_the_company_unit_of_a_located_workbook_decides_when_nobody_chose() -> None:
    reported = {GAS_KC: {"quantity": 1000, "unit": "therms"}}
    assert _co2(run(_store("primary"), reported_activity=reported)) == pytest.approx(THERM_T, rel=1e-12)
    in_ccf = {GAS_KC: {"quantity": 1000, "unit": "ccf"}}
    assert _co2(run(_store("alternate"), reported_activity=in_ccf)) == pytest.approx(CCF_T, rel=1e-12)


def test_a_per_line_company_unit_setting_wins_over_the_workbook() -> None:
    response = run(_store("primary"), reported_activity={GAS_KC: {"quantity": 1000, "unit": "ccf"}},
                   company_units={GAS_KC: "therm"})
    assert _co2(response) == pytest.approx(THERM_T, rel=1e-12)


def test_a_person_who_chose_beats_the_company_unit() -> None:
    therms = {GAS_KC: {"quantity": 1000, "unit": "therms"}}
    assert _co2(run(_store("primary", decided="primary"), reported_activity=therms)) == pytest.approx(CCF_T, rel=1e-12)
    in_ccf = {GAS_KC: {"quantity": 1000, "unit": "ccf"}}
    assert _co2(run(_store("primary", decided="alternate"), reported_activity=in_ccf)) == pytest.approx(
        THERM_T, rel=1e-12)


def test_only_one_quantity_ever_counts() -> None:
    for store in (_store("primary"), _store("alternate"), _store("primary", decided="alternate")):
        counted = _co2(run(store))
        assert counted in (pytest.approx(CCF_T, rel=1e-12), pytest.approx(THERM_T, rel=1e-12))
        assert counted != pytest.approx(CCF_T + THERM_T, rel=1e-6)


def test_a_company_unit_the_bill_does_not_print_changes_nothing() -> None:
    mmbtu_only = {GAS_KC: {"quantity": 1000, "unit": "gal"}}  # no dimension match with either quantity
    assert _co2(run(_store("primary"), reported_activity=mmbtu_only)) == pytest.approx(CCF_T, rel=1e-12)


def test_a_record_with_one_quantity_is_untouched_by_a_company_unit() -> None:
    store = FakeStore()
    store.add_document("D1", "CT-S1-FUELQTY", [_gas(100)])  # 100 MMBtu
    response = run(store, company_units={GAS_KC: "ccf"})
    assert _co2(response) == pytest.approx(100 * 53.06 / 1000, rel=1e-12)


# --- accept all never decides which quantity counts, company_units is validated ----------------------------------
def test_accept_all_leaves_the_choice_of_quantity_to_a_person() -> None:
    store = _store("alternate")
    store.reviews["D1"] = []
    for item in store.results["D1"][0]["items"]:
        item.update(evidence_id="EV-1", document_id="D1", display_label=item["field_name"],
                    candidate_id=f"candidate::EV-1::D1::{item['field_name']}::r1")
        if item["field_name"] == "quantity_basis":
            item["validation_flags"] = ["two_quantities"]
    plan = plan_accept_all(store.results["D1"], [], document_id="D1")
    assert "quantity_basis" not in {c["field_name"] for c in plan.accept}
    assert {c["field_name"] for c in plan.accept} >= {"activity_quantity", "alternate_quantity"}
    assert [s["reason"] for s in plan.skipped if s["field"].endswith("::quantity_basis::r1")] == ["flagged"]


def test_company_units_is_validated() -> None:
    from backend.app.services.engagement_recalculation_service import validate_recalculation_settings as check

    check({"company_units": {GAS_KC: "therm"}})
    for bad in ({GAS_KC: "furlongs"}, {GAS_KC: 5}, {"": "therm"}, ["therm"]):
        with pytest.raises(ValueError):
            check({"company_units": bad})


# --- review: a quantity a person rejected never becomes the one that counts ----------------------------------------
def _with_alternate(decision: str | None, basis: str | None = "primary", decided: str | None = None) -> FakeStore:
    """``_store`` with the second quantity (therms) decided as ``decision`` (None: nobody decided it)."""

    store = _store(basis, decided)
    kept = []
    for review in store.reviews["D1"]:
        if review["field_name"] == "alternate_quantity":
            if decision is None:
                continue
            if decision == "rejected":
                review = {**review, "decision": "rejected", "reviewed_value": None, "reviewed_unit": None}
        kept.append(review)
    store.reviews["D1"] = kept
    return store


def test_a_rejected_second_quantity_never_counts_whatever_the_company_unit_says() -> None:
    therms = {GAS_KC: {"quantity": 1000, "unit": "therms"}}
    response = run(_with_alternate("rejected"), reported_activity=therms)
    assert _co2(response) == pytest.approx(CCF_T, rel=1e-12)  # 5.444 t: the accepted ccf keeps counting
    assert response["awaiting_review"] == []


def test_a_rejected_second_quantity_never_counts_when_the_bill_bills_in_it() -> None:
    response = run(_with_alternate("rejected", basis="alternate"))
    assert _co2(response) == pytest.approx(CCF_T, rel=1e-12)
    assert response["awaiting_review"] == []


def test_a_second_quantity_nobody_accepted_does_not_replace_an_accepted_one_by_default() -> None:
    therms = {GAS_KC: {"quantity": 1000, "unit": "therms"}}
    assert _co2(run(_with_alternate(None, basis="alternate"))) == pytest.approx(CCF_T, rel=1e-12)
    assert _co2(run(_with_alternate(None), reported_activity=therms)) == pytest.approx(CCF_T, rel=1e-12)


def test_a_person_choosing_the_second_quantity_waits_for_it_to_be_accepted() -> None:
    response = run(_with_alternate(None, decided="alternate"))
    assert response["categories"]["stationary_combustion"] is None
    assert [(i["document_id"], i["fields"]) for i in response["awaiting_review"]] == [
        ("D1", ["activity_quantity"])]  # the counting quantity is now the therms, which nobody accepted


def test_a_rejected_first_quantity_lets_the_accepted_second_one_count() -> None:
    store = _store("primary")
    store.reviews["D1"] = [{**r, "decision": "rejected", "reviewed_value": None, "reviewed_unit": None}
                           if r["field_name"] == "activity_quantity" else r for r in store.reviews["D1"]]
    assert _co2(run(store)) == pytest.approx(THERM_T, rel=1e-12)


def test_a_waiting_record_names_the_open_choice() -> None:
    store = _store("primary")
    store.reviews["D1"] = [r for r in store.reviews["D1"] if r["field_name"] not in ("activity_quantity",
                                                                                      "alternate_quantity")]
    response = run(store)
    assert [(i["document_id"], i["fields"]) for i in response["awaiting_review"]] == [
        ("D1", ["activity_quantity", "alternate_quantity", "quantity_basis"])]
    undecided = _store("primary")
    undecided.reviews["D1"] = [r for r in undecided.reviews["D1"] if r["field_name"] not in (
        "activity_quantity", "quantity_basis")]
    assert [i["fields"] for i in run(undecided)["awaiting_review"]] == [["activity_quantity", "quantity_basis"]]
