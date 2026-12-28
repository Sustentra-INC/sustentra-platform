"""Review decision service (PR7).

Turns an extraction candidate plus a reviewer action into a persisted
``review_decision`` record. Records the reviewer's action using
``reviewed_value`` / ``reviewed_unit``; it does not project approved evidence
(that is PR8). The input candidate is never mutated and no external service is
called.
"""

from __future__ import annotations

import copy
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable
from uuid import UUID, uuid4

from backend.app.domain import fuel_units
from backend.app.domain.review import ReviewDecision
from backend.app.repositories.review_repository import InMemoryReviewDecisionRepository
from backend.app.services.review_bulk_service import INVALID
from backend.app.services.reviewed_evidence import ADDED_BY_REVIEWER, READ_TRAIL, items_with_added, resolve_decisions, retracted_ids, reviews_for_latest_type, unit_fields

logger = logging.getLogger("sustentra.review_audit")

VALID_DECISIONS = {"accepted", "rejected", "edited", "needs_more_evidence"}

# One audit event per decision written through the API. The Activity log screen labels these.
AUDIT_EVENT_TYPES = {
    "accepted": "review_value_accepted",
    "edited": "review_value_edited",
    "rejected": "review_value_rejected",
    "needs_more_evidence": "review_value_more_evidence_requested",
    "retracted": "review_value_removed",  # B-1: a reviewer took back a value they added
}
# B-1: an ``edited`` decision made through POST /documents/{id}/added-values has its own event.
ADDED_EVENT_TYPE = "review_value_added"
# The keys a caller of ``submit_decision`` may add to the record (B-1); anything else is refused.
EXTRA_KEYS = frozenset({"reviewed_location", "added_by_reviewer", "reviewer_entered", "retracts_review_decision_id",
                        "added_record", "entered_group", "accept_id", "document_total", "accept", "left_out"})


UNIT_LEFT_OUT = "This value was corrected with another unit. Reload the page, then enter it again with its unit."


def unit_left_out(results: list[dict], decisions: list[dict], entries: list[dict[str, Any]]) -> bool:
    """Whether an edit among ``entries`` (``submit_decision``'s keyword arguments) has no unit although the correction
    standing on its value has another one than the read's, on a field that has a unit (one of ``unit_fields``, or one the
    read gave a unit; on any other, sending none clears a unit typed there by mistake). A unit left out means the read's, so "1,048" sent bare over
    "1,047 therms" would count as 1,048 MMBtu; a page loaded before that correction may have meant the read's, so
    neither is guessed. ``results``: the document's extraction results, oldest first; ``decisions``: the document's, as
    read under its lock."""

    bare = {str(e["candidate"].get("candidate_id")) for e in entries
            if e["decision"] == "edited" and not str(e.get("reviewed_unit") or "").strip()}
    if not bare or not results:
        return False
    applying = reviews_for_latest_type(results, decisions)
    items = items_with_added([i for i in (results[-1].get("items") or []) if isinstance(i, dict)], applying)
    for item, resolved in zip(items, resolve_decisions(items, applying)):
        standing = resolved.decision
        if str(item.get("candidate_id")) not in bare or not standing or standing.get("decision") != "edited":
            continue
        read = "" if ADDED_BY_REVIEWER in (item.get("validation_flags") or []) else str(item.get("unit") or "").strip()
        if not read and str(item.get("field_name")) not in unit_fields():
            continue
        unit = str(standing.get("reviewed_unit") or "").strip()
        if unit and unit.casefold() != str(item.get("unit") or "").strip().casefold():
            return True
    return False


# What makes a value one a reviewer added by hand, carried onto every later decision on it.
HAND_ADDED_MARKERS = ("reviewer_entered", "added_by_reviewer", "added_record", "entered_group", "reviewed_location")


def with_hand_added_markers(decisions: list[dict]) -> list[dict]:
    """``decisions`` (oldest first) with the markers of a value added by hand on every later decision on it that was
    stored without them (a Correct, Accept or Reject through the review route, before they were carried): the page
    builds that value's card from them, so without them it counted and was not shown. Copies where changed; nothing
    stored is rewritten. Only a decision that carries them already, which the server alone writes, hands them on."""

    gone = retracted_ids(decisions)
    held: dict[str, dict] = {}
    out = []
    for decision in decisions:
        candidate_id = str(decision.get("candidate_id"))
        if decision.get("added_by_reviewer") and decision.get("reviewer_entered"):
            if str(decision.get("review_decision_id")) not in gone:
                held[candidate_id] = {k: decision.get(k) for k in HAND_ADDED_MARKERS}
        elif candidate_id in held and decision.get("decision") != "retracted":
            decision = {**decision, **held[candidate_id]}
        out.append(decision)
    return out


def _unit_to_read_by_name(field_name: str, unit: str | None) -> bool:
    return field_name in ("activity_quantity", "alternate_quantity") and unit is not None \
        and unit not in fuel_units.SUPPORTED_UNITS


class CountChanged(Exception):
    """accept-all was asked for a number of values and the document holds another number now."""

    def __init__(self, current: int) -> None:
        super().__init__(f"{current} values would be accepted")
        self.current = current


@dataclass(frozen=True)
class AuditContext:
    """Who made a decision and where, for its audit event. Ids only: the event never carries the
    value, unit, note or a file name."""

    org_id: str | None
    actor_user_id: UUID | None
    actor_role: str | None
    engagement_id: str | None = None
    pipeline_run_id: str | None = None
    request_id: str | None = None
    ip_address: str | None = None
    user_agent: str | None = None


def audit_event_for(record: dict, context: AuditContext, carried: bool = False) -> dict[str, Any]:
    """Keyword arguments of ``write_audit_event_sync`` for a saved decision's record."""

    ids = {
        "review_decision_id": record["review_decision_id"],
        "candidate_id": record["candidate_id"],
        "field_name": record["field_name"],
        "document_id": record["document_id"],
        "evidence_id": record["evidence_id"],
        "engagement_id": context.engagement_id,
        "pipeline_run_id": context.pipeline_run_id,
        "decision": record["decision"],
    }
    event_type = AUDIT_EVENT_TYPES[record["decision"]]
    # ``carried``: the markers come from the decision this one replaces, so it is a Correct, not another adding
    if record.get("reviewer_entered") and record["decision"] == "edited" and not carried:
        # B-1: ids, the field, the record and whether a place was given: never the value, its unit or a cell's text
        event_type = ADDED_EVENT_TYPE
        ids["record_index"] = (record.get("candidate_snapshot") or {}).get("record_index")
        place = record.get("reviewed_location")
        ids["has_location"] = place is not None
        if isinstance(place, dict) and isinstance(place.get("page_number"), int):
            ids["page"] = place["page_number"]  # a page number is a place, not a value
        ids["phase"] = 2 if record.get("added_by_reviewer") else 1
    elif record["decision"] == "retracted":
        ids["removed_review_decision_id"] = record.get("retracts_review_decision_id")
    return {
        "event_type": event_type,
        "org_id": context.org_id,
        "actor_user_id": context.actor_user_id,
        "actor_role": context.actor_role,
        "target_type": "engagement" if context.engagement_id else "document",
        "target_id": context.engagement_id or record["document_id"],
        "request_id": context.request_id,
        "ip_address": context.ip_address,
        "user_agent": context.user_agent,
        "metadata": {k: v for k, v in ids.items() if v is not None},  # False and 0 are kept
    }

REQUIRED_CANDIDATE_FIELDS = (
    "candidate_id",
    "evidence_id",
    "document_id",
    "field_name",
    "display_label",
    "raw_value",
    "normalized_value",
    "unit",
    "confidence",
    "source_reference",
    "validation_flags",
)


class ReviewDecisionService:
    """Validates and persists reviewer decisions on extraction candidates."""

    def __init__(
        self,
        repository: Any | None = None,
        clock: Callable[[], str] | None = None,
        id_factory: Callable[[dict], str] | None = None,
        audit_writer: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self._repository = repository or InMemoryReviewDecisionRepository()
        self._clock = clock or (lambda: datetime.now(timezone.utc).isoformat())
        self._id_factory = id_factory or self._default_id_factory
        # Writes an audit event on its own, for repositories that cannot write it in the decision's
        # transaction (the files). Raising is allowed: the failure is logged, never silent.
        self._audit_writer = audit_writer

    @staticmethod
    def _default_id_factory(candidate: dict) -> str:
        return f"review::{candidate.get('candidate_id')}::{uuid4().hex[:12]}"

    def submit_decision(
        self,
        candidate: dict,
        decision: str,
        reviewer_id: str,
        reviewed_value: str | float | int | bool | None = None,
        reviewed_unit: str | None = None,
        reviewer_note: str | None = None,
        org_id: str | None = None,
        audit: AuditContext | None = None,
        extra: dict[str, Any] | None = None,
    ) -> dict:
        data = self._decision_record(
            candidate, decision, reviewer_id, reviewed_value, reviewed_unit, reviewer_note, org_id, extra=extra)
        if audit is None:
            return self._repository.save(data)
        event = audit_event_for(data, audit)
        if getattr(self._repository, "audits_atomically", False):
            # Postgres: decision and event commit together; if either fails neither is saved and the
            # caller gets the error, so a decision is never reported as saved without its event.
            return self._repository.save(data, audit=event)
        # Files: the decision is saved first (it must never be lost or reported lost because of the
        # event), then the event. A failed event is logged as an error, with the ids to repair it.
        saved = self._repository.save(data)
        self._write_audit_after(saved, event)
        return saved

    def submit_decisions(self, entries: list[dict[str, Any]], audit: AuditContext) -> list[dict]:
        """Several decisions as one unit (B-1: the fields of one hand-added record): each entry is the keyword arguments of
        ``submit_decision`` (``candidate``, ``decision``, ``reviewer_id``, ...). Every record is built and validated before
        any is saved. On Postgres all the decisions and their events commit together; nothing is saved if one fails. The files
        save them in order, then write the events (as ``submit_decision`` does)."""

        records = [self._decision_record(
            e["candidate"], e["decision"], e["reviewer_id"], e.get("reviewed_value"), e.get("reviewed_unit"),
            e.get("reviewer_note"), e.get("org_id"), extra=e.get("extra")) for e in entries]
        events = [audit_event_for(r, audit) for r in records]
        if hasattr(self._repository, "save_many") and getattr(self._repository, "audits_atomically", False):
            return list(self._repository.save_many(records, audits=events))
        saved = [self._repository.save(r) for r in records]
        for record, event in zip(saved, events):
            self._write_audit_after(record, event)
        return saved

    def submit_locked(self, document_id: str, plan: Callable[[list[dict]], list[dict[str, Any]]],
                      audit: AuditContext, also: Sequence[dict[str, Any]] = ()) -> list[dict]:
        """``submit_decisions`` for a decision that depends on the document's decisions as they are (B-1: taking back a
        highlight): ``plan(decisions)`` is given the decisions read UNDER the document's lock and returns the entries (the
        keyword arguments of ``submit_decision``) to save, or raises to refuse. The records are added under the same lock,
        with their events in the same transaction on Postgres, so two requests at once cannot both act on the same decisions:
        the second reads what the first saved. ``also``: further audit events of the same action (keyword arguments of
        ``write_audit_event_sync``), written with the records and only when there are any."""

        def decide(decisions: list[dict]) -> tuple[list[dict], list[dict[str, Any]], Any]:
            entries = plan(decisions)
            records = [self._decision_record(
                e["candidate"], e["decision"], e["reviewer_id"], e.get("reviewed_value"), e.get("reviewed_unit"),
                e.get("reviewer_note"), e.get("org_id"), extra=e.get("extra")) for e in entries]
            events = [audit_event_for(r, audit, bool(e.get("carried"))) for r, e in zip(records, entries)]
            if records:
                events += also
            return records, events, (records, events)

        records, events = self._repository.run_locked(document_id, decide)
        if records and not getattr(self._repository, "audits_atomically", False):
            for record, event in zip([*records, *({} for _ in also)], events):
                self._write_audit_after(record, event)
        return records

    def prepare_accepts(
        self, candidates: list[dict], reviewer_id: str, org_id: str | None
    ) -> tuple[list[dict], list[tuple[dict, str]]]:
        """The records of "accepted" for each candidate, built exactly as ``submit_decision`` builds them, none
        saved. Returns (records, rejected): a candidate the record cannot be built from is not an error here, it is
        returned with the reason, so one bad value never stops the others."""

        records: list[dict] = []
        rejected: list[tuple[dict, str]] = []
        for candidate in candidates:
            try:
                records.append(
                    self._decision_record(candidate, "accepted", reviewer_id, None, None, None, org_id)
                )
            except ValueError as exc:  # pydantic's ValidationError is one
                rejected.append((candidate, str(exc)))
        return records, rejected

    def accept_document(
        self,
        document_id: str,
        *,
        reviewer_id: str,
        org_id: str | None,
        audit: AuditContext,
        plan: Callable[[list[dict]], Any],
        summary_for: Callable[[int], dict[str, Any]],
        expected_count: int | None = None,
    ) -> tuple[list[dict], list[dict[str, Any]]]:
        """Accept every value ``plan`` picks, as one unit under the document's lock.

        ``plan(decisions)`` is given the document's decisions as read UNDER the lock and returns the values to accept
        (``.accept``: candidates) and those left (``.skipped``). So a single Accept that committed first is seen, and
        one that comes after waits and is the later decision: nothing is overridden. The records are those of
        ``submit_decision``, each with its event, then ``summary_for(count)``; on Postgres all in one transaction.
        Raises ``CountChanged`` (nothing saved) when ``expected_count`` is given and is not the number accepted.
        Returns (records saved, skipped)."""

        written: list[dict[str, Any]] = []

        def decide(decisions: list[dict]) -> tuple[list[dict], list[dict[str, Any]], Any]:
            planned = plan(decisions)
            records, unbuildable = self.prepare_accepts(planned.accept, reviewer_id, org_id)
            skipped = [*planned.skipped,
                       *({"field": str(c.get("candidate_id") or ""), "reason": INVALID} for c, _ in unbuildable)]
            if expected_count is not None and expected_count != len(records):
                raise CountChanged(len(records))
            events = [audit_event_for(record, audit) for record in records]
            if records:
                events.append(summary_for(len(records)))
            written[:] = events
            return records, events, (records, skipped)

        records, skipped = self._repository.run_locked(document_id, decide)
        if records and not getattr(self._repository, "audits_atomically", False):
            for record, event in zip(records, written):
                self._write_audit_after(record, event)
            self._write_audit_after({}, written[-1])
        return records, skipped

    def preview_decisions(self, entries: list[dict[str, Any]]) -> list[dict]:
        """The records ``submit_decisions`` would save for ``entries``. Nothing is saved."""

        return [self._decision_record(e["candidate"], e["decision"], e["reviewer_id"], e.get("reviewed_value"),
                                      e.get("reviewed_unit"), e.get("reviewer_note"), e.get("org_id"), e.get("extra"))
                for e in entries]

    def _decision_record(
        self,
        candidate: dict,
        decision: str,
        reviewer_id: str,
        reviewed_value: str | float | int | bool | None,
        reviewed_unit: str | None,
        reviewer_note: str | None,
        org_id: str | None,
        extra: dict[str, Any] | None = None,
    ) -> dict:
        """The validated record of one decision (not yet saved): the one place a decision's record is built.
        ``extra`` (B-1): the place a reviewer gave and the markers of an added or taken-back value; the PUT review
        route never passes it, so a client cannot write these keys through it. ``retracted`` is allowed only with
        ``retracts_review_decision_id``."""

        self._validate_candidate(candidate)
        candidate = {k: v for k, v in candidate.items() if k != READ_TRAIL}  # the server's own, never stored
        extra = dict(extra or {})
        unknown = sorted(set(extra) - EXTRA_KEYS)
        if unknown:
            raise ValueError(f"Unknown decision key(s): {unknown}.")

        if decision not in VALID_DECISIONS and not (decision == "retracted" and extra.get("retracts_review_decision_id")):
            raise ValueError(
                f"Invalid decision '{decision}'. Allowed: {sorted(VALID_DECISIONS)}."
            )
        if not reviewer_id or not str(reviewer_id).strip():
            raise ValueError("reviewer_id is required.")

        resolved_value, resolved_unit = self._resolve_value_unit(
            decision, candidate, reviewed_value, reviewed_unit
        )

        record = {
            "review_decision_id": self._id_factory(candidate),
            "candidate_id": candidate["candidate_id"],
            "evidence_id": candidate["evidence_id"],
            "document_id": candidate["document_id"],
            "field_name": candidate["field_name"],
            "decision": decision,
            "reviewed_value": resolved_value,
            "reviewed_unit": resolved_unit,
            "reviewer_id": reviewer_id,
            "reviewed_at": self._clock(),
            "reviewer_note": reviewer_note,
            "candidate_snapshot": copy.deepcopy(candidate),
            "source_reference": copy.deepcopy(candidate["source_reference"]),
            "org_id": org_id,
            **extra,
        }

        if _unit_to_read_by_name(str(record["field_name"]), resolved_unit):
            record["unit_by_name"] = True

        # Validate against the strict domain model before persisting.
        saved = ReviewDecision(**record).model_dump()
        if saved["unit_by_name"] is None:
            del saved["unit_by_name"]
        return saved

    def _write_audit_after(self, saved: dict, event: dict[str, Any]) -> None:
        try:
            if self._audit_writer is None:
                raise RuntimeError("no audit writer is configured")
            self._audit_writer(event)
        except Exception:
            logger.error(
                "Audit event %s missing for saved review decision %s (document %s, field %s)",
                event["event_type"], saved.get("review_decision_id"), saved.get("document_id"),
                saved.get("field_name"), exc_info=True,
            )

    def list_by_evidence(self, evidence_id: str) -> list[dict]:
        return self._repository.list_by_evidence(evidence_id)

    def list_by_document(self, document_id: str) -> list[dict]:
        return self._repository.list_by_document(document_id)

    def list_by_documents(self, document_ids: list[str]) -> dict[str, list[dict]]:
        """The decisions of many documents in one read: oldest first, by document id (every id is a key)."""
        return self._repository.list_by_documents(document_ids)

    def engagement_stamp(self, engagement_id: str) -> str:
        """Changes whenever a review decision on the engagement's documents is added."""
        return self._repository.engagement_stamp(engagement_id)

    def list_by_candidate(self, candidate_id: str) -> list[dict]:
        return self._repository.list_by_candidate(candidate_id)

    def get_latest_by_candidate(self, candidate_id: str) -> dict | None:
        return self._repository.get_latest_by_candidate(candidate_id)

    def get_latest_by_field(self, evidence_id: str, field_name: str) -> dict | None:
        return self._repository.get_latest_by_field(evidence_id, field_name)

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------
    @staticmethod
    def _validate_candidate(candidate: Any) -> None:
        if not isinstance(candidate, dict):
            raise ValueError("candidate must be a dictionary.")
        missing = [field for field in REQUIRED_CANDIDATE_FIELDS if field not in candidate]
        if missing:
            raise ValueError(f"candidate is missing required field(s): {missing}.")
        if not isinstance(candidate.get("source_reference"), dict):
            raise ValueError("candidate['source_reference'] must be an object.")

    @staticmethod
    def _resolve_value_unit(
        decision: str,
        candidate: dict,
        reviewed_value: Any,
        reviewed_unit: Any,
    ) -> tuple[Any, Any]:
        if decision == "accepted":
            expected_value = candidate["normalized_value"]
            expected_unit = candidate["unit"]
            if reviewed_value is not None and reviewed_value != expected_value:
                raise ValueError(
                    "accepted decision cannot change the value; use 'edited' instead."
                )
            if reviewed_unit is not None and reviewed_unit != expected_unit:
                raise ValueError(
                    "accepted decision cannot change the unit; use 'edited' instead."
                )
            return expected_value, expected_unit

        if decision == "edited":
            if reviewed_value is None:
                raise ValueError("edited decision requires a reviewed_value.")
            return reviewed_value, reviewed_unit

        # rejected / needs_more_evidence / retracted: no reviewed value or unit.
        if reviewed_value is not None or reviewed_unit is not None:
            raise ValueError(
                f"'{decision}' decision must not include reviewed_value or reviewed_unit."
            )
        return None, None
