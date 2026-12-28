"""A subtotal or grand total the document prints is no record of its own beside the lines it adds up.

Fake replies only: no network, no paid call, no database. Every document here is fictional."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services import ai_first_extraction as af
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.tests.services.test_ai_first_extraction import ELEC, FakeAI, aliases, by, rd, run

DOUBLE = af.POSSIBLE_DOUBLE_COUNT
PERIOD = "Billing Period 07/01/2025 - 07/31/2025"
LINES = (("Cedar Works", "QA-700101", "110,200"), ("Cedar Works", "QA-700102", "45,310"),
         ("Birch Yard", "QB-880201", "60,000"), ("Birch Yard", "QB-880202", "95,510"))
CEDAR, BIRCH, GRAND = "155,510", "155,510", "311,020"  # two sites with equal figures
TOTAL_ROWS = [(2, f"Cedar Works usage {CEDAR} kWh"), (2, f"Birch Yard usage {BIRCH} kWh"),
              (2, f"All locations {GRAND} kWh"), (2, "Ash Depot usage 7,777 kWh")]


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
                  total(rows, f"All locations {GRAND} kWh", GRAND, start=False))
    assert result["record_count"] == 4
    assert sorted(shown(result)) == [(45.31, False), (60.0, False), (95.51, False), (110.2, False)]


def test_a_grand_total_stays_when_the_document_prints_no_account() -> None:
    rows = bill(account=False)
    result = read(rows, total(rows, f"All locations {GRAND} kWh", GRAND, start=False))
    assert result["record_count"] == 5 and all(flag for _, flag in shown(result))


def test_a_sum_that_is_not_exact_keeps_and_flags_every_record() -> None:
    lines = (LINES[0], ("Cedar Works", "QA-700102", "45,311"))
    rows = bill(lines)
    result = read(rows, total(rows, f"Cedar Works usage {CEDAR} kWh", CEDAR, "Cedar Works", start=False))
    assert result["record_count"] == 3 and all(flag for _, flag in shown(result))


def test_a_doubtful_total_flags_itself_and_not_the_lines_both_readers_found() -> None:
    lines = (LINES[0], ("Cedar Works", "QA-700102", "45,311"))
    rows = bill(lines)
    both = [record(rows, k, k, s, m) for s, m, k in lines]
    result = read(rows, *both, total(rows, f"Cedar Works usage {CEDAR} kWh", CEDAR, "Cedar Works", start=False))
    assert result["record_count"] == 3
    assert sorted(shown(result)) == [(45.311, False), (110.2, False), (155.51, True)]


def test_a_site_with_one_line_keeps_the_repeat_beside_it() -> None:
    lines = (*LINES[:2], ("Ash Depot", "QC-990301", "7,777"))
    rows = bill(lines)
    both = [record(rows, k, k, s, m) for s, m, k in lines]
    result = read(rows, *both, total(rows, "Ash Depot usage 7,777 kWh", "7,777", "Ash Depot", start=False),
                  total(rows, f"Cedar Works usage {CEDAR} kWh", CEDAR, "Cedar Works"))
    assert result["record_count"] == 4  # one line and its repeat: both stay, the repeat flagged
    assert sorted(shown(result)) == [(7.777, False), (7.777, True), (45.31, False), (110.2, False)]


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


# --- the document itself must print the figure as a total -----------------------------------------------------------

def combined(records: list[tuple[str, str | None, str | None, float]], printed: list[str],
             decisions: Any = ()) -> dict[str, Any]:
    """``combine`` on records given as (who read it, site, meter, MWh), with the document's lines as ``printed``."""

    targets = ExtractionTargetService().get_targets_for_canonical_type(ELEC)
    names = {t["field_id"] for t in targets}
    ai: list[af.AiRecord] = []
    rules: list[dict[str, Any]] = []
    for index, (who, site, meter, quantity) in enumerate(records, start=1):
        values = {"facility_name": site, "meter_number": meter, "activity_quantity": quantity,
                  "service_period_start": "2025-07-01", "service_period_end": "2025-07-31"}
        where = {"source_reference_id": f"s{index}"}
        if who in ("ai", "both"):
            record = af.AiRecord()
            for name, value in values.items():
                if value is not None:
                    raw = f"{round(value * 1000):,}" if name == "activity_quantity" else str(value)
                    record.add(af.Value(name, raw, value, "MWh" if name == "activity_quantity" else None,
                                        where, 0.6, True))
            ai.append(record)
        if who in ("rule", "both"):
            rules += [{"field_name": name, "normalized_value": values.get(name), "raw_value": values.get(name),
                       "unit": "MWh" if name == "activity_quantity" else None, "confidence": 0.9,
                       "source_reference": where, "validation_flags": [], "record_index": index}
                      for name in names]
    read_ = af.Read(kinds=[("electricity_bill", "", "")], spec=af.ELECTRICITY, records=ai)
    reader = af.AiFirstExtraction.__new__(af.AiFirstExtraction)
    result, counts, *_ = reader.combine(read_, {"items": rules}, targets, ELEC, [], af.ELECTRICITY, accounts=("a1",),
                                        decisions=decisions, printed=printed)
    return {**result, "left_out": counts.left_out}


METERED = [("both", "Cedar Works", "QA-1", 12.0), ("both", "Cedar Works", "QA-2", 8.0),
           ("ai", "Cedar Works", None, 20.0)]


@pytest.mark.parametrize("line", [
    "Total 20,000 kWh", "Subtotal | 20,000", "All meters 20,000", "Cedar Works usage 20,000",
    "Cedar Works consumption (kWh) 20,000", "Cedar Works usage: 20,000 kWh", "Total (MWh) 20",
    "Sub-total: 20,000 kWh", "Grand total 20,000", "Sum | 20,000", "Cedar Works | Total | 20,000",
    "Both meters 20,000 kWh $47,378.76", "Total electricity used 20,000 kWh ($1,234.50)", "Cedar Works billed usage 20,000",
])
def test_a_figure_printed_as_a_total_is_left_out(line: str) -> None:
    assert combined(METERED, [line])["record_count"] == 2


@pytest.mark.parametrize("line", [
    "Cedar Works | 20,000 kWh", "Cedar Works yard lights 20,000 kWh", "QA-2 total 20,000 kWh", "Total due $20,000",
    "Total amount 20,000", "Cedar Works usage charge 20,000 kWh at 0.1", "Birch Yard usage 20,000", "Total 120,000",
    "Total Logistics yard lights 20,000 kWh", "Yard lights total usage 20,000 kWh", "Birch Yard total 20,000 kWh",
    "Prior year total 20,000", "Total days billed 30 | 20,000", "Total charges | 20,000", "Total tax 30% 20,000",
    "Total 20,000.00", "Total last month 20,000", "Total line loss 20,000", "All meters except yard lights 20,000 kWh",
    "Cedar Works 20,000", "Usage 20,000 kWh", "06/30/2025 total 20,000",
])
def test_a_figure_not_printed_as_a_total_keeps_the_record_flagged(line: str) -> None:
    result = combined(METERED, [line])
    assert result["record_count"] == 3
    assert sorted(shown(result)) == [(8.0, False), (12.0, False), (20.0, True)]


def test_random_bills_with_no_printed_total_lose_no_line() -> None:
    import random

    for seed in range(600):
        draw = random.Random(seed)
        lines: list[tuple[str, str | None, str | None, float]] = []
        for site in ["Cedar Works", "Birch Yard", "Ash Depot"][:draw.randint(1, 3)]:
            for n in range(draw.randint(1, 4)):
                loose = draw.random() < 0.3
                who = draw.choice(["ai", "both"] if loose else ["both", "rule"])
                quantity = float(draw.choice([0, draw.randint(1, 30), -draw.randint(1, 9)]))
                lines.append((who, site, None if loose else f"{site[0]}-{n}", quantity))
        printed = [f"{site} | {meter or ''} | {round(q * 1000):,} kWh" for _, site, meter, q in lines]
        assert combined(lines, printed)["left_out"] == [], seed


@pytest.mark.parametrize("decision", [
    {"field_name": "facility_name", "normalized_value": None, "record_key": "r1:2025-07-01..2025-07-31"},
    {"field_name": "service_period_end", "normalized_value": "2025-07-30", "record_key": "r3:Cedar:..2025-07-30"},
    {"field_name": "activity_quantity", "normalized_value": 19.0, "record_key": "r3:Cedar_Works:..2025-07-31"},
    None,
])
def test_a_decision_that_may_be_the_totals_keeps_it(decision: dict[str, Any] | None) -> None:
    made = [{"review_decision_id": "d1", "decision": "accepted", "candidate_snapshot": decision}]
    result = combined(METERED, ["Total 20,000 kWh"], decisions=made)
    assert result["record_count"] == 3 and (20.0, True) in shown(result)


def test_a_decision_saved_while_the_ai_is_reading_counts() -> None:
    saved: list[dict[str, Any]] = []

    class Late(FakeAI):
        def structured(self, **kwargs: Any) -> Any:
            saved.append({"review_decision_id": "d1", "decision": "accepted", "candidate_snapshot": {
                "field_name": "activity_quantity", "normalized_value": 155.51}})
            return super().structured(**kwargs)

    reply = {"document_kind": "electricity_bill", "kind_quote": "Electricity Bill", "kind_line": "L1",
             "document_values": [], "records": [
                 total(ONE_SITE, f"Cedar Works usage {CEDAR} kWh", CEDAR, "Cedar Works", start=False)]}
    original = af.AiFirstExtraction.run
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(af.AiFirstExtraction, "run",
                      lambda self, **kw: original(self, **kw, decisions=lambda: list(saved)))
        outcome, _ = run(ELEC, ONE_SITE, Late(reply))
    assert outcome.outcome.result["record_count"] == 3


def test_the_summary_names_the_figure_left_out() -> None:
    reply = {"document_kind": "electricity_bill", "kind_quote": "Electricity Bill", "kind_line": "L1",
             "document_values": [], "records": [
                 total(ONE_SITE, f"Cedar Works usage {CEDAR} kWh", CEDAR, "Cedar Works")]}
    outcome, _ = run(ELEC, ONE_SITE, FakeAI(reply))
    summary = next(w for w in outcome.outcome.warnings if w.startswith(af.SUMMARY))
    assert "dropped 1 (printed_total 1)" in summary and f"{CEDAR} (155.51 MWh), Cedar Works" in summary


def test_twelve_months_and_an_annual_total_leave_the_months_unflagged() -> None:
    targets = ExtractionTargetService().get_targets_for_canonical_type(ELEC)
    months = []
    for month in range(1, 13):
        record = af.AiRecord()
        for name, value in (("facility_name", "Cedar Works"), ("activity_quantity", 10.0),
                            ("service_period_start", f"2025-{month:02d}-01"),
                            ("service_period_end", f"2025-{month:02d}-28")):
            record.add(af.Value(name, str(value), value, "MWh" if name == "activity_quantity" else None,
                                {"source_reference_id": f"m{month}-{name}"}, 0.6, True))
        months.append(record)
    rules = [{"field_name": name, "normalized_value": record.get(name), "raw_value": record.get(name),
              "unit": "MWh" if name == "activity_quantity" else None, "confidence": 0.9,
              "source_reference": {}, "validation_flags": [], "record_index": index}
             for index, record in enumerate(months, start=1) for name in record.values]
    year = af.AiRecord()
    for name, value in (("facility_name", "Cedar Works"), ("activity_quantity", 120.0),
                        ("service_period_end", "2025-12-28")):
        year.add(af.Value(name, str(value), value, "MWh" if name == "activity_quantity" else None,
                          {"source_reference_id": f"y-{name}"}, 0.6, True))
    read_ = af.Read(kinds=[("electricity_bill", "", "")], spec=af.ELECTRICITY, records=[*months, year])
    result, *_ = af.AiFirstExtraction.__new__(af.AiFirstExtraction).combine(
        read_, {"items": rules}, targets, ELEC, [], af.ELECTRICITY, printed=["Total 120"])
    assert [flag for _, flag in shown(result)].count(True) == 1 and result["record_count"] == 13


# --- labels and locations (the reading gaps) ------------------------------------------------------------------------

def test_a_run_log_location_does_not_replace_the_facility_the_document_names(tmp_path: Any) -> None:
    from backend.app.services.parser_service import ParserService
    from backend.app.services.stationary_combustion_extractor import StationaryCombustionExtractor

    targets = ExtractionTargetService().get_targets_for_canonical_type("CT-S1-FUELQTY")
    log = ("Facility: Quill Harbour Plant\nDate,Generator ID,Location,Run hours,Diesel used (gal)\n"
           "2025-01-03,GEN-7,Parts Warehouse,0.5,3\n2025-02-03,GEN-7,Parts Warehouse,0.5,4\n")
    path = tmp_path / "log.csv"
    path.write_text(log)
    parsed = ParserService().parse_document(path, "D", "R")
    found = StationaryCombustionExtractor().extract(parsed, targets, "E").candidates
    names = {c["normalized_value"] for c in found if c["field_name"] == "facility_name"}
    assert names == {"Quill Harbour Plant"}


def test_a_label_under_generator_is_no_generator(tmp_path: Any) -> None:
    from backend.app.services.extraction_candidate_service import ExtractionCandidateService
    from backend.app.services.parser_service import ParserService

    path = tmp_path / "statement.txt"
    path.write_text("Certificate retirement statement\nExample Attribute Registry (EXAR)\n"
                    "Generator\nGenerator location\nRegistry account\nAccount status\nOPEN\n")
    parsed = ParserService().parse_document(path, "D", "R")
    targets = [t for t in ExtractionTargetService().get_targets_for_canonical_type("CT-S2-EAC")
               if t["field_id"] == "generating_facility"]
    found = ExtractionCandidateService().generate_candidates(parsed, targets, evidence_id="E")
    assert [c["raw_value"] for c in found] == [None]


@pytest.mark.parametrize("line", [
    "Total days billed 30", "Total | 30.00", "Total charges | 30.00", "Total tax 30%", "Total rate 0.30",
    "Total number of days in period: 30",
])
def test_a_small_figure_is_no_total_for_a_line_that_counts_something_else(line: str) -> None:
    records: list[tuple[str, str | None, str | None, float]] = [
        ("both", "Cedar Works", "QA-1", 0.012), ("both", "Cedar Works", "QA-2", 0.018), ("ai", "Cedar Works", None, 0.03)]
    assert combined(records, ["Pool heater 30 kWh", line])["left_out"] == []


def test_a_site_with_total_in_its_name() -> None:
    records = [(who, "Total Logistics" if site else None, meter, q) for who, site, meter, q in METERED]
    assert combined(records, ["Total Logistics usage 20,000"])["record_count"] == 2
    assert combined(records, ["Total Logistics total 20,000"])["record_count"] == 2
    for line in ("Total Logistics 20,000", "Total Logistics yard lights 20,000 kWh", "Total Logistics | flat rate | 20,000"):
        assert combined(records, [line])["left_out"] == [], line


@pytest.mark.parametrize("label", ["Total Logistics yard lights {} kWh", "Yard lights total usage {} kWh",
                                   "Yard lights | Total | {}", "{} total yard lighting", "Total days 30 | {}"])
def test_random_bills_with_an_unmetered_line_that_prints_its_own_total_lose_no_line(label: str) -> None:
    import random

    for seed in range(600):
        draw = random.Random(seed)
        lines: list[tuple[str, str | None, str | None, float]] = []
        printed: list[str] = []
        for site in ["Total Logistics", "Cedar Works", "Birch Yard"][:draw.randint(1, 3)]:
            for n in range(draw.randint(2, 3)):
                lines.append(("both", site, f"{site[0]}M-{n}", float(draw.randint(1, 8))))
            if draw.random() < 0.7:
                quantity = float(draw.randint(2, 16))
                lines.append(("ai", site, None, quantity))
                printed.append(label.format(f"{round(quantity * 1000):,}"))
        assert combined(lines, printed)["left_out"] == [], seed


@pytest.mark.parametrize("holder", ["Cedar Works", "Cedar Works usage", None])
def test_lines_keep_their_flags_while_another_record_holds_the_totals_figure(holder: str | None) -> None:
    records: list[tuple[str, str | None, str | None, float]] = [
        ("rule", "Cedar Works", "QA-1", 12.0), ("rule", "Cedar Works", "QA-2", 8.0),
        ("ai", "Cedar Works", None, 20.0), ("rule", holder, "QA-3", 20.0)]
    result = combined(records, ["Cedar Works usage 20,000"])
    assert all(flag for _, flag in shown(result))
