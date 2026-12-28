"""A subtotal or grand total the document prints is no record of its own beside the lines it adds up.

Fake replies only: no network, no paid call, no database. Every document here is fictional."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services import ai_first_extraction as af
from backend.tests.services.test_ai_first_extraction import ELEC, FakeAI, aliases, by, rd, run

DOUBLE = af.POSSIBLE_DOUBLE_COUNT
PERIOD = "Billing Period 07/01/2025 - 07/31/2025"
LINES = (("Cedar Works", "QA-700101", "110,200"), ("Cedar Works", "QA-700102", "45,310"),
         ("Birch Yard", "QB-880201", "60,000"), ("Birch Yard", "QB-880202", "95,510"))
CEDAR, BIRCH, GRAND = "155,510", "155,510", "311,020"  # two sites with equal figures
TOTAL_ROWS = [(2, f"Cedar Works usage {CEDAR} kWh"), (2, f"Birch Yard usage {BIRCH} kWh"),
              (2, f"All usage {GRAND} kWh"), (2, "Ash Depot usage 7,777 kWh")]


def bill(lines: tuple[tuple[str, str, str], ...] = LINES, account: bool = True) -> list[tuple[int, str]]:
    head = [(1, "Larkfield Power Company - Electricity Bill"),
            (1, "Account Number LPC-30918" if account else "Customer copy"), (1, PERIOD),
            (1, "Site | Meter Number | kWh Used")]
    return head + [(1, f"{site} | {meter} | {kwh}") for site, meter, kwh in lines] + TOTAL_ROWS


def record(rows: list[tuple[int, str]], line: str, kwh: str, site: str | None = None, meter: str | None = None,
           start: bool = True, end: bool = True) -> dict[str, Any]:
    at = aliases(rows)
    readings = [rd("activity_quantity", kwh, line, at[line] if line in at else at[kwh], "kWh")]
    if site:
        readings.append(rd("facility_name", site, line if site in line else site, at[line if site in line else site]))
    if meter:
        readings.append(rd("meter_number", meter, meter, at[meter]))
    if start:
        readings.append(rd("service_period_start", "07/01/2025", PERIOD, at[PERIOD]))
    if end:
        readings.append(rd("service_period_end", "07/31/2025", PERIOD, at[PERIOD]))
    return {"readings": readings}


def total(rows: list[tuple[int, str]], line: str, kwh: str, site: str | None = None, **dates: bool) -> dict[str, Any]:
    return record(rows, line, kwh, site, **dates)


def read(rows: list[tuple[int, str]], *records: dict[str, Any],
         decisions: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    reply = {"document_kind": "electricity_bill", "kind_quote": "Electricity Bill", "kind_line": "L1",
             "document_values": [], "records": list(records)}
    if decisions is None:
        outcome, _ = run(ELEC, rows, FakeAI(reply))
        return outcome.outcome.result
    original = af.AiFirstExtraction.run

    def with_decisions(self: af.AiFirstExtraction, **kwargs: Any) -> af.AiFirstOutcome:
        return original(self, **kwargs, decisions=decisions)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(af.AiFirstExtraction, "run", with_decisions)
        outcome, _ = run(ELEC, rows, FakeAI(reply))
    return outcome.outcome.result


def shown(result: dict[str, Any]) -> list[tuple[float, bool]]:
    """(quantity, flagged possible double) of each record, in order."""

    return [(i["normalized_value"], DOUBLE in i["validation_flags"])
            for _, i in sorted(by(result["items"], "activity_quantity").items(), key=lambda kv: kv[0] or 0)]


ONE_SITE = bill(LINES[:2])


@pytest.mark.parametrize(("start", "end"), [(True, True), (False, True)])
def test_subtotal_with_or_without_its_start_is_no_record(start: bool, end: bool) -> None:
    result = read(ONE_SITE, total(ONE_SITE, f"Cedar Works usage {CEDAR} kWh", CEDAR, "Cedar Works",
                                  start=start, end=end))
    assert result["record_count"] == 2
    assert sorted(shown(result)) == [(45.31, False), (110.2, False)]


def test_lines_the_ai_read_too_keep_no_flag_from_the_total() -> None:
    lines = [record(ONE_SITE, k, k, s, m) for s, m, k in LINES[:2]]
    result = read(ONE_SITE, *lines, total(ONE_SITE, f"Cedar Works usage {CEDAR} kWh", CEDAR, "Cedar Works",
                                              start=False))
    assert sorted(shown(result)) == [(45.31, False), (110.2, False)]


def test_subtotal_with_no_dates_at_all_is_kept() -> None:
    result = read(ONE_SITE, total(ONE_SITE, f"Cedar Works usage {CEDAR} kWh", CEDAR, "Cedar Works",
                                  start=False, end=False))
    assert result["record_count"] == 3  # no end date to hold it to: every record stays, the lines flagged


def test_a_subtotal_per_site_and_a_grand_total_over_two_sites_of_equal_figures() -> None:
    rows = bill()
    result = read(rows, total(rows, f"Cedar Works usage {CEDAR} kWh", CEDAR, "Cedar Works", start=False),
                  total(rows, f"Birch Yard usage {BIRCH} kWh", BIRCH, "Birch Yard"),
                  total(rows, f"All usage {GRAND} kWh", GRAND, start=False))
    assert result["record_count"] == 4
    assert sorted(shown(result)) == [(45.31, False), (60.0, False), (95.51, False), (110.2, False)]


def test_a_grand_total_stays_when_the_document_prints_no_account() -> None:
    rows = bill(account=False)
    result = read(rows, total(rows, f"All usage {GRAND} kWh", GRAND, start=False))
    assert result["record_count"] == 5 and all(flag for _, flag in shown(result))


def test_a_sum_that_is_not_exact_keeps_and_flags_every_record() -> None:
    lines = (LINES[0], ("Cedar Works", "QA-700102", "45,311"))
    rows = bill(lines)
    result = read(rows, total(rows, f"Cedar Works usage {CEDAR} kWh", CEDAR, "Cedar Works", start=False))
    assert result["record_count"] == 3 and all(flag for _, flag in shown(result))


def test_a_total_missing_its_start_flags_the_lines_both_readers_found() -> None:
    lines = (LINES[0], ("Cedar Works", "QA-700102", "45,311"))
    rows = bill(lines)
    both = [record(rows, k, k, s, m) for s, m, k in lines]
    result = read(rows, *both, total(rows, f"Cedar Works usage {CEDAR} kWh", CEDAR, "Cedar Works", start=False))
    assert result["record_count"] == 3 and all(flag for _, flag in shown(result))


def test_a_site_with_one_line_keeps_the_repeat_beside_it() -> None:
    lines = (*LINES[:2], ("Ash Depot", "QC-990301", "7,777"))
    rows = bill(lines)
    both = [record(rows, k, k, s, m) for s, m, k in lines]
    result = read(rows, *both, total(rows, "Ash Depot usage 7,777 kWh", "7,777", "Ash Depot", start=False),
                  total(rows, f"Cedar Works usage {CEDAR} kWh", CEDAR, "Cedar Works"))
    assert result["record_count"] == 4  # one line and its repeat: both stay and are flagged
    assert sorted(shown(result)) == [(7.777, True), (7.777, True), (45.31, False), (110.2, False)]


def test_a_third_meter_that_happens_to_equal_the_sum_is_a_line() -> None:
    lines = (*LINES[:2], ("Cedar Works", "QA-700103", CEDAR))
    rows = bill(lines)
    third = record(rows, "QA-700103", CEDAR, "Cedar Works", "QA-700103", start=False)
    result = read(rows, third)
    assert result["record_count"] == 3
    assert sorted(q for q, _ in shown(result)) == [45.31, 110.2, 155.51]


@pytest.mark.parametrize("decisions", [
    [{"review_decision_id": "d1", "decision": "accepted",
      "candidate_snapshot": {"field_name": "activity_quantity", "normalized_value": 155.51}}],
    [{"review_decision_id": "d1", "decision": "rejected",
      "candidate_snapshot": {"field_name": "facility_name", "record_key": "r3:Cedar_Works:..2025-07-31"}}],
])
def test_a_total_a_person_decided_on_is_kept(decisions: list[dict[str, Any]]) -> None:
    result = read(ONE_SITE, total(ONE_SITE, f"Cedar Works usage {CEDAR} kWh", CEDAR, "Cedar Works", start=False),
                  decisions=decisions)
    assert result["record_count"] == 3


def test_a_decision_on_a_line_keeps_no_total() -> None:
    decisions = [{"review_decision_id": "d1", "decision": "accepted", "candidate_snapshot": {
        "field_name": "activity_quantity", "normalized_value": 110.2,
        "record_key": "r1:QA-700101:2025-07-01..2025-07-31"}}]
    result = read(ONE_SITE, total(ONE_SITE, f"Cedar Works usage {CEDAR} kWh", CEDAR, "Cedar Works", start=False),
                  decisions=decisions)
    assert result["record_count"] == 2
