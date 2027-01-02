"""Accept all on one document: which of its values are accepted, and which are left, and why.

The values are the ones the document-review screen shows, from the same two reads it makes: the items of the
document's latest extraction result (``GET /documents/{id}/extraction-result/latest``) and the decisions that
apply to them (``GET /documents/{id}/reviews``, judged by ``reviewed_evidence.resolve_decisions`` as every other
reader does, so a re-read that voided an earlier decision leaves the value to review again). There is no second
definition of "a value to review" here.

The warning rule is the review screen's own (frontend ``utils/valueWarnings.ts`` and the card's
``needsOwnAccept``): a value is flagged when its ``validation_flags`` hold a flag that is not merely informational.
Sustentra's AI readings are never accepted in bulk, nor is a value its AI read differently. A value a click on Accept would refuse is left, never coerced.

Pure: no store is read or written here.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from backend.app.reference.emission_factor_loader import default_emission_factor_reference
from backend.app.services.ai_extraction import AI_DISAGREES, alternative_agrees
# AI-first (ai_first_extraction): the two readers contradict on facility, fuel or kind (the document is held), or Sustentra's
# AI's quote for a value is not on the document (no place to check it against), or only the rules read the value (it
# may repeat a record Sustentra's AI read another way): a person decides each one
from backend.app.services.ai_first_extraction import AI_DID_NOT_READ, AI_QUOTE_NOT_FOUND, AI_RULES_CONTRADICT
from backend.app.services.bill_alternate import BASIS_FIELD, TWO_QUANTITIES_FLAG
from backend.app.services.document_record import unreadable_value
from backend.app.services.document_total import COUNTED_IN_TOTAL, Placing, counted
from backend.app.services.reviewed_evidence import (
    AI_SUGGESTED,
    DATED_TYPES,
    PERIOD_FIELDS,
    READ_AT,
    READ_TRAIL,
    items_with_added,
    outside_record,
    resolve_decisions,
    reviews_for_latest_type,
    value_counts,
)

# Flags that only inform: they never hold a value back (the same list as the review screen's INFORMATIONAL_FLAGS).
INFORMATIONAL_FLAGS = frozenset({"field_not_found", "unit_converted", "biofuel_blend"})
# Sustentra's AI readings (and both sides of a conflict) are accepted one by one, against the page: never in bulk.
AI_FLAGS = frozenset({"ai_suggested", "ai_conflict"})

ALREADY_DECIDED = "already_decided"
AWAITING_EVIDENCE = "awaiting_evidence"  # needs_more_evidence: a request to the client is pending; bulk never overrides it
FLAGGED = "flagged"
# never lifted by include_flagged: another sheet may repeat the value (possible_double_count), or the document's type is
# in dispute until a person confirms it (type_unconfirmed, DB-5: only POST .../type-confirmation clears it)
NEVER_BULK_FLAGS = frozenset({"possible_double_count", "type_unconfirmed", "two_quantities",
                              "unit_ambiguous",  # the figure may be in thousands or millions of its unit, or in another unit
                              AI_RULES_CONTRADICT, AI_QUOTE_NOT_FOUND, AI_DID_NOT_READ})  # two_quantities: E7, which of a bill's two quantities counts is a person's (or the company unit's) call
# B-11: a fuel type that names another fuel than the single-fuel line its record sits on is left for a person (it is
# not an item flag: the line decides, so ``plan_accept_all`` is given ``fuel_differs``); never lifted by include_flagged
FUEL_DIFFERS = "fuel_type_differs_from_line"
AI_READING = "ai_reading"  # never lifted by include_flagged
# Sustentra's AI read a different value than the rules did (``ai_disagrees``): a person decides each one, one by one
# (accept the rules' value, or edit to the AI's). Never lifted by include_flagged; a single accept or edit still works.
AI_DISAGREES_REASON = "ai_disagrees"
DATE_MISSING = "date_missing"  # BE-15d: the record has no accepted date; left for the user (include_flagged lifts it)
EDIT_NOT_ACCEPTED = "edit_not_accepted"  # the record holds a saved edit nobody accepted: it is not written over
EMPTY = "empty"
NOT_SELECTED = "not_selected"
REFERENCE_DOCUMENT = "reference_document"  # a value of a record in Block 1
PARTLY_READ = "partly_read"  # C-1: the document's latest read stopped in it and nobody resolved that; never lifted by include_flagged
CATEGORY_LOCKED = "category_locked"  # BE-14: the document is placed in a locked emission category
# ``COUNTED_IN_TOTAL`` (PRO-124): a value of a record counted in its document's accepted total
INVALID = "invalid"  # a value a click on Accept would refuse (or no decision can hold): left, never coerced
UNREADABLE_FLAGS = "invalid_flags"
# What the click needs present on the candidate (the review screen sends these as stored)
REQUIRED_KEYS = ("candidate_id", "evidence_id", "document_id", "field_name", "display_label", "normalized_value", "unit")


def flag_codes(flags: Any) -> list[str]:
    """The flags of a value, in order, without repeats. Anything but a list or an object of flags is itself a
    warning (``invalid_flags``): a value whose flags cannot be read is not known to be clean."""

    if flags is None:
        return []
    if isinstance(flags, dict):
        flags = list(flags)
    if not isinstance(flags, (list, tuple)):
        return [UNREADABLE_FLAGS]
    out: list[str] = []
    for flag in flags:
        code = str(flag)
        if code not in out:
            out.append(code)
    return out


def warning_codes(flags: Any) -> list[str]:
    """The flags of a value that hold it back from "accept all" (the informational ones left out)."""

    return [c for c in flag_codes(flags) if c not in INFORMATIONAL_FLAGS]


def is_empty(value: Any) -> bool:
    """Nothing was read: there is no value to accept (a blank text is nothing, a zero or False is a value)."""

    return value is None or (isinstance(value, str) and not value.strip())


def is_acceptable_candidate(item: dict[str, Any], document_id: str | None, evidence_id: str | None) -> bool:
    """Whether a click on Accept would take this item: what ``PUT /evidence/{id}/fields/{field}/review`` checks of
    the candidate the screen sends (its keys, the id built from evidence, document and field, a source reference
    that is an object), plus that it is this document's and this evidence's. Nothing is filled in or coerced."""

    if any(k not in item for k in REQUIRED_KEYS):
        return False
    ev, doc, name, cid = item["evidence_id"], item["document_id"], item["field_name"], item["candidate_id"]
    if not all(isinstance(v, str) and v for v in (ev, doc, name, cid)):
        return False
    if (document_id is not None and doc != document_id) or (evidence_id and ev != evidence_id):
        return False
    prefix = f"candidate::{ev}::{doc}::{name}"
    if cid != prefix and not cid.startswith(prefix + "::"):
        return False
    return isinstance(item.get("source_reference"), dict)


def candidate_of(item: dict[str, Any]) -> dict[str, Any]:
    """The candidate a review decision is made on, built from the stored item exactly as the review screen builds the
    one it sends (frontend ``encodeReviewCandidateToken``)."""

    raw = item.get("raw_value")
    return {
        "candidate_id": item["candidate_id"],
        "evidence_id": item["evidence_id"],
        "document_id": item["document_id"],
        "field_name": item["field_name"],
        "display_label": item["display_label"],
        "raw_value": raw if raw is not None else item["normalized_value"],
        "normalized_value": item["normalized_value"],
        "unit": item["unit"],
        "confidence": item.get("confidence"),
        "source_reference": item["source_reference"],
        "validation_flags": item.get("validation_flags") or [],
        **({READ_AT: item[READ_TRAIL]["at"]} if item.get(READ_TRAIL) else {}),
    }


@dataclass
class Plan:
    """What accept all does with a document's values now."""

    accept: list[dict[str, Any]] = field(default_factory=list)  # candidates, in the order the screen lists them
    skipped: list[dict[str, Any]] = field(default_factory=list)  # {field, reason, warning_codes?}
    # The values of the document, as the Evidence tree and the review screen count them (``value_counts``): every
    # one is either in ``accept`` or in ``skipped`` with a reason, so ``values == count + len(skipped)``. A value named in
    # ``field_keys`` that is counted in its document's total is in ``skipped`` (``counted_in_total``) but not in ``values``.
    values: int = 0

    @property
    def count(self) -> int:
        return len(self.accept)


def _turned_down(pairs: list[tuple[dict[str, Any], Any]]) -> tuple[set[tuple[Any, Any]], set[tuple[Any, Any]]]:
    """The (record, field) of the values a person rejected or asked more evidence for with no other reading of the same
    value accepted, and of the values accepted or edited."""

    said: dict[tuple[Any, Any], set[str]] = {}
    for item, resolved in pairs:
        if resolved.decision is not None:
            said.setdefault((item.get("record_index"), item.get("field_name")), set()).add(
                str(resolved.decision.get("decision")))
    return ({value for value, decisions in said.items() if decisions <= {"rejected", "needs_more_evidence"}},
            {value for value, decisions in said.items() if decisions & {"accepted", "edited"}})


def _overrides(basis: dict[str, Any], turned_down: set[tuple[Any, Any]], taken: set[tuple[Any, Any]]) -> bool:
    """Whether the read's choice between a bill's two quantities is the one turned down while the other one was
    accepted."""

    picked, other = "activity_quantity", "alternate_quantity"
    if basis.get("normalized_value") == "alternate":
        picked, other = other, picked
    record = basis.get("record_index")
    return (record, picked) in turned_down and (record, other) in taken


def plan_accept_all(
    results: list[dict[str, Any]],
    reviews: list[dict[str, Any]],
    *,
    include_flagged: bool = False,
    field_keys: list[str] | None = None,
    document_id: str | None = None,
    evidence_id: str | None = None,
    locked: bool = False,
    partly_read: bool = False,
    fuel_differs: Callable[[dict[str, Any]], bool] | None = None,
    placing: Placing | None = None,
    reference: frozenset[Any] = frozenset(),
    edit_pending: bool = False,
) -> Plan:
    """``results``: the document's extraction results, oldest first; ``reviews``: its decisions, oldest first.

    A value is left, with one reason, in this order: not in ``field_keys`` (when given), already decided
    (``awaiting_evidence`` when the decision asks the client for more), invalid (a click would refuse it), empty,
    an AI reading (never accepted in bulk), a value Sustentra's AI read differently (``ai_disagrees``, never accepted
    in bulk, with the AI's alternative carried; ``include_flagged`` never lifts it), flagged (unless ``include_flagged``), date missing (its record has no
    accepted date, BE-15d; unless ``include_flagged``). ``locked`` (the document is placed
    in a locked emission category): every value with no decision yet is left, ``category_locked``, whatever else
    would have been said of it. ``partly_read`` (C-1: the document's latest read stopped in it and nobody has
    resolved that): every value with no decision yet is left, ``partly_read``, even with ``include_flagged``, after
    ``category_locked``. ``fuel_differs`` (B-11): true for a fuel type value that names another fuel than its record's
    single-fuel line: left, ``flagged`` with ``fuel_type_differs_from_line``, even with ``include_flagged``. A value of a record
    counted in its document's accepted total (PRO-124) is not a value here, the total's own values are; named in
    ``field_keys``, it is left as ``counted_in_total``. ``placing``: the engagement's Setup and document decisions. ``field_keys`` name values by
    candidate id (the review screen's ``candidate:<id>`` key is accepted too). ``reference``: the record indexes that sit
    in Block 1: their values are no part of the plan (neither counted, accepted nor held), except one that
    ``field_keys`` names, which is left as ``reference_document``. ``edit_pending``: the document's record holds a saved
    edit that isn't accepted: nothing is accepted over it, and what would have been is left, ``edit_not_accepted``."""

    plan = Plan()
    if not results:
        return plan
    latest = results[-1]
    applying = reviews_for_latest_type(results, reviews)
    # the items the Evidence tree counts: the read's, and the values reviewers added by hand
    items = items_with_added([i for i in (latest.get("items") or []) if isinstance(i, dict)], applying)
    # A candidate id itself starts "candidate::", so the screen's "candidate:<id>" key is told from it by the extra id
    wanted = None if field_keys is None else {*field_keys, *(k[len("candidate:"):] for k in field_keys
                                                             if k.startswith("candidate:"))}
    # BE-15d: the records with no date, as the decisions leave them (a rejected date is no date)
    canonical = str(latest.get("canonical_type_id") or "")
    found = counted({"document_id": document_id, "file_name": None}, canonical, latest.get("items") or [], applying,
                    placing or Placing(default_emission_factor_reference))
    undated = {r.record_index for r in found.records if r.date_missing} if canonical in DATED_TYPES else set()
    seen: set[str] = set()
    decided = resolve_decisions(items, applying)
    pairs = [*zip(items, decided), *found.total_items]
    outsides = [*outside_record(canonical, items, decided), *([None] * len(found.total_items))]
    turned_down, taken = _turned_down(pairs)
    for number, ((item, resolved), outside) in enumerate(zip(pairs, outsides)):
        key = str(item.get("candidate_id") or "")
        summary = item.get("record_index") in reference  # Block 1: only a value asked for by name is answered
        if key in seen or (summary and (wanted is None or key not in wanted)):  # a repeated id: one value per id
            continue
        if number < len(items) and item.get("record_index") in found.in_total:
            if wanted is not None and key in wanted:  # named, so said why it is left; not one of ``values``
                seen.add(key)
                plan.skipped.append({"field": key, "reason": COUNTED_IN_TOTAL})
            continue
        seen.add(key)
        flags = flag_codes(item.get("validation_flags"))
        # the document's record leaves it out: no value to review, so neither accepted nor held back. Nobody clears the
        # choice between a bill's two quantities from a record, and it decides what counts: unflagged, it is still settled
        # here (every read of the product flags it, which leaves it to a person)
        if outside and (item.get("field_name") != BASIS_FIELD or TWO_QUANTITIES_FLAG in flags):
            continue
        if not value_counts(str(item.get("field_name") or ""), decided=resolved.decision is not None,
                            blank=is_empty(item.get("normalized_value")),
                            ai_pending=AI_SUGGESTED in flags and not is_empty(item.get("normalized_value")),
                            reread_changed=resolved.reread_changed, not_found="field_not_found" in flags):
            continue  # nothing there to decide: not a value, so neither accepted nor held back
        plan.values += 1
        if AI_DISAGREES in flags and alternative_agrees(item, items):  # equal once units and format are normalised
            flags = [f for f in flags if f != AI_DISAGREES]
        if summary:
            plan.skipped.append({"field": key, "reason": REFERENCE_DOCUMENT})
        elif wanted is not None and key not in wanted:
            plan.skipped.append({"field": key, "reason": NOT_SELECTED})
        elif resolved.decision is not None:
            awaiting = resolved.decision.get("decision") == "needs_more_evidence"
            plan.skipped.append({"field": key, "reason": AWAITING_EVIDENCE if awaiting else ALREADY_DECIDED})
        elif item.get("field_name") == BASIS_FIELD and _overrides(item, turned_down, taken):
            # accepting the choice would count the quantity a person turned down and drop the one they accepted
            plan.skipped.append({"field": key, "reason": ALREADY_DECIDED})
        elif locked:
            plan.skipped.append({"field": key, "reason": CATEGORY_LOCKED})
        elif partly_read:
            plan.skipped.append({"field": key, "reason": PARTLY_READ})
        elif not is_acceptable_candidate(item, document_id, evidence_id) or unreadable_value(
                canonical, str(item.get("field_name")), item.get("normalized_value"), item.get("unit")):
            plan.skipped.append({"field": key, "reason": INVALID})
        elif is_empty(item.get("normalized_value")):
            plan.skipped.append({"field": key, "reason": EMPTY})
        elif any(f in AI_FLAGS for f in flags):
            plan.skipped.append({"field": key, "reason": AI_READING,
                                 "warning_codes": [f for f in flags if f in AI_FLAGS]})
        elif AI_DISAGREES in flags:
            held: dict[str, Any] = {"field": key, "reason": AI_DISAGREES_REASON, "warning_codes": [AI_DISAGREES]}
            if isinstance(item.get("ai_alternative"), dict):
                held["ai_alternative"] = dict(item["ai_alternative"])
            plan.skipped.append(held)
        elif fuel_differs is not None and fuel_differs(item):
            plan.skipped.append({"field": key, "reason": FLAGGED, "warning_codes": [FUEL_DIFFERS]})
        elif any(f in NEVER_BULK_FLAGS for f in flags):
            plan.skipped.append({"field": key, "reason": FLAGGED, "warning_codes": [f for f in flags if f in NEVER_BULK_FLAGS]})
        elif warning_codes(flags) and not include_flagged:
            plan.skipped.append({"field": key, "reason": FLAGGED, "warning_codes": warning_codes(flags)})
        elif item.get("record_index") in undated and item.get("field_name") not in PERIOD_FIELDS \
                and not include_flagged:
            plan.skipped.append({"field": key, "reason": DATE_MISSING})
        elif edit_pending:
            plan.skipped.append({"field": key, "reason": EDIT_NOT_ACCEPTED})
        else:
            plan.accept.append(candidate_of(item))
    return plan
