"""Accept all on one document: which of its values are accepted, and which are left, and why.

The values are the ones the document-review screen shows, from the same two reads it makes: the items of the
document's latest extraction result (``GET /documents/{id}/extraction-result/latest``) and the decisions that
apply to them (``GET /documents/{id}/reviews``, judged by ``reviewed_evidence.resolve_decisions`` as every other
reader does, so a re-read that voided an earlier decision leaves the value to review again). There is no second
definition of "a value to review" here.

The warning rule is the review screen's own (frontend ``utils/valueWarnings.ts`` and the card's
``needsOwnAccept``): a value is flagged when its ``validation_flags`` hold a flag that is not merely informational,
or one of Sustentra's AI flags. A flag the app does not know holds the value back: the safe side for an audit.

Pure: no store is read or written here.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from backend.app.services.reviewed_evidence import resolve_decisions, reviews_for_latest_type

# Flags that only inform: they never hold a value back (the same list as the review screen's INFORMATIONAL_FLAGS).
INFORMATIONAL_FLAGS = frozenset({"field_not_found", "unit_converted", "biofuel_blend"})
# Sustentra's AI readings (and both sides of a conflict) are accepted one by one, against the page.
AI_FLAGS = frozenset({"ai_suggested", "ai_conflict"})

ALREADY_DECIDED = "already_decided"
FLAGGED = "flagged"
EMPTY = "empty"
NOT_SELECTED = "not_selected"
INVALID = "invalid"  # a value whose record cannot be built (corrupt stored data): left, never a 500


def warning_codes(flags: Any) -> list[str]:
    """The flags of a value that hold it back from "accept all", in order, without repeats."""

    if not isinstance(flags, (list, tuple)):
        return []
    out: list[str] = []
    for flag in flags:
        code = str(flag)
        if code not in INFORMATIONAL_FLAGS and code not in out:
            out.append(code)
    return out


def is_empty(value: Any) -> bool:
    """Nothing was read: there is no value to accept (a blank text is nothing, a zero or False is a value)."""

    return value is None or (isinstance(value, str) and not value.strip())


def candidate_of(item: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    """The candidate a review decision is made on, built from the stored item exactly as the review screen builds the
    one it sends (frontend ``encodeReviewCandidateToken``)."""

    raw = item.get("raw_value")
    return {
        "candidate_id": item.get("candidate_id"),
        "evidence_id": item.get("evidence_id") or result.get("evidence_id"),
        "document_id": item.get("document_id") or result.get("document_id"),
        "field_name": item.get("field_name"),
        "display_label": item.get("display_label"),
        "raw_value": raw if raw is not None else item.get("normalized_value"),
        "normalized_value": item.get("normalized_value"),
        "unit": item.get("unit"),
        "confidence": item.get("confidence"),
        "source_reference": item.get("source_reference") if isinstance(item.get("source_reference"), dict) else {},
        "validation_flags": list(item.get("validation_flags") or []),
    }


@dataclass
class Plan:
    """What accept all does with a document's values now."""

    accept: list[dict[str, Any]] = field(default_factory=list)  # candidates, in the order the screen lists them
    skipped: list[dict[str, Any]] = field(default_factory=list)  # {field, reason, warning_codes?}

    @property
    def count(self) -> int:
        return len(self.accept)


def plan_accept_all(
    results: list[dict[str, Any]],
    reviews: list[dict[str, Any]],
    *,
    include_flagged: bool = False,
    field_keys: list[str] | None = None,
) -> Plan:
    """``results``: the document's extraction results, oldest first; ``reviews``: its decisions, oldest first.

    A value is left, with one reason, in this order: not in ``field_keys`` (when given), already decided, empty,
    flagged (unless ``include_flagged``). ``field_keys`` name values by candidate id (the review screen's
    ``candidate:<id>`` key is accepted too)."""

    plan = Plan()
    if not results:
        return plan
    latest = results[-1]
    items = [i for i in (latest.get("items") or []) if isinstance(i, dict)]
    applying = reviews_for_latest_type(results, reviews)
    # A candidate id itself starts "candidate::", so the screen's "candidate:<id>" key is told from it by the extra id
    wanted = None if field_keys is None else {*field_keys, *(k[len("candidate:"):] for k in field_keys
                                                             if k.startswith("candidate:"))}
    seen: set[str] = set()
    for item, resolved in zip(items, resolve_decisions(items, applying)):
        key = str(item.get("candidate_id") or "")
        if key in seen:  # a read that repeats a candidate id: the review screen keeps the first as one card per id
            continue
        seen.add(key)
        if wanted is not None and key not in wanted:
            plan.skipped.append({"field": key, "reason": NOT_SELECTED})
        elif resolved.decision is not None:
            plan.skipped.append({"field": key, "reason": ALREADY_DECIDED})
        elif is_empty(item.get("normalized_value")):
            plan.skipped.append({"field": key, "reason": EMPTY})
        else:
            flags = warning_codes(item.get("validation_flags"))
            if flags and not include_flagged:
                plan.skipped.append({"field": key, "reason": FLAGGED, "warning_codes": flags})
            elif not key:
                plan.skipped.append({"field": key, "reason": INVALID})
            else:
                plan.accept.append(candidate_of(item, latest))
    return plan
