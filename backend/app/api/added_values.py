"""B-1: a reviewer selects a figure on the real document and saves it as the value of a field (the highlighter).

* POST   /v1/documents/{document_id}/added-values                          fill or correct a field the read has, with its place
* DELETE /v1/documents/{document_id}/added-values/{review_decision_id}     take such a value back

The POST is an ``edited`` review decision on the read's own candidate for (``field_name``, ``record_index``), saved by
the same ``ReviewDecisionService`` as ``PUT /evidence/{id}/fields/{field}/review`` (the same record, lock and audit
transaction), plus the place the reviewer gave (``reviewed_location``). The candidate is the one stored with the
latest read, never one the client sends. The value counts exactly as any reviewer correction does: only once it is
accepted (an edit is the reviewer's own accepted value), and a later decision on the same value replaces it.

Phase 2: when the read has no candidate for the field and record (a month it missed), the server builds the candidate itself
(``candidate::<evidence>::<document>::<field>::added-<12 hex>``, flag ``added_by_reviewer``, the place as its source
reference, never one sent by the client) and saves the same ``edited`` decision on it with ``added_by_reviewer: true``.
``record_index: "new"`` starts a new record (one more than the highest index of the read and of earlier added records),
answered in ``record_index``; later values of that record are sent with that index. ``reviewed_evidence.items_with_added``
turns these candidates into items, so the record is read like any the read made: counted once saved, checked for duplicates
and overlaps, removable with the same DELETE.

The DELETE adds a ``retracted`` decision that takes the added decision back: it and the retraction apply to nothing, so
the value is what it was before (an earlier decision applies again, else it is unreviewed). Decisions are only ever added,
so both stay in ``GET /documents/{id}/reviews``.

Writers only (``s1_writer``: org_admin, org_member; a provider_admin gets 403). Refused: an archived engagement
(409 ``Engagement is archived.``, as the review route), a document being read (409 ``document_processing``), set aside (409
``document_set_aside``), a Block 1 reference document (409 ``reference_document``), a locked emission category (409
``category_locked``), a lock timeout (409 ``busy_try_again``), another org's document (404).

No ``from __future__ import annotations``: FastAPI resolves these at runtime.
"""

import math
from datetime import date
from uuid import uuid4
from pathlib import Path
from typing import Annotated, Any, Literal, Union

import anyio.from_thread
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt, StrictStr
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api import documents as documents_api
from backend.app.api import reviews as reviews_api
from backend.app.api.s1_access import org_of, require_evidence, require_visible, s1_writer, visible
from backend.app.core.auth import CurrentUser
from backend.app.core.db import get_db_session
from backend.app.repositories.s1_postgres import is_lock_timeout
from backend.app.services import calculation_lines as cl
from backend.app.services import engagement_service
from backend.app.services import file_renderer as renderer
from backend.app.services.document_content_service import (
    FocusError,
    UnreadableContent,
    UnsupportedContent,
    _column_letters,
    document_content,
    document_content_at,
    parse_cell,
)
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.parser_service import ParserService
from backend.app.services.review_bulk_service import candidate_of, is_acceptable_candidate
from backend.app.services.review_decision_service import AuditContext
from backend.app.services.reviewed_evidence import (
    added_candidates,
    resolve_decisions,
    retracted_ids,
    to_date,
    to_number,
)

router = APIRouter(prefix="/v1", tags=["reviews"])

MAX_NOTE = 500
MAX_VALUE_CHARS = 200
MAX_UNIT_CHARS = 40
MAX_SHEET_CHARS = 255
MAX_CELL_CHARS = 20
# A box a browser worked out as fractions of a drawn image may overshoot 1 by rounding: within this it is taken as 1.
EDGE_TOLERANCE = 1e-9
# A document in one of these states is being read: its values are about to be replaced.
READING_STATES = frozenset({"queued", "in_progress"})
NUMERIC_VALUE_TYPES = frozenset({"number", "integer", "quantity", "currency", "percentage"})
DATE_VALUE_TYPES = frozenset({"date", "date_range"})

Number = Union[StrictInt, StrictFloat]


class Region(BaseModel):
    model_config = ConfigDict(extra="forbid")

    x: Number
    y: Number
    width: Number
    height: Number


class PageLocation(BaseModel):
    """A PDF or an image: the page (from 1) and the region drawn on it, as fractions (0 to 1) of the page."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["page"]
    page: StrictInt
    region: Region


class CellLocation(BaseModel):
    """Excel (``sheet`` required), or a CSV (no sheet): the cell in A1 notation."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["cell"]
    sheet: StrictStr | None = Field(default=None, max_length=MAX_SHEET_CHARS)
    cell: StrictStr = Field(max_length=MAX_CELL_CHARS)


class LineLocation(BaseModel):
    """Word, text or email: the line number in ``GET /documents/{id}/content`` (from 1)."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["line"]
    line: StrictInt


Location = Annotated[Union[PageLocation, CellLocation, LineLocation], Field(discriminator="kind")]


class AddedValueRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field_name: StrictStr = Field(max_length=120)
    # The record the value belongs to, as in the read's items (``record_index``): null on a single-record document;
    # "new" starts a new record the read did not have (phase 2); the index of a record added by hand adds to it.
    record_index: StrictInt | Literal["new"] | None = None
    value: StrictStr | StrictInt | StrictFloat
    unit: StrictStr | None = Field(default=None, max_length=MAX_UNIT_CHARS)
    location: Location | None = None
    note: StrictStr | None = Field(default=None, max_length=MAX_NOTE)


def _refuse(status: int, code: str) -> HTTPException:
    return HTTPException(status_code=status, detail=code)


_targets: ExtractionTargetService | None = None


def _value_type(canonical_type_id: Any, field_name: str) -> str | None:
    """The field's value type from the extraction configuration of the read's document type (None when unknown)."""

    global _targets
    if not canonical_type_id:
        return None
    try:
        if _targets is None:
            _targets = ExtractionTargetService()
        for target in _targets.get_targets_for_canonical_type(
                str(canonical_type_id), include_deprecated=True, include_ai_only=True):
            if target.get("field_id") == field_name:
                return str(target.get("value_type") or "") or None
    except Exception:  # noqa: BLE001 - no configuration to judge by: the value is not typed-checked
        return None
    return None


def _checked_value(value: str | int | float, value_type: str | None) -> str | int | float:
    """The value to store. Text is trimmed and must not be blank (422 ``value_required``). On a numeric field it must be
    a finite number and is stored as one, and on a date field a date (422 ``value_invalid``): never a guess."""

    if isinstance(value, str):
        value = value.strip()
        if not value:
            raise _refuse(422, "value_required")
        if len(value) > MAX_VALUE_CHARS or any(ord(c) < 32 for c in value):
            raise _refuse(422, "value_invalid")
    else:
        try:
            finite = math.isfinite(float(value))
        except OverflowError:
            finite = False
        if not finite:
            raise _refuse(422, "value_invalid")
    if value_type in NUMERIC_VALUE_TYPES:
        if isinstance(value, str) and "_" in value:  # Python reads "1_000" as 1000: a person typed something else
            raise _refuse(422, "value_invalid")
        number = to_number(value)
        if number is None or not math.isfinite(number) or (value_type == "integer" and not float(number).is_integer()):
            raise _refuse(422, "value_invalid")
        return value if isinstance(value, (int, float)) else number
    if value_type in DATE_VALUE_TYPES:
        if value_type == "date":  # the whole text is the date: trailing words are not a date
            try:
                date.fromisoformat(str(value))
            except ValueError:
                raise _refuse(422, "value_invalid") from None
        elif to_date(value) is None:
            raise _refuse(422, "value_invalid")
    return value


async def _checked_state(db: AsyncSession, document: dict[str, Any], user: CurrentUser) -> None:
    """The document where it stands on the Evidence page, refused when a value may not be added or taken back now."""

    if str(document.get("processing_status") or "").lower() in READING_STATES:
        raise _refuse(409, "document_processing")
    engagement_id = document.get("engagement_id")
    if not engagement_id:
        return
    from backend.app.api import evidence_tree as tree_api  # imports the engagement routes: not at the top

    engagement = await engagement_service.get_engagement(db, str(engagement_id))
    if engagement is None:
        return
    document_id = str(document["document_id"])
    try:
        service = tree_api._service()
        stamp = await service.cache_stamp(db, engagement)
        loaded, _decisions = await tree_api.loaded_for(db, engagement, user, service, stamp)
    except DBAPIError as exc:
        if is_lock_timeout(exc):
            raise _refuse(409, "busy_try_again") from None
        raise
    if any(d.document_id == document_id for d in loaded.aside):
        raise _refuse(409, "document_set_aside")
    state = next((d for d in loaded.docs if d.document_id == document_id), None)
    if state is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    if cl.in_summary_block(state.slots):
        raise _refuse(409, "reference_document")


def _guard_writable(db: AsyncSession, document: dict[str, Any], user: CurrentUser) -> None:
    """Archived, being read, set aside, a reference document, a locked category: refused, in that order."""

    documents_api.refuse_archived_document(db, document)
    anyio.from_thread.run(_checked_state, db, document, user)
    reviews_api._refuse_if_locked(db, document, "edited", user)


def stored_file(document_id: str, user: CurrentUser) -> tuple[dict[str, Any], Path]:
    """The document and its stored file (404 when either is missing). One seam, so a test can supply a file."""

    return documents_api._stored_file(document_id, user)


def _region(region: Region) -> dict[str, float]:
    x, y, width, height = (float(v) for v in (region.x, region.y, region.width, region.height))
    if not all(math.isfinite(v) for v in (x, y, width, height)) or x < 0 or y < 0 or width <= 0 or height <= 0 \
            or x > 1 or y > 1 or width > 1 or height > 1:
        raise _refuse(422, "location_invalid")
    if x + width > 1 + EDGE_TOLERANCE or y + height > 1 + EDGE_TOLERANCE:
        raise _refuse(422, "location_invalid")
    return {"x": x, "y": y, "width": min(width, 1 - x), "height": min(height, 1 - y)}


def validated_location(location: Any, document: dict[str, Any], path: Path) -> dict[str, Any]:
    """The place in source-reference form, checked against the stored file. 422 ``location_invalid`` when the kind does
    not suit the file or a number is out of range; 404 ``page_not_found`` (a page the file does not have); and the
    codes of ``GET /documents/{id}/content`` for a sheet or cell it does not have (404 ``sheet_not_found``, 422
    ``invalid_cell``, ``cell_not_found``, ``sheet_required``)."""

    mime = document.get("mime_type")
    kind = ParserService.parser_kind(path, mime)
    suits = {"pdf": "page", "image": "page", "excel": "cell", "xls": "cell", "csv": "cell",
             "docx": "line", "text": "line", "email": "line"}.get(str(kind))
    if suits != location.kind:
        raise _refuse(422, "location_invalid")
    try:
        if location.kind == "page":
            try:
                count = int(str(renderer.pages(path, document.get("file_name"))["pages"]))
            except renderer.RenderError as exc:
                raise HTTPException(status_code=exc.status, detail=exc.reason) from None
            if location.page < 1 or location.page > count:
                raise _refuse(404, "page_not_found")
            return {"kind": "page", "page_number": location.page, "bounding_box": _region(location.region)}
        if location.kind == "cell":
            if kind == "csv":
                if location.sheet is not None:
                    raise _refuse(422, "location_invalid")
                row, column = parse_cell(location.cell)
                sheets = document_content(path, mime).get("sheets") or []  # inside the data the file has
                rows = sheets[0].get("rows") if sheets else None
                if not rows or row > max(r["number"] for r in rows) or column >= int(sheets[0].get("columns") or 0):
                    raise _refuse(422, "cell_not_found")
            else:
                if location.sheet is None:
                    raise _refuse(422, "sheet_required")
                document_content_at(path, mime, location.sheet, location.cell)  # sheet and cell must exist
                row, column = parse_cell(location.cell)
            return {"kind": "cell", "sheet_name": location.sheet, "cell_or_range": f"{_column_letters(column)}{row}"}
        lines = document_content(path, mime).get("lines") or []
        if location.line < 1 or location.line > len(lines):
            raise _refuse(422, "location_invalid")
        return {"kind": "line", "line": location.line}
    except FocusError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from None
    except UnsupportedContent:
        raise _refuse(422, "location_invalid") from None
    except UnreadableContent:
        raise _refuse(422, "file_unreadable") from None


def _audit(request: Request, user: CurrentUser, document: dict[str, Any], evidence_id: str, run_id: str | None) -> AuditContext:
    return AuditContext(
        org_id=org_of(user),
        actor_user_id=user.id,
        actor_role=user.role,
        engagement_id=str(document["engagement_id"]) if document.get("engagement_id") else None,
        pipeline_run_id=run_id,
        request_id=getattr(request.state, "request_id", None),
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )


def _visible_document(document_id: str, user: CurrentUser) -> dict[str, Any]:
    return require_visible(documents_api.current_upload_service().get_document(document_id), user, "Document not found.")


def _label_of(items: list[dict[str, Any]], canonical_type_id: Any, field_name: str) -> str:
    for one in items:
        if one.get("field_name") == field_name and one.get("display_label"):
            return str(one["display_label"])
    try:
        global _targets
        if _targets is None:
            _targets = ExtractionTargetService()
        for target in _targets.get_targets_for_canonical_type(
                str(canonical_type_id or ""), include_deprecated=True, include_ai_only=True):
            if target.get("field_id") == field_name and target.get("field_label"):
                return str(target["field_label"])
    except Exception:  # noqa: BLE001 - a label is a convenience
        pass
    return field_name.replace("_", " ").capitalize()


def _field_on_type(items: list[dict[str, Any]], canonical_type_id: Any, field_name: str) -> bool:
    """The field is one the document's type reads: the read has a candidate for it somewhere, or the type's extraction
    configuration lists it."""

    if any(i.get("field_name") == field_name for i in items):
        return True
    try:
        global _targets
        if _targets is None:
            _targets = ExtractionTargetService()
        return any(t.get("field_id") == field_name for t in _targets.get_targets_for_canonical_type(
            str(canonical_type_id or ""), include_deprecated=True, include_ai_only=True))
    except Exception:  # noqa: BLE001
        return False


def _candidate_item(items: list[dict[str, Any]], decisions: list[dict[str, Any]], field_name: str,
                    record_index: int | None) -> dict[str, Any] | None:
    """The read's candidate for the field and record, or None when it has none (phase 2). When the read made two for it
    (a conflict between Sustentra's AI and the rules), the one whose latest decision is accepted or edited (a settled
    conflict is never reopened: a second reviewed value would make the field a conflict again and drop it from the
    totals), else the one that already carries a decision, else the first. So a second add is a later decision on the
    same candidate, never a second value."""

    same = [i for i in items if i.get("field_name") == field_name and i.get("record_index") == record_index]
    if not same:
        return None
    if len(same) > 1:
        resolved = [r.decision for r in resolve_decisions(same, decisions)]
        for wanted in (("accepted", "edited"), None):
            found = [i for i, d in zip(same, resolved) if d is not None and (wanted is None or d.get("decision") in wanted)]
            if found:
                return found[0]
    return same[0]


def _new_candidate(document: dict[str, Any], latest: dict[str, Any], items: list[dict[str, Any]],
                   decisions: list[dict[str, Any]], payload: "AddedValueRequest", value: Any, unit: str | None,
                   place: dict[str, Any] | None) -> dict[str, Any]:
    """Phase 2: the candidate for a value the read has no candidate for, and the saved candidate of the same field and
    record when a reviewer already added one (a later decision on it). Raises 404 ``record_not_found`` for a record that
    does not exist."""

    added = added_candidates(decisions)
    indexes = [i.get("record_index") for i in items] + [c.get("record_index") for c in added.values()]
    ints = [i for i in indexes if isinstance(i, int) and not isinstance(i, bool)]
    if payload.record_index == "new":
        index: int | None = max(ints, default=0) + 1
    else:
        index = payload.record_index
        if index not in indexes:
            raise HTTPException(status_code=404, detail="record_not_found")
        for cid, saved in added.items():
            if saved.get("field_name") == payload.field_name and saved.get("record_index") == index:
                return {**saved, "candidate_id": cid}
    evidence_id = str(document.get("evidence_id") or latest.get("evidence_id") or (items[0].get("evidence_id") if items else ""))
    document_id = str(document["document_id"])
    shown = place or {}
    source: dict[str, Any] = {
        "source_reference_id": None, "document_id": document_id, "page_number": shown.get("page_number"),
        "sheet_name": shown.get("sheet_name"), "cell_or_range": shown.get("cell_or_range"),
        "bounding_box": shown.get("bounding_box"), "line": shown.get("line"), "text_snippet": None,
        "parser_block_ids": [], "source_kind": "reviewer_added",
    }
    candidate = {
        "candidate_id": f"candidate::{evidence_id}::{document_id}::{payload.field_name}::added-{uuid4().hex[:12]}",
        "evidence_id": evidence_id, "document_id": document_id, "field_name": payload.field_name,
        "display_label": _label_of(items, latest.get("canonical_type_id"), payload.field_name),
        "raw_value": None, "normalized_value": value, "unit": unit, "confidence": None,
        "source_reference": source, "validation_flags": ["added_by_reviewer"], "record_index": index,
    }
    return candidate


@router.post("/documents/{document_id}/added-values", status_code=201)
def add_value(
    document_id: str,
    payload: AddedValueRequest,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    """Save the value a reviewer selected on the document as the value of a field the read has, with where it is.
    Answers the saved decision (``reviewed_location`` and ``reviewer_entered: true`` among its keys)."""

    document = _visible_document(document_id, user)
    _guard_writable(db, document, user)
    service = reviews_api.current_service()

    results = visible(documents_api.current_pipeline_service().list_extraction_results_by_document(document_id), user)
    if not results:
        raise _refuse(409, "document_not_read")
    latest = results[-1]
    items = [i for i in (latest.get("items") or []) if isinstance(i, dict)]
    decisions = visible(service.list_by_document(document_id), user)
    if not _field_on_type(items, latest.get("canonical_type_id"), payload.field_name):
        raise HTTPException(status_code=422, detail="field_not_on_type")
    item = None if payload.record_index == "new" else _candidate_item(items, decisions, payload.field_name,
                                                                      payload.record_index)
    evidence_id = str((item or {}).get("evidence_id") or document.get("evidence_id") or "")
    if item is not None and (not evidence_id or not is_acceptable_candidate(item, document_id, evidence_id)):
        raise _refuse(409, "candidate_unusable")
    if item is not None:
        require_evidence(evidence_id, user)

    value = _checked_value(payload.value, _value_type(latest.get("canonical_type_id"), payload.field_name))
    unit = payload.unit.strip() if payload.unit else None
    note = payload.note.strip() if payload.note else None
    place = None
    if payload.location is not None:
        _doc, path = stored_file(document_id, user)
        place = validated_location(payload.location, document, path)

    phase2 = item is None
    if item is None:
        # The read has no candidate: the server builds it (or finds the one a reviewer added before for this record).
        candidate = _new_candidate(document, latest, items, decisions, payload, value, unit, place)
        evidence_id = str(candidate["evidence_id"])
        if evidence_id:
            require_evidence(evidence_id, user)
    else:
        # The candidate is the read's own (never the client's), with its record so a re-read finds the record again.
        candidate = candidate_of(item)
        for key in ("record_index", "record_key"):
            if item.get(key) is not None:
                candidate[key] = item[key]
    try:
        return reviews_api.with_location_keys([service.submit_decision(
            candidate=candidate, decision="edited", reviewer_id=user.email, reviewed_value=value,
            reviewed_unit=unit or None, reviewer_note=note or None, org_id=org_of(user),
            audit=_audit(request, user, document, evidence_id, str(latest["pipeline_run_id"])
                         if latest.get("pipeline_run_id") else reviews_api._latest_run_id(evidence_id, document_id)),
            extra={"reviewed_location": place, "added_by_reviewer": phase2, "reviewer_entered": True},
        )])[0] | {"record_index": candidate.get("record_index")}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except DBAPIError as exc:
        if is_lock_timeout(exc):  # another save of this document held its lock for 20 s: nothing was saved
            raise _refuse(409, "busy_try_again") from None
        raise


@router.delete("/documents/{document_id}/added-values/{review_decision_id}")
def remove_value(
    document_id: str,
    review_decision_id: str,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    """Take back a value a reviewer added (``review_decision_id`` is the ``review_decision_id`` the POST answered).
    Answers the ``retracted`` decision written. 404 ``added_value_not_found`` for a decision that is not an added
    value of this document, 409 ``already_removed`` for one taken back already."""

    document = _visible_document(document_id, user)
    _guard_writable(db, document, user)
    service = reviews_api.current_service()
    decisions = visible(service.list_by_document(document_id), user)
    target = next((d for d in decisions if str(d.get("review_decision_id")) == review_decision_id
                   and d.get("reviewer_entered") and d.get("decision") == "edited"), None)
    if target is None:
        raise _refuse(404, "added_value_not_found")
    if review_decision_id in retracted_ids(decisions):
        raise _refuse(409, "already_removed")
    evidence_id = str(target.get("evidence_id") or "")
    require_evidence(evidence_id, user)
    try:
        return reviews_api.with_location_keys([service.submit_decision(
            candidate=target["candidate_snapshot"], decision="retracted", reviewer_id=user.email, org_id=org_of(user),
            audit=_audit(request, user, document, evidence_id, reviews_api._latest_run_id(evidence_id, document_id)),
            extra={"retracts_review_decision_id": review_decision_id},
        )])[0]
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except DBAPIError as exc:
        if is_lock_timeout(exc):
            raise _refuse(409, "busy_try_again") from None
        raise
