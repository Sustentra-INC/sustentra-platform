"""Data quality checks: missing months, duplicates, overlapping and cross-year bills."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest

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


# --- Two meters on one bill; wording for records the totals do not count -------------------------------------------
def _on(meter: str | None, record: int, kind: str | None = "meter", **kwargs) -> EvidenceRecord:
    from dataclasses import replace

    return replace(bill("BILL-1", "2025-03-01", "2025-03-30", 100.0 + record, record=record, **kwargs), meter=meter,
                   meter_kind=kind)


def _q004(a: EvidenceRecord, b: EvidenceRecord) -> bool:
    return any(f["check"] == "Q-004" for f in run_checks([a, b], YEAR))


def test_two_different_meter_columns_on_one_bill_are_not_counted_twice() -> None:
    assert not _q004(_on("MTR-A1", 1), _on("MTR-A2", 2))


def test_the_same_meter_written_two_ways_is_still_an_overlap() -> None:
    assert _q004(_on("MTR-A1", 1), _on(" mtr-a1 ", 2))
    assert _q004(_on("PR-A1173", 1), _on("PRA1173", 2))
    assert _q004(_on("PR-A1173", 1), _on("PR A1173", 2))


def test_a_line_with_no_meter_beside_a_metered_one_is_still_flagged() -> None:
    assert _q004(_on("MTR-A1", 1), _on(None, 2, kind=None))


def test_invoice_ticket_or_tank_ids_do_not_tell_lines_apart() -> None:
    assert _q004(_on("INV-1001", 1, "other"), _on("INV-1002", 2, "other"))
    assert _q004(_on("INV-1001", 1, "other"), _on("INV-1001R", 2, "other"))
    assert _q004(_on("MTR-A1", 1, "meter"), _on("INV-1002", 2, "other"))
    assert _q004(_on("MTR-A1", 1, None), _on("MTR-A2", 2, None))  # an id of unknown kind is not a meter


def _state(record: EvidenceRecord, state: str, reason: str | None = None) -> EvidenceRecord:
    from dataclasses import replace

    return replace(record, count_state=state, not_counted_reason=reason)


def _only(findings: list[dict], trigger: str) -> dict:
    [found] = [f for f in findings if f["trigger"] == trigger]
    return found


def test_outside_period_wording_follows_what_the_totals_do() -> None:
    old = bill("OLD", "2024-01-03", "2024-02-01")
    counted = _only(run_checks([old], YEAR), "outside_period")
    assert "counted in full because it was accepted" in counted["message"]
    assert counted["detail"]["counted"] == "in_full"
    cases = {
        ("not_accepted", None): "It is not accepted, so it is not counted; once accepted and on a line it would be counted in full.",
        ("not_counted", "off_line"): "It is accepted but not counted: it is not on a calculation line.",
        ("not_counted", "held"): "It is accepted but not counted: it is held until a reviewer decides.",
        ("not_counted", "no_figure"): "It is accepted but not counted: its calculation line has no figure.",
        ("rejected", None): "It is rejected, so it is not counted.",
    }
    for (state, reason), text in cases.items():
        found = _only(run_checks([_state(old, state, reason)], YEAR), "outside_period")
        assert text in found["message"] and "because it was accepted" not in found["message"]
        assert found["detail"]["counted"] == state
        assert found["detail"].get("not_counted_reason") == reason


def test_cross_year_and_missing_period_wording_follow_what_the_totals_do() -> None:
    across = bill("X", "2024-12-20", "2025-01-20")
    assert "accepted amount is counted in full" in _only(run_checks([across], YEAR), "cross_year_counted_in_full")["message"]
    found = _only(run_checks([_state(across, "not_counted", "off_line")], YEAR), "cross_year_counted_in_full")
    assert "accepted amount is counted in full" not in found["message"] and "not on a calculation line" in found["message"]
    undated = bill("U", None, None)
    said = _only(run_checks([undated], YEAR), "date_missing")
    assert said["message"].endswith("so it is counted in full. Check the dates it covers.")
    pending = _only(run_checks([_state(undated, "not_counted", "off_line")], YEAR), "date_missing")
    assert "so it is counted in full" not in pending["message"] and "accepted but not counted" in pending["message"]
    assert pending["detail"] == {"counted": "not_counted", "not_counted_reason": "off_line"}


def test_an_overlap_of_records_not_counted_does_not_say_days_are_counted_twice() -> None:
    a, b = bill("A", "2025-03-01", "2025-03-31"), bill("B", "2025-03-15", "2025-04-15")
    [f] = [f for f in run_checks([a, b], YEAR) if f["check"] == "Q-004"]
    assert "are counted twice" in f["message"]
    [f] = [f for f in run_checks([_state(a, "not_accepted"), b], YEAR) if f["check"] == "Q-004"]
    assert "would be counted twice once both are counted" in f["message"]


def test_a_record_that_needs_more_evidence_says_so() -> None:
    old = bill("OLD", "2024-01-03", "2024-02-01")
    found = _only(run_checks([_state(old, "needs_evidence")], YEAR), "outside_period")
    assert "It needs more evidence, so it is not counted." in found["message"]
    assert found["detail"]["counted"] == "needs_evidence"


# --- Q-005 on a dated record (a delivery or fuel-card transaction), not a bill for a period -------------------------
def _dated(day: str | None, **kwargs) -> EvidenceRecord:
    return bill("DEL", day, day, 100.0, periodic=False, **kwargs)


def test_a_counted_delivery_dated_outside_the_period_is_flagged_with_the_counted_wording() -> None:
    from dataclasses import replace

    record = replace(_dated("2024-12-14"), count_state="in_full")
    [finding] = [f for f in run_checks([record], YEAR) if f["check"] == "Q-005"]
    assert finding["trigger"] == "outside_period" and finding["severity"] == "warning"
    assert "is dated 2024-12-14, outside the reporting period (2025-01-01 to 2025-12-31)" in finding["message"]
    assert "It is counted in full because it was accepted." in finding["message"]
    assert finding["detail"] == {"days_inside": 0, "dated": True, "records_outside": 1, "first_date": "2024-12-14",
                                 "last_date": "2024-12-14", "counted": "in_full"}


def test_a_dated_record_not_counted_says_so_and_one_inside_the_period_or_undated_raises_nothing() -> None:
    from dataclasses import replace

    [finding] = [f for f in run_checks([replace(_dated("2024-12-14"), count_state="not_accepted")], YEAR)
                 if f["check"] == "Q-005"]
    assert "not accepted, so it is not counted" in finding["message"]
    assert finding["detail"]["counted"] == "not_accepted"
    assert [f for f in run_checks([_dated("2025-06-01"), _dated("2025-01-01"), _dated("2025-12-31")], YEAR)
            if f["check"] == "Q-005"] == []
    assert [f for f in run_checks([_dated(None)], YEAR) if f["check"] in ("Q-005", "N-003")] == []


def test_a_documents_out_of_period_transactions_are_one_finding_with_a_count_and_date_range() -> None:
    from dataclasses import replace

    inside = _dated("2025-03-01")
    outs = [replace(_dated(d), label=f"CARD.pdf (record {n})", record_key=f"DEL:{n}")
            for n, d in enumerate(["2024-03-14", "2024-02-02", "2024-07-01"], start=1)]
    other = replace(_dated("2023-05-05"), document_id="OTHER", label="OTHER.pdf", record_key="OTHER:0")
    found = [f for f in run_checks([inside, *outs, other], YEAR) if f["check"] == "Q-005"]
    assert len(found) == 2  # one per document, not one per transaction
    [card] = [f for f in found if f["documents"] == ["DEL"]]
    assert card["detail"]["records_outside"] == 3 and (card["detail"]["first_date"], card["detail"]["last_date"]) == (
        "2024-02-02", "2024-07-01")
    assert "3 records are dated 2024-02-02 to 2024-07-01, outside the reporting period" in card["message"]
    assert len(card["record_refs"]) == 3


def test_a_montreal_gas_outside_the_period_says_it_is_reported_outside_scope_1() -> None:
    from dataclasses import replace

    record = replace(_dated("2024-05-01"), count_state="not_counted", not_counted_reason="montreal_gas")
    [finding] = [f for f in run_checks([record], YEAR) if f["check"] == "Q-005"]
    assert "reported outside Scope 1" in finding["message"] and finding["detail"]["not_counted_reason"] == "montreal_gas"


# --- Q-005 is one finding per document and counted state, whether the records are bills or dated ------------------
def test_a_documents_out_of_period_bills_are_one_finding_like_its_transactions() -> None:
    inside = bill("TWO", "2025-03-01", "2025-03-31", record=0, account="M-0")
    outs = [bill("TWO", "2024-01-01", "2024-01-31", record=1, account="M-1"),
            bill("TWO", "2024-02-01", "2024-02-29", record=2, account="M-2")]
    found = [f for f in run_checks([inside, *outs], YEAR) if f["trigger"] == "outside_period"]
    [one] = found
    assert one["detail"]["records_outside"] == 2
    assert (one["detail"]["first_date"], one["detail"]["last_date"]) == ("2024-01-01", "2024-02-29")
    assert "TWO.pdf: 2 records run 2024-01-01 to 2024-02-29, outside the reporting period" in one["message"]
    assert "dated" not in one["detail"] and len(one["record_refs"]) == 2


def test_grouping_is_per_counted_state_and_a_lone_bill_keeps_its_wording_and_days() -> None:
    a = bill("DOC", "2024-01-01", "2024-01-31", record=1, account="M-1")
    b = _state(bill("DOC", "2024-02-01", "2024-02-29", record=2, account="M-2"), "rejected")
    found = sorted((f for f in run_checks([a, b], YEAR) if f["trigger"] == "outside_period"),
                   key=lambda f: f["detail"]["counted"])
    assert [f["detail"]["counted"] for f in found] == ["in_full", "rejected"]
    assert all(f["detail"]["records_outside"] == 1 for f in found)
    assert "runs 2024-01-01 to 2024-01-31, outside the reporting period (2025-01-01 to 2025-12-31)" in found[0]["message"]
    assert "Check that this bill belongs to this engagement." in found[0]["message"]
    assert found[0]["detail"]["days_total"] == 31 and found[0]["detail"]["days_inside"] == 0


def test_the_old_trigger_id_is_gone_from_findings() -> None:
    old = bill("OLD", "2024-01-03", "2024-02-01")
    assert all(f["trigger"] != "outside_period_counted" for f in run_checks([old], YEAR))


# ---- short titles: one label per trigger, the message stays the detail ----
def test_every_finding_has_a_short_title_and_the_document_names() -> None:
    findings = run_checks([bill("A", "2025-01-01", "2025-01-31", file_name="FresnoDC_Gas_2025-07.pdf"),
                           bill("B", "2025-01-01", "2025-01-31", file_name="copy.pdf")], YEAR)
    dup = next(f for f in findings if f["trigger"] == "same_document_reuploaded_with_different_file_name")
    assert dup["title"] == "Same document twice"
    assert dup["document_refs"] == [{"document_id": "A", "file_name": "FresnoDC_Gas_2025-07.pdf"},
                                    {"document_id": "B", "file_name": "copy.pdf"}]
    assert dup["message"].startswith("FresnoDC_Gas_2025-07.pdf and copy.pdf hold the same 1 record")
    assert all(1 <= len(f["title"].split()) <= 5 for f in findings)


def test_titles_by_trigger() -> None:
    from backend.app.services.data_quality_checks import _title

    cases = {
        ("missing_month", "purchased_electricity"): "Missing months",
        ("incomplete_year", "purchased_electricity"): "Period gap",
        ("duplicate_statement_in_same_file", "purchased_electricity"): "Statement printed twice",
        ("same_document_reuploaded_with_different_file_name", "mobile_combustion"): "Same document twice",
        ("duplicate_period_amount_with_different_invoice_id", "purchased_electricity"): "Same bill on two documents",
        ("duplicate_period_amount_with_different_invoice_id", "mobile_combustion"): "Same fill-up on two documents",
        ("duplicate_counting_risk", "stationary_combustion"): "Possible duplicate",
        ("duplicate_counting_risk", "mobile_combustion"): "Same fill-up twice",
        ("revised_bill_replaces_earlier", "purchased_electricity"): "Bill revised",
        ("overlapping_period", "purchased_electricity"): "Overlapping days",
        ("overlap_same_source_different_document_id", "purchased_electricity"): "Overlapping bills",
        ("cross_year_counted_in_full", "purchased_electricity"): "Bill crosses period edge",
        ("outside_period", "purchased_electricity"): "Outside reporting period",
        ("date_missing", "purchased_electricity"): "No service period",
    }
    for (trigger, category), title in cases.items():
        assert _title(trigger, category) == title


def test_the_fuel_variant_says_fill_ups_not_meters() -> None:
    a = bill("FLEET", "2025-01-01", "2025-03-31", account="****0193", category="mobile_combustion",
             item="diesel", record=1, periodic=False)
    b = bill("CARD", "2025-01-01", "2025-03-31", account="RL-0093", category="mobile_combustion",
             item="diesel", record=1, periodic=False)
    # One more record in the first document, so the two are not a whole document uploaded twice.
    extra = bill("FLEET", "2025-04-01", "2025-04-30", 55.0, account="****0193", category="mobile_combustion",
                 item="diesel", record=2, periodic=False)
    finding = next(f for f in run_checks([a, extra, b], YEAR)
                   if f["trigger"] == "duplicate_period_amount_with_different_invoice_id")
    assert finding["title"] == "Same fill-up on two documents"
    assert "separate fill-ups" in finding["message"] and "meters" not in finding["message"]


def test_missing_months_and_gaps_name_no_document_and_carry_a_summary() -> None:
    findings = run_checks(monthly("A", [1, 2, 5, 6, 7, 8, 9, 10, 11, 12]), YEAR)
    missing = next(f for f in findings if f["trigger"] == "missing_month")
    assert missing["title"] == "Missing months" and missing["summary"] == "Mar, Apr"
    assert missing["document_refs"] == []
    gap = run_checks([bill("A", "2025-01-15", "2025-12-31")], YEAR)
    found = next(f for f in gap if f["trigger"] == "incomplete_year" or f["trigger"] == "missing_month")
    assert found["document_refs"] == [] and found["summary"]


def test_cross_year_and_outside_period_carry_a_summary() -> None:
    findings = run_checks([bill("DEC", "2024-12-15", "2025-01-14"), bill("OLD", "2024-03-01", "2024-03-31")], YEAR)
    cross = next(f for f in findings if f["trigger"] == "cross_year_counted_in_full")
    assert cross["summary"] == "14 of 31 days in the period"
    outside = next(f for f in findings if f["trigger"] == "outside_period")
    assert outside["summary"] == "1 Mar – 31 Mar"


@pytest.mark.parametrize("category", ["natural_gas", "purchased_electricity", "purchased_steam"])
@pytest.mark.parametrize("june", [{"amounts": (None,)}, {"rejected": True}], ids=["left empty", "rejected"])
def test_a_month_without_a_quantity_that_counts_is_not_covered(category: str, june: dict) -> None:
    year = [replace(r, category=category) for r in monthly("BILLS", list(range(1, 13)))]
    year[5] = replace(year[5], **june)
    found = run_checks(year, YEAR)
    assert [f["detail"]["missing_months"] for f in found if f["trigger"] == "missing_month"] == [["Jun 2025"]]


def test_a_year_of_empty_records_is_missing_every_month_and_a_zero_covers_its_month() -> None:
    year = monthly("BILLS", list(range(1, 13)))
    empty = run_checks([replace(r, amounts=(None,)) for r in year], YEAR)
    assert len(next(f for f in empty if f["trigger"] == "missing_month")["detail"]["missing_months"]) == 12
    assert "missing_month" not in [f["trigger"] for f in run_checks([replace(r, amounts=(0.0,)) for r in year], YEAR)]


# A record read by Sustentra's AI has no "meter column" id, so two meters of one bill were reported as counted twice.
def _numbered(number: str | None, record: int, hint: str | None = None) -> EvidenceRecord:
    from dataclasses import replace

    return replace(_on(hint, record, None), meter_number=number)


def test_two_clearly_read_meter_numbers_on_one_bill_are_not_counted_twice() -> None:
    assert not _q004(_numbered("OE-551073", 1, "OE-551073"), _numbered("OE-551074", 2, "OE-551074"))
    assert not _q004(_numbered("OE-551073", 1, "Toledo"), _numbered("OE-551074", 2, "Toledo"))


@pytest.mark.parametrize(("one", "other"), [
    ("OE-551073", "OE-551073"), ("OE-551073", "oe 551073"), ("OE-551073", "OE551073"), ("Main", "main"),
    ("OE-551073", None), (None, None), ("", "OE-551073"),
])
def test_the_same_or_a_missing_meter_number_is_still_flagged(one: str | None, other: str | None) -> None:
    assert _q004(_numbered(one, 1), _numbered(other, 2))


@pytest.mark.parametrize(("item", "decision", "clear"), [
    ({"normalized_value": "OE-1"}, None, "OE-1"),
    ({"normalized_value": "OE-1", "validation_flags": ["ai_suggested"]}, None, "OE-1"),
    ({"normalized_value": "OE-1", "validation_flags": ["ai_suggested", "ai_quote_not_found"]}, None, None),
    ({"normalized_value": "OE-1", "validation_flags": ["ai_disagrees"]}, None, None),
    ({"normalized_value": "OE-1", "validation_flags": ["ai_conflict"]}, None, None),
    ({"normalized_value": "  "}, None, None),
    ({"normalized_value": None}, None, None),
    ({"normalized_value": "OE-1", "validation_flags": ["ai_disagrees"]},
     {"decision": "edited", "reviewed_value": "OE-2"}, "OE-2"),
    ({"normalized_value": "OE-1"}, {"decision": "rejected"}, None),
])
def test_which_meter_number_is_clearly_read(item: dict, decision: dict | None, clear: str | None) -> None:
    from types import SimpleNamespace

    from backend.app.services.engagement_recalculation_service import _clear_meter_number
    from backend.app.services.reviewed_evidence import Resolution, reviewed_field

    field = reviewed_field({"field_name": "meter_number", **item}, Resolution(decision=decision))
    assert _clear_meter_number(SimpleNamespace(fields={"meter_number": field})) == clear  # type: ignore[arg-type]


# PRO-180: the trigger is what tells a record that crosses the edge from one wholly outside it
def test_only_a_record_across_the_edge_gets_the_crossing_trigger() -> None:
    dated = _dated("2024-11-05")
    across = bill("B", "2024-12-15", "2025-01-14")
    found = {f["record_refs"][0]["document_id"]: f["trigger"] for f in run_checks([dated, across], YEAR)
             if f["check"] == "Q-005"}
    assert found == {dated.document_id: "outside_period", "B": "cross_year_counted_in_full"}


# PRO-192: one supplier's bill does not cover another's missing month
def _months(document: str, months: list[int], account: str | None, supplier: str | None, **kwargs) -> list[EvidenceRecord]:
    return [replace(r, supplier=supplier) for r in monthly(document, months, account=account, **kwargs)]


def _missing(records: list[EvidenceRecord]) -> list[tuple[str, list[str]]]:
    return [(f["record_refs"][0]["document_id"], f["detail"]["missing_months"])
            for f in run_checks(records, YEAR) if f["trigger"] == "missing_month"]


ALL = list(range(1, 13))
NO_MARCH = [m for m in ALL if m != 3]


def test_a_second_supply_beside_it_does_not_hide_a_missing_month() -> None:
    records = _months("NORTH", NO_MARCH, "11-22", "Northwind Power") + _months("BAY", ALL, "99-88", "Bay Light Co")
    assert _missing(records) == [("NORTH", ["Mar 2025"])]
    no_account = _months("NORTH", NO_MARCH, None, "Northwind Power") + _months("BAY", ALL, None, "Bay Light")
    assert _missing(no_account) == [("NORTH", ["Mar 2025"])]


@pytest.mark.parametrize("records", [
    # a change of supplier mid-year
    _months("OLD", ALL[:6], "11-22", "Northwind Power") + _months("NEW", ALL[6:], "99-88", "Bay Light"),
    # one supplier spelled two ways, with and without its account
    _months("A", NO_MARCH, None, "Northwind Power, Inc.") + _months("B", [3], None, "Northwind Power"),
    _months("A", NO_MARCH, None, "Northwind Power") + _months("B", [3], None, "NORTHWND PWR"),
    _months("A", NO_MARCH, "11-22", "Northwind") + _months("B", [3], "1122", "North Wind Energy"),
    # a bill that names no supplier or account covers its month
    _months("A", NO_MARCH, "11-22", "Northwind") + _months("B", ALL, "99-88", "Bay Light")[:2]
    + _months("C", [3], None, None),
    # a second supplier that billed only part of the year, or by season
    _months("A", ALL, "11-22", "Northwind") + _months("B", [4, 5, 6], "99-88", "Bay Light"),
    _months("A", ALL, "11-22", "Northwind") + _months("B", [1, 2, 3, 4, 9, 10, 11, 12], "99-88", "Bay Light"),
    # a changed supplier with a short overlap and a late final bill
    _months("OLD", [1, 2, 3, 4, 5, 6, 7, 12], "11-22", "Northwind") + _months("NEW", ALL[5:], "99-88", "Bay Light"),
    # a year's statement beside the monthly bills
    _months("A", NO_MARCH, "11-22", "Northwind")
    + [replace(bill("Y", "2025-01-01", "2025-12-31", account="C-7", record=1), supplier="Northwind")],
    # rejected bills, or the same bills again, under a misread account number
    _months("A", NO_MARCH, "11-22", "Northwind")
    + [replace(r, rejected=True) for r in _months("B", [1, 2], "17", "Northwind")] + _months("C", [3], "17", "Northwind"),
    _months("A", NO_MARCH, "11-22", "Northwind") + _months("B", [1, 2, 3], "17", "Northwind"),
])
def test_no_false_missing_month_for_a_supplier(records: list[EvidenceRecord]) -> None:
    assert _missing(records) == []


def test_a_month_nobody_covers_is_said_once() -> None:
    records = _months("A", NO_MARCH, "11-22", "Northwind") + _months("B", NO_MARCH, "99-88", "Bay Light")
    assert [m for _, m in _missing(records)] == [["Mar 2025"]]


def test_one_supplys_gap_links_its_bills_and_gives_no_percentage() -> None:
    records = _months("NORTH", NO_MARCH, "11-22", "Northwind Power") + _months("BAY", ALL, "99-88", "Bay Light")
    (finding,) = [f for f in run_checks(records, YEAR) if f["trigger"] == "missing_month"]
    assert [d["document_id"] for d in finding["document_refs"]] == ["NORTH"]
    assert "%" not in finding["message"] and "coverage_percent" not in finding["detail"]


@pytest.mark.parametrize("name", ["GHG Inventory.xlsx", "inventory.XLSM", "fuel.csv"])
def test_a_workbooks_own_rows_are_not_overlapping_bills(name: str) -> None:
    """Open flag 225: rows of one workbook (one per boiler, say) cover the same dates and are not one bill twice."""

    rows = [bill("W1", "2025-01-01", "2025-12-31", quantity, record=n, file_name=name, account=account)
            for n, (quantity, account) in enumerate([(100.0, None), (200.0, None), (300.0, "A"), (400.0, "B")], 1)]
    assert [f for f in run_checks(rows, YEAR) if f["check"] == "Q-004"] == []


@pytest.mark.parametrize("account", [None, "11-22"])
def test_a_row_pasted_twice_in_one_workbook_is_asked_about(account: str | None) -> None:
    rows = [bill("W1", "2025-01-01", "2025-12-31", quantity, record=n, file_name="GHG.xlsx", account=account)
            for n, quantity in enumerate([100.0, 100.0, 300.0], 1)]
    (found,) = [f for f in run_checks(rows, YEAR) if f["check"] in ("Q-003", "Q-004")]
    assert (found["trigger"], found["severity"]) == ("overlapping_period", "warning")
    assert "counted twice" in found["message"]


def test_a_workbooks_rows_are_still_compared_with_a_bill() -> None:
    rows = [bill("W1", "2025-01-01", "2025-12-31", 100.0 * n, record=n, file_name="GHG.xlsx") for n in (1, 2)]
    found = [f for f in run_checks([*rows, bill("D1", "2025-03-01", "2025-03-31")], YEAR) if f["check"] == "Q-004"]
    assert [f["trigger"] for f in found] == ["overlap_same_source_different_document_id"] * 2
    two = [bill("D2", "2025-01-01", "2025-01-31", q, record=n) for n, q in ((1, 5.0), (2, 6.0))]  # a PDF: still asked
    assert [f["check"] for f in run_checks(two, (None, None))] == ["Q-004"]
