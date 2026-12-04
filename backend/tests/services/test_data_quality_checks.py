"""Data quality checks: missing months, duplicates, overlapping and cross-year bills."""

from __future__ import annotations

from datetime import date

from backend.app.services.data_quality_checks import EvidenceRecord, run_checks

YEAR = (date(2025, 1, 1), date(2025, 12, 31))


def bill(document: str, start: str | None, end: str | None, quantity: float | None = 100.0, *,
         facility: str = "Facility A", account: str | None = "ACCT-1", category: str = "purchased_electricity",
         item: str | None = None, record: int | None = None, file_name: str | None = None,
         periodic: bool = True) -> EvidenceRecord:
    name = file_name or f"{document}.pdf"
    return EvidenceRecord(
        category=category, document_id=document, file_name=name,
        label=name if record is None else f"{name} (record {record})", facility=facility, item=item,
        account=account, start=date.fromisoformat(start) if start else None,
        end=date.fromisoformat(end) if end else None, amounts=(quantity,), unit="kWh", periodic=periodic,
    )


def monthly(document: str, months: list[int], **kwargs) -> list[EvidenceRecord]:
    ends = {2: 28, 4: 30, 6: 30, 9: 30, 11: 30}
    return [bill(document, f"2025-{m:02d}-01", f"2025-{m:02d}-{ends.get(m, 31)}", 100.0 + m, record=m, **kwargs)
            for m in months]


def triggers(findings: list[dict]) -> list[tuple[str, str]]:
    return [(f["check"], f["trigger"]) for f in findings]


def test_the_overlap_search_finds_exactly_the_pairs_of_the_all_pairs_loop_in_the_same_order() -> None:
    import random

    from backend.app.services import data_quality_checks as dq

    rng = random.Random(160)
    for _ in range(300):
        records = []
        for n in range(rng.randint(0, 40)):
            start = date(2025, 1, 1).toordinal() + rng.randint(0, 120)
            length = rng.choice([0, 0, 1, 2, 5, 30, 31, 90, 200])
            first, last = date.fromordinal(start), date.fromordinal(start + length)
            records.append(bill(f"D{n % 7}", first.isoformat(), last.isoformat(), 100.0 + n, record=n))
        spans = [(r, s) for r in records if (s := dq._span(r)) is not None]
        brute = [(a.label, b.label) for i, (a, sa) in enumerate(spans) for b, sb in spans[i + 1:]
                 if dq._overlap_days(sa, sb) >= dq.OVERLAP_MIN_DAYS]
        fast = [(a.label, b.label) for _, (a, sa), later in dq._later_candidates(spans) for b, sb in later
                if dq._overlap_days(sa, sb) >= dq.OVERLAP_MIN_DAYS]
        assert fast == brute
    assert list(dq._later_candidates([])) == []


def test_a_full_year_of_bills_raises_nothing() -> None:
    assert run_checks(monthly("BILLS", list(range(1, 13))), YEAR) == []
    # Two half-year bills sharing the meter-read day, and a bill a few days short at year end.
    assert run_checks([bill("A1", "2025-01-01", "2025-07-01"), bill("A2", "2025-07-01", "2025-12-29")], YEAR) == []


def test_missing_months_are_named_per_facility_and_source() -> None:
    findings = run_checks(monthly("BILLS", [1, 2, 5, 6, 7, 8, 9, 10, 11, 12]), YEAR)
    assert triggers(findings) == [("Q-001", "missing_month")]
    assert findings[0]["detail"]["missing_months"] == ["Mar 2025", "Apr 2025"]
    assert findings[0]["detail"]["coverage_percent"] == 83.3
    assert "Facility A electricity: no bill covers Mar 2025, Apr 2025" in findings[0]["message"]
    # Another facility's bills do not fill this one's gap.
    other = monthly("OTHER", [3, 4], facility="Facility B")
    assert ("Q-001", "missing_month") in triggers(run_checks(monthly("BILLS", [1, 2, 5, 6, 7, 8, 9, 10, 11, 12]) + other, YEAR))


def test_a_short_gap_inside_a_month_is_an_incomplete_year() -> None:
    findings = run_checks([bill("A1", "2025-01-01", "2025-06-10"), bill("A2", "2025-06-20", "2025-12-31")], YEAR)
    assert triggers(findings) == [("Q-001", "incomplete_year")]
    assert findings[0]["detail"]["gaps"] == ["2025-06-11 to 2025-06-19"]
    assert findings[0]["severity"] == "review"


def test_the_same_bill_in_two_documents_is_a_duplicate_not_also_an_overlap() -> None:
    findings = run_checks([bill("A1", "2025-01-01", "2025-12-31", file_name="bill.pdf"),
                           bill("A2", "2025-01-01", "2025-12-31", file_name="bill (1).pdf")], YEAR)
    assert triggers(findings) == [("Q-003", "same_document_reuploaded_with_different_file_name")]
    assert findings[0]["documents"] == ["A1", "A2"] and findings[0]["severity"] == "warning"


def test_a_repeated_record_inside_a_larger_log_is_a_duplicate_counting_risk() -> None:
    log = monthly("LOG", list(range(1, 13)))
    statement = [bill("MARCH", "2025-03-01", "2025-03-31", 103.0)]
    findings = run_checks(log + statement, YEAR)
    assert triggers(findings) == [("Q-003", "duplicate_counting_risk")]
    assert findings[0]["records"] == ["LOG.pdf (record 3)", "MARCH.pdf"]


def test_overlapping_bills_for_the_same_account_count_days_twice() -> None:
    findings = run_checks([bill("ANNUAL", "2025-01-01", "2025-12-31", 800.0),
                           bill("Q1", "2025-01-01", "2025-03-31", 96.0)], YEAR)
    assert triggers(findings) == [("Q-004", "overlap_same_source_different_document_id")]
    assert findings[0]["detail"] == {"overlap_days": 90, "overlap_start": "2025-01-01", "overlap_end": "2025-03-31"}


def test_overlapping_bills_on_different_accounts_ask_whether_they_are_separate_meters() -> None:
    findings = run_checks([bill("ANNUAL", "2025-01-01", "2025-12-31", account="DVE-5520-B"),
                           bill("Q1", "2025-01-01", "2025-03-31", 96.0, account="KGE-7781-B")], YEAR)
    assert triggers(findings) == [("Q-004", "overlapping_period")]
    assert findings[0]["severity"] == "review" and "separate meters" in findings[0]["message"]


def test_different_fuels_at_one_site_do_not_overlap() -> None:
    gas = bill("GAS", "2025-01-01", "2025-12-31", category="stationary_combustion", item="natural_gas")
    oil = bill("OIL", "2025-01-01", "2025-12-31", category="stationary_combustion", item="fuel_oil_no_2")
    assert run_checks([gas, oil], YEAR) == []


def test_a_bill_across_the_year_end_says_how_it_was_split() -> None:
    findings = run_checks([bill("DEC", "2024-12-15", "2025-01-14"), *monthly("REST", list(range(2, 13)))], YEAR)
    cutoff = [f for f in findings if f["check"] == "Q-005"]
    assert len(cutoff) == 1 and cutoff[0]["severity"] == "info"
    assert cutoff[0]["detail"] == {"days_inside": 14, "days_total": 31, "share_percent": 45.2, "counted": "in_full"}
    assert cutoff[0]["trigger"] == "cross_year_counted_in_full"
    assert "14 days (45.2%)" in cutoff[0]["message"]


def test_a_bill_without_a_service_period_is_flagged_and_deliveries_are_events() -> None:
    findings = run_checks([bill("NODATES", None, None)], YEAR)
    assert triggers(findings) == [("N-003", "date_missing")]
    # Fuel delivered on two days: no "missing month", but the same delivery in two files is a duplicate.
    deliveries = [bill("LOG", "2025-02-10", "2025-02-10", 450.0, category="stationary_combustion", item="diesel",
                       periodic=False),
                  bill("LOG2", "2025-02-10", "2025-02-10", 450.0, category="stationary_combustion", item="diesel",
                       periodic=False, file_name="LOG.csv")]
    assert triggers(run_checks(deliveries, YEAR)) == [("Q-003", "same_document_reuploaded_with_different_file_name")]
    assert run_checks(deliveries[:1], YEAR) == []


def test_without_a_reporting_period_only_the_document_checks_run() -> None:
    findings = run_checks(monthly("BILLS", [1, 2]) + [bill("COPY", "2025-01-01", "2025-01-31", 101.0)], (None, None))
    assert triggers(findings) == [("Q-003", "duplicate_counting_risk")]


# --- Two meters on one bill; wording for records nobody accepted ----------------------------------------------------
def _on_meter(meter: str, record: int, **kwargs) -> EvidenceRecord:
    from dataclasses import replace

    return replace(bill("BILL-1", "2025-03-01", "2025-03-30", 100.0 + record, record=record, **kwargs), meter=meter)


def test_two_different_meters_on_one_bill_are_not_counted_twice() -> None:
    findings = run_checks([_on_meter("MTR-A1", 1), _on_meter("MTR-A2", 2)], YEAR)
    assert [t for t in triggers(findings) if t[0] == "Q-004"] == []


def test_the_same_meter_twice_on_one_bill_is_still_an_overlap() -> None:
    findings = run_checks([_on_meter("MTR-A1", 1), _on_meter(" mtr-a1 ", 2)], YEAR)
    assert ("Q-004", "overlapping_period") in triggers(findings)


def test_a_line_with_no_meter_beside_a_metered_one_is_still_flagged() -> None:
    from dataclasses import replace

    findings = run_checks([_on_meter("MTR-A1", 1), replace(_on_meter("MTR-A1", 2), meter=None)], YEAR)
    assert ("Q-004", "overlapping_period") in triggers(findings)


def _unaccepted(record: EvidenceRecord) -> EvidenceRecord:
    from dataclasses import replace

    return replace(record, accepted=False)


def test_a_bill_outside_the_period_nobody_accepted_is_not_said_to_be_counted() -> None:
    old = bill("OLD", "2024-01-03", "2024-02-01", record=None)
    [accepted] = [f for f in run_checks([old], YEAR) if f["trigger"] == "outside_period_counted"]
    assert "counted in full because it was accepted" in accepted["message"]
    assert accepted["detail"]["counted"] == "in_full"
    [pending] = [f for f in run_checks([_unaccepted(old)], YEAR) if f["trigger"] == "outside_period_counted"]
    assert "counted in full because it was accepted" not in pending["message"]
    assert "not accepted or counted yet" in pending["message"] and "if accepted" in pending["message"]
    assert pending["detail"]["counted"] == "not_accepted"


def test_a_cross_year_bill_and_a_missing_period_nobody_accepted_say_so() -> None:
    across = _unaccepted(bill("X", "2024-12-20", "2025-01-20"))
    [cross] = [f for f in run_checks([across], YEAR) if f["trigger"] == "cross_year_counted_in_full"]
    assert "accepted amount is counted in full" not in cross["message"] and "not accepted" in cross["message"]
    undated = bill("U", None, None)
    [said] = [f for f in run_checks([undated], YEAR) if f["trigger"] == "date_missing"]
    assert said["message"].endswith("so it is counted in full. Check the dates it covers.")
    [pending] = [f for f in run_checks([_unaccepted(undated)], YEAR) if f["trigger"] == "date_missing"]
    assert "so it is counted in full" not in pending["message"] and "if accepted it would be counted" in pending["message"]
    assert pending["detail"]["counted"] == "not_accepted"


def test_an_overlap_of_unaccepted_bills_does_not_say_days_are_counted_twice() -> None:
    a, b = _unaccepted(bill("A", "2025-03-01", "2025-03-31")), _unaccepted(bill("B", "2025-03-15", "2025-04-15"))
    [f] = [f for f in run_checks([a, b], YEAR) if f["check"] == "Q-004"]
    assert "would be counted twice if both were accepted" in f["message"]
