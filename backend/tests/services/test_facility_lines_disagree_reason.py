"""PRO-157: a record whose facility lines disagree says so where it would otherwise read "not in Setup"."""

from __future__ import annotations

from backend.app.services import engagement_recalculation_service as recalc
from backend.app.services.reviewed_evidence import FACILITY_LINES_DISAGREE, ReviewedRecord


def test_the_uncounted_reason_reads_as_the_sentence() -> None:
    service = object.__new__(recalc.EngagementRecalculationService)
    service._facilities, service._company, service._suggested_facilities = [], None, {}
    record = ReviewedRecord("D-1", "bill.pdf", "CT-S2-ELEC", None, {}, facility_lines_disagree=True)

    reason = service._why_no_facility(record, {})

    said = f"{recalc._why_not_on_a_line(reason, None)}. {recalc.not_on_a_line_hint(reason, 1)}"
    assert reason == recalc.LINES_DISAGREE and said == FACILITY_LINES_DISAGREE[0].lower() + FACILITY_LINES_DISAGREE[1:]
