from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

ReviewDecisionType = Literal[
    "accepted",
    "rejected",
    "edited",
    "needs_more_evidence",
    # B-1: the reviewer took back a value they added (see ``retracts_review_decision_id``). Written only by
    # DELETE /documents/{id}/added-values/{review_decision_id}; the review route refuses it.
    "retracted",
]


class ReviewDecision(BaseModel):
    """A persisted reviewer decision on one extraction candidate (PR7).

    Records the reviewer's action using ``reviewed_value`` / ``reviewed_unit``.
    Approved evidence projection (``approved_value``) is intentionally deferred
    to PR8.
    """

    review_decision_id: str
    candidate_id: str
    evidence_id: str
    document_id: str
    field_name: str
    decision: ReviewDecisionType
    reviewed_value: str | float | int | bool | None = None
    reviewed_unit: str | None = None
    reviewer_id: str
    reviewed_at: str
    reviewer_note: str | None = None
    candidate_snapshot: dict
    source_reference: dict
    # Owning organization (SEC-001). None = recorded before org scoping; only a
    # provider_admin can see such records until they are claimed (cli claim-s1-data).
    org_id: str | None = None
    # B-1: where on the document the reviewer says the value is, in source-reference form: ``{page_number,
    # bounding_box}`` (a PDF or image), ``{sheet_name, cell_or_range}`` (a workbook or CSV) or ``{line}`` (Word, text,
    # email). None for a value typed with no place, and for every decision made before B-1.
    reviewed_location: dict | None = None
    # PRO-131: a quantity's unit spelled other than its canonical name ("Therms"), in a decision made since units are
    # read by name everywhere. None on every other decision, and on one made before: that keeps counting as it did.
    unit_by_name: bool | None = None
    # B-1 phase 2 (no read candidate): always False in phase 1.
    added_by_reviewer: bool = False
    # B-1: True when the decision was made through POST /documents/{id}/added-values (the only ones that can be removed).
    reviewer_entered: bool = False
    # B-1: on a ``retracted`` decision, the decision it takes back. That decision and this one apply to nothing; an
    # earlier decision on the same value applies again. Both stay in the history.
    retracts_review_decision_id: str | None = None
    # B-1 phase 2: the stable identity (``added-<12 hex>``) of the record a reviewer built by hand, on every decision made
    # on one of its values. It never depends on a position: a re-read renumbers records, this does not. None on every
    # other decision (and on a value a reviewer added to a record the read made).
    added_record: str | None = None
    # B-1: the id shared by the decisions saved for one highlight (one field of one add request; a highlight saved on two
    # readings of a conflict makes two). DELETE takes back all of them together. None on every other decision.
    entered_group: str | None = None
    # On the first decision of an Accept of a document's record: the values the read has for the record and the
    # accepted record does not hold, ``{field name: [each value as read]}``. They are no values to review while this
    # decision stands (``reviewed_evidence.outside_record``). None on every other decision.
    left_out: dict | None = None
    # PRO-124: the Accept of the document's record (``services/document_total``) that wrote this decision, the same on
    # everything that Accept wrote: taking the Accept back takes back every decision with its id. None on every other.
    accept_id: str | None = None
    # PRO-124: a value of the document's accepted total (several usage figures counted as one). It is on a candidate of the
    # total itself, never on a value the read made.
    document_total: bool = False
    # PRO-124: on the first decision of an Accept only, the sign-off: ``by``, ``user_id``, ``at``, the ``record`` as
    # accepted, the ``level2`` it was filled in with and, for a total, ``built_from`` (the figures it was built from).
    accept: dict | None = None
