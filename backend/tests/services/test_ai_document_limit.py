"""The per-document limits on Sustentra's AI reads (``ai_max_usd_per_document``, ``ai_max_parts_per_document``), checked
by the shared ``document_parts.Spend`` before each call: a stop reads like the monthly limit (what was read is kept, the
read-in-part warning names the unread pages), the document's cost counts every feature and pass, and other documents
read on. Fake clients and ledgers: no network, no database, no live AI call."""

from __future__ import annotations

import uuid
from typing import Any

from backend.app.services import document_parts as dp
from backend.app.services.ai_extraction import AiExtraction
from backend.app.services.ai_facility import AiFacility
from backend.tests.services.test_ai_extraction import TARGETS, TYPE, candidate, result, settings
from backend.tests.services.test_ai_facility import COMPANY, FACILITIES, ITEMS, STATIONARY
from backend.tests.services.test_whole_document_reads import (
    COST,
    ORG,
    Ledger,
    Scripted,
    _log,
    _names,
    _reads_page,
    bundle,
    parsed,
)

USAGE = "Total usage 12,400 kWh this period"
LIMIT_WARNING = ("ai_read_in_part: Read in part: {pages} not read because this month's limit on Sustentra's AI and "
                 "scans is reached.")
DOCUMENT_WARNING = ("ai_read_in_part: Read in part: {pages} not read because the limit on Sustentra's AI for one "
                    "document is reached.")


class DocLedger(Ledger):
    """The real ledger's per-document numbers: this document's cost and number of calls, from every row."""

    def __init__(self, spent: int = 0, rows: list[tuple[str, int]] = ()) -> None:  # type: ignore[assignment]
        super().__init__(spent)
        self.rows = [{"cost": cost, "document_id": doc} for doc, cost in rows]

    def document_usage(self, org_id: uuid.UUID, document_id: str) -> tuple[int, int]:
        mine = [int(r["cost"] or 0) for r in self.rows if r["document_id"] == document_id]
        return sum(mine), len(mine)


def _read(document_id: str, ledger: Ledger, **over: Any) -> tuple[Any, Scripted]:
    claude = Scripted(_reads_page(USAGE, "L4", "12,400"))
    service = AiExtraction(settings=settings(**over), client_factory=lambda s: claude, ledger=ledger,
                           clock=lambda: 0.0)
    extraction = result(candidate("activity_quantity"))
    extraction["document_id"] = document_id
    outcome = service.assist(parser_output=parsed(bundle(60, at={2: USAGE}), document_id), extraction_result=extraction,
                             extraction_targets=TARGETS, canonical_type_id=TYPE, file_name="bundle.pdf", org_id=ORG,
                             engagement_id="ENG-1", started=0.0)
    return outcome, claude


def test_the_defaults_leave_a_normal_document_alone_and_are_conservative() -> None:
    built = settings()
    assert built.ai_max_usd_per_document == 10.0 and built.ai_max_parts_per_document == 300
    outcome, claude = _read("DOC-1", DocLedger())  # a 60-page bundle: 12 parts
    assert len(claude.calls) == 12 and outcome.not_read is None
    assert not any("Read in part" in w for w in outcome.warnings)


def test_a_document_at_its_cost_ceiling_stops_with_read_in_part_and_other_documents_read_on() -> None:
    ledger = DocLedger()
    outcome, claude = _read("DOC-1", ledger, ai_max_usd_per_document=3 * COST / 1_000_000)  # the third call reaches it
    assert len(claude.calls) == 3 and len(ledger.rows) == 3
    assert outcome.not_read == "pages 16–60"
    assert DOCUMENT_WARNING.format(pages="pages 16–60") in outcome.warnings  # says it is the document's limit
    assert not any("this month" in w for w in outcome.warnings)
    (item,) = [i for i in outcome.result["items"] if i["field_name"] == "activity_quantity"]
    assert item["normalized_value"] == 12400  # what was read is kept
    assert len(ledger.rows) == 3  # nothing extra is recorded for the stop
    other, other_claude = _read("DOC-2", ledger, ai_max_usd_per_document=3 * COST / 1_000_000)
    assert len(other_claude.calls) == 3 and other.not_read == "pages 16–60"  # its own count, not DOC-1's
    again, again_claude = _read("DOC-1", ledger, ai_max_usd_per_document=3 * COST / 1_000_000)
    assert len(again_claude.calls) == 0 and again.not_read is not None  # DOC-1 is already at its ceiling


def test_the_cost_ceiling_counts_what_earlier_features_and_passes_spent_on_the_document() -> None:
    ledger = DocLedger(rows=[("DOC-1", COST)] * 2)  # the type read and an earlier pass
    _, claude = _read("DOC-1", ledger, ai_max_usd_per_document=4 * COST / 1_000_000)
    assert len(claude.calls) == 2  # 2 rows + 2 calls reach 4 calls' cost


def test_the_part_cap_stops_at_n_parts() -> None:
    ledger = DocLedger()
    outcome, claude = _read("DOC-1", ledger, ai_max_parts_per_document=4)
    assert len(claude.calls) == 4 and outcome.not_read == "pages 21–60"
    assert DOCUMENT_WARNING.format(pages="pages 21–60") in outcome.warnings
    both = DocLedger(rows=[("DOC-1", COST)] * 3)  # calls of other features count toward the same cap
    _, second = _read("DOC-1", both, ai_max_parts_per_document=4)
    assert len(second.calls) == 1


def test_the_monthly_limit_still_stops_first_and_a_ledger_without_document_numbers_is_unchanged() -> None:
    outcome, claude = _read("DOC-1", DocLedger(spent=1_000_000 - 3 * COST))
    assert len(claude.calls) == 3 and outcome.not_read == "pages 16–60"  # the monthly stop, as before
    assert LIMIT_WARNING.format(pages="pages 16–60") in outcome.warnings  # with the monthly wording
    plain, plain_claude = _read("DOC-1", Ledger(), ai_max_parts_per_document=4)  # no document_usage: this read's own count
    assert len(plain_claude.calls) == 4 and plain.not_read == "pages 21–60"


def test_spend_without_a_document_has_no_document_limit() -> None:
    spend = dp.Spend(DocLedger(rows=[("DOC-1", 10**9)] * 500), uuid.UUID(ORG), 10**9, document_id=None,
                     document_cap_usd=0.01, max_parts=1)
    assert not spend.reached() and not spend.reached(fresh=False)


def test_the_facility_read_stops_at_the_part_cap_and_says_it_read_in_part() -> None:
    claude: Scripted = Scripted(_names)
    service = AiFacility(settings=settings(ai_part_tokens=10_000, ai_max_parts_per_document=1),
                         client_factory=lambda s: claude, ledger=DocLedger(),
                         facilities_for=lambda org, eng: (FACILITIES, COMPANY), decided_for=lambda org, eng, doc: None)
    warnings: list[str] = []
    service.suggest(parser_output=parsed(_log({}), "DOC-1"), extraction_result={"items": ITEMS},
                    canonical_type_id=STATIONARY, file_name="generator-log.csv", org_id=ORG,
                    engagement_id=str(uuid.uuid4()), document_id="DOC-1", warnings=warnings)
    assert len(claude.calls) == 1
    assert any(w.startswith("ai_read_in_part: Read in part:") and "for one document" in w for w in warnings)




def test_the_stop_code_names_the_limit_that_tripped_and_maps_to_its_words() -> None:
    from backend.app.services import ai_read_progress

    ledger = DocLedger(rows=[("DOC-1", COST)] * 3)
    own = dp.spend_for(ledger, uuid.UUID(ORG), settings(ai_max_parts_per_document=3), "DOC-1")
    assert own.reached() and own.stop_code == ai_read_progress.DOCUMENT_LIMIT == "document_limit"
    assert dp.STOP_REASONS[own.stop_code] == dp.DOCUMENT_LIMIT_REASON == own.stop_reason
    month = dp.spend_for(DocLedger(spent=10**9), uuid.UUID(ORG), settings(), "DOC-1")
    assert month.reached() and month.stop_code == ai_read_progress.LIMIT and month.stop_reason == dp.LIMIT_REASON
    assert ai_read_progress.REASON_TEXT[ai_read_progress.DOCUMENT_LIMIT] == dp.DOCUMENT_LIMIT_REASON
