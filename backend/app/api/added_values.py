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
``document_set_aside``), a Block 1 reference record (409 ``reference_document``), a locked emission category (409
``category_locked``), a lock timeout (409 ``busy_try_again``), another org's document (404).

No ``from __future__ import annotations``: FastAPI resolves these at runtime.
"""

import math
import re
from datetime import date
from uuid import uuid4
from pathlib import Path
from typing import Annotated, Any, Literal, NamedTuple, Union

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
from backend.app.services.bill_alternate import ALTERNATE_FIELD, ALTERNATE_LABEL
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
from backend.app.services.document_record import UNREADABLE_UNIT, fuel_of, partly_read_unit, unreadable_value
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.note_text import NoteInvalid, clean_note, has_forbidden_control
from backend.app.services.parser_service import ParserService
from backend.app.services.review_bulk_service import candidate_of, is_acceptable_candidate
from backend.app.services.review_decision_service import (
    UNIT_LEFT_OUT,
    AuditContext,
    unit_left_out,
    with_hand_added_markers,
)
from backend.app.services.reviewed_evidence import (
    added_candidates,
    ADDED_BY_REVIEWER,
    READ_AT,
    ReviewedRecord,
    added_record_numbers,
    items_with_added,
    record_key_of,
    resolve_decisions,
    top_record_index,
    retracted_ids,
    to_date,
    to_number,
)

router = APIRouter(prefix="/v1", tags=["reviews"])

MAX_NOTE = 1000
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


ADDED_RECORD = re.compile(r"^added-[0-9a-f]{12}$")
MAX_MORE = 30


class MoreField(BaseModel):
    """Another field of the same record, in the same request."""

    model_config = ConfigDict(extra="forbid")

    field_name: StrictStr = Field(max_length=120)
    value: StrictStr | StrictInt | StrictFloat
    unit: StrictStr | None = Field(default=None, max_length=MAX_UNIT_CHARS)
    location: Location | None = None
    note: StrictStr | None = Field(default=None, max_length=MAX_NOTE)


class AddedValueRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field_name: StrictStr = Field(max_length=120)
    # The record the value belongs to, as in the read's items (``record_index``): null on a single-record document;
    # "new" starts a new record the read did not have (phase 2); the current index of a record added by hand adds to it.
    record_index: StrictInt | Literal["new"] | None = None
    # Phase 2: the stable identity of a record added by hand (``added_record`` in the answer), never changed by a re-read.
    # Use it instead of ``record_index`` to add to such a record.
    record: StrictStr | None = Field(default=None, max_length=40)
    value: StrictStr | StrictInt | StrictFloat
    unit: StrictStr | None = Field(default=None, max_length=MAX_UNIT_CHARS)
    location: Location | None = None
    note: StrictStr | None = Field(default=None, max_length=MAX_NOTE)
    # Other fields of the same record, saved with this one as one unit (a new record from several highlights at once).
    more: list[MoreField] | None = Field(default=None, max_length=MAX_MORE)


def _refuse(status: int, code: str) -> HTTPException:
    return HTTPException(status_code=status, detail=code)


_targets: ExtractionTargetService | None = None


def _value_type(canonical_type_id: Any, field_name: str) -> str | None:
    """The field's value type from the extraction configuration of the read's document type (None when unknown)."""

    global _targets
    if not canonical_type_id:
        return None
    if field_name == ALTERNATE_FIELD:  # the second quantity is checked as the quantity is (a number)
        field_name = "activity_quantity"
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


def _checked_value(value: str | int | float, value_type: str | None, field_name: str | None = None) -> str | int | float:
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
    if field_name == "model_year":  # a four-digit year
        year = str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)
        if not re.fullmatch(r"[1-9]\d{3}", year):
            raise _refuse(422, "value_invalid")
        return int(year)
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


class Place(NamedTuple):
    reference: list[ReviewedRecord]  # the records that sit in Block 1
    engagement: dict[str, Any]
    decision: dict[str, Any] | None  # the reviewer's saved decision on the document (its moves)


async def _checked_state(db: AsyncSession, document: dict[str, Any], user: CurrentUser,
                         per_record: bool = False) -> "Place | None":
    """The document where it stands on the Evidence page, refused when a value may not be added or taken back now.
    With a row in Block 1 it is refused; ``per_record``: only when all of it is there, and the caller refuses the
    records answered as being in Block 1. None: a document of no engagement."""

    if str(document.get("processing_status") or "").lower() in READING_STATES:
        raise _refuse(409, "document_processing")
    engagement_id = document.get("engagement_id")
    if not engagement_id:
        return None
    from backend.app.api import evidence_tree as tree_api  # imports the engagement routes: not at the top

    engagement = await engagement_service.get_engagement(db, str(engagement_id))
    if engagement is None:
        return None
    document_id = str(document["document_id"])
    try:
        service = tree_api._service()
        stamp = await service.cache_stamp(db, engagement)
        loaded, decisions = await tree_api.loaded_for(db, engagement, user, service, stamp)
    except DBAPIError as exc:
        if is_lock_timeout(exc):
            raise _refuse(409, "busy_try_again") from None
        raise
    if any(d.document_id == document_id for d in loaded.aside):
        raise _refuse(409, "document_set_aside")
    state = next((d for d in loaded.docs if d.document_id == document_id), None)
    if state is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    refused = cl.wholly_in_summary_block if per_record else cl.in_summary_block
    if refused(state.slots):
        raise _refuse(409, "reference_document")
    return Place(cl.reference_records(state.slots, state.records), engagement, decisions.get(document_id))


def _guard_writable(db: AsyncSession, document: dict[str, Any], user: CurrentUser,
                    per_record: bool = False) -> Place | None:
    """Archived, being read, set aside, a reference document, a locked category: refused, in that order."""

    documents_api.refuse_archived_document(db, document)
    place = anyio.from_thread.run(_checked_state, db, document, user, per_record)
    reviews_api._refuse_if_locked(db, document, "edited", user)
    return place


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


def validated_location(location: Any, document: dict[str, Any], path: Path,
                       memo: dict[Any, Any] | None = None) -> dict[str, Any]:
    """The place in source-reference form, checked against the stored file. 422 ``location_invalid`` when the kind does
    not suit the file or a number is out of range; 404 ``page_not_found`` (a page the file does not have); and the
    codes of ``GET /documents/{id}/content`` for a sheet or cell it does not have (404 ``sheet_not_found``, 422
    ``invalid_cell``, ``cell_not_found``, ``sheet_required``). ``memo``: a dict kept by a caller that checks several
    places in the same file, so the page count and the parsed content are worked out once."""

    memo = {} if memo is None else memo

    mime = document.get("mime_type")
    kind = ParserService.parser_kind(path, mime)
    suits = {"pdf": "page", "image": "page", "excel": "cell", "xls": "cell", "csv": "cell",
             "docx": "line", "text": "line", "email": "line"}.get(str(kind))
    if suits != location.kind:
        raise _refuse(422, "location_invalid")
    try:
        if location.kind == "page":
            try:
                if "pages" not in memo:
                    memo["pages"] = int(str(renderer.pages(path, document.get("file_name"))["pages"]))
                count = memo["pages"]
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
                if "content" not in memo:
                    memo["content"] = document_content(path, mime)
                sheets = memo["content"].get("sheets") or []  # inside the data the file has
                rows = sheets[0].get("rows") if sheets else None
                if not rows or row > max(r["number"] for r in rows) or column >= int(sheets[0].get("columns") or 0):
                    raise _refuse(422, "cell_not_found")
            else:
                if location.sheet is None:
                    raise _refuse(422, "sheet_required")
                if ("at", location.sheet, location.cell) not in memo:
                    document_content_at(path, mime, location.sheet, location.cell)  # sheet and cell must exist
                    memo[("at", location.sheet, location.cell)] = True
                row, column = parse_cell(location.cell)
            return {"kind": "cell", "sheet_name": location.sheet, "cell_or_range": f"{_column_letters(column)}{row}"}
        if "content" not in memo:
            memo["content"] = document_content(path, mime)
        lines = memo["content"].get("lines") or []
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
    if field_name == ALTERNATE_FIELD:  # the label the reader gives the second quantity it finds itself
        return ALTERNATE_LABEL
    return field_name.replace("_", " ").capitalize()


def _field_on_type(items: list[dict[str, Any]], canonical_type_id: Any, field_name: str) -> bool:
    """The field is one the document's type reads: the read has a candidate for it somewhere, or the type's extraction
    configuration lists it. The second quantity of a bill (``alternate_quantity``, E7) is a field of every type that
    reads ``activity_quantity``: the reader only makes it when it is sure, so a reviewer may add the one it missed."""

    if any(i.get("field_name") == field_name for i in items):
        return True
    if field_name == ALTERNATE_FIELD:
        return _field_on_type(items, canonical_type_id, "activity_quantity")
    try:
        global _targets
        if _targets is None:
            _targets = ExtractionTargetService()
        return any(t.get("field_id") == field_name for t in _targets.get_targets_for_canonical_type(
            str(canonical_type_id or ""), include_deprecated=True, include_ai_only=True))
    except Exception:  # noqa: BLE001
        return False


def _candidate_item(items: list[dict[str, Any]], decisions: list[dict[str, Any]], field_name: str,
                    record_index: int | None) -> list[dict[str, Any]]:
    """The read's candidates the value is saved on, none when the read has none for the field and record (phase 2). When
    the read made two (a conflict between Sustentra's AI and the rules): every one whose latest decision is accepted or
    edited (a settled conflict is never reopened: one reviewed value on one reading and another on its twin would make the
    field a conflict again and drop it from the totals; two readings already reviewed to the same value get the same new
    value), else the one that already carries a decision, else the first. So a second add is a later decision on the same
    candidate, never a second value."""

    same = [i for i in items if i.get("field_name") == field_name and i.get("record_index") == record_index]
    if not same:
        return []
    if len(same) > 1:
        resolved = [r.decision for r in resolve_decisions(same, decisions)]
        reviewed = [i for i, d in zip(same, resolved) if d is not None and d.get("decision") in ("accepted", "edited")]
        if reviewed:
            return reviewed  # every reviewed reading gets the value: one reviewed value on two readings is a conflict
        decided = [i for i, d in zip(same, resolved) if d is not None]
        if decided:
            return decided[:1]
    return same[:1]


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _replaces_a_value(target: "Target", standing: dict[str, dict[str, Any] | None]) -> bool:
    """Whether saving here corrects a value the field already has (so a reason is required): the reading has a value for
    it, or a reviewer's accepted or edited value already stands on it (a second highlight on it too). A value the reading
    missed (no candidate, or a candidate with no value and no reviewed value) is an addition and the note stays optional."""

    for candidate in [c for c in (target.item, target.candidate, *target.twins) if c is not None]:
        if not _blank(candidate.get("normalized_value")) and ADDED_BY_REVIEWER not in (candidate.get("validation_flags") or []):
            return True
        decided = standing.get(str(candidate.get("candidate_id")))
        if decided is not None and decided.get("decision") in ("accepted", "edited"):
            return True
    return False


def edit_replaces_a_value(items: list[dict[str, Any]], decisions: list[dict[str, Any]], candidate_id: str) -> bool:
    """E8: whether an edit of this candidate through the review PUT corrects a value the field already has, by the same
    rule as the highlighter (``_replaces_a_value``): the read has a non-blank value for it, or an accepted or edited
    decision stands on it. Judged on the server's own items and decisions, never the client's candidate. A candidate the
    read does not have is an addition."""

    merged = items_with_added(items, decisions)
    item = next((i for i in merged if i.get("candidate_id") == candidate_id), None)
    if item is None:
        return False
    standing = {str(i.get("candidate_id")): r.decision for i, r in zip(merged, resolve_decisions(merged, decisions))}
    twins = [i for i in merged if i is not item and i.get("field_name") == item.get("field_name")
             and i.get("record_index") == item.get("record_index")]
    return _replaces_a_value(Target(item, twins=twins), standing)


def _source_of(document_id: str, place: dict[str, Any] | None) -> dict[str, Any]:
    shown = place or {}
    return {
        "source_reference_id": None, "document_id": document_id, "page_number": shown.get("page_number"),
        "sheet_name": shown.get("sheet_name"), "cell_or_range": shown.get("cell_or_range"),
        "bounding_box": shown.get("bounding_box"), "line": shown.get("line"), "text_snippet": None,
        "parser_block_ids": [], "source_kind": "reviewer_added",
    }


class Target:
    """Where one value goes: a read candidate (phase 1), a candidate a reviewer added earlier (a later decision on it) or a
    candidate to make (phase 2) on a record the read made or a record a reviewer built (``identity``)."""

    def __init__(self, item: dict[str, Any] | None, candidate: dict[str, Any] | None = None,
                 identity: str | None = None, read_index: int | None = None,
                 twins: list[dict[str, Any]] | None = None) -> None:
        self.item, self.candidate, self.identity, self.read_index = item, candidate, identity, read_index
        self.twins = twins or []  # the other reviewed readings of the same field and record (same value saved on them)


def _target(field_name: str, payload: AddedValueRequest, items: list[dict[str, Any]], decisions: list[dict[str, Any]],
            added: dict[str, dict[str, Any]], numbers: dict[str, int], fresh: str | None) -> Target:
    """The record and candidate a field goes to. ``fresh``: the identity of the record a ``"new"`` request makes (the same
    for every field of the request). Raises 404 ``record_not_found`` for a record that exists nowhere, and 422
    ``record_conflict`` when both ``record`` and ``record_index`` are given."""

    if payload.record is not None:
        if payload.record_index is not None:
            raise HTTPException(status_code=422, detail="record_conflict")
        identity: str | None = payload.record
        if not ADDED_RECORD.match(payload.record) or payload.record not in numbers:
            raise HTTPException(status_code=404, detail="record_not_found")
    elif payload.record_index == "new":
        identity = fresh
    else:
        read_indexes = {i.get("record_index") for i in items}
        if payload.record_index in read_indexes:
            found = _candidate_item(items, decisions, field_name, payload.record_index)
            if found:
                return Target(found[0], twins=found[1:])
            for cid, saved in added.items():  # a value a reviewer added to a record the read made, before
                if saved.get("field_name") == field_name and not saved.get("added_record") \
                        and saved.get("record_index") == payload.record_index:
                    return Target(None, {**saved, "candidate_id": cid}, None, payload.record_index)
            return Target(None, None, None, payload.record_index)  # a candidate to make on that record
        identity = next((i for i, n in numbers.items() if n == payload.record_index), None)
        if identity is None:
            raise HTTPException(status_code=404, detail="record_not_found")
    for cid, saved in added.items():
        if saved.get("added_record") == identity and saved.get("field_name") == field_name:
            return Target(None, {**saved, "candidate_id": cid}, identity)
    return Target(None, None, identity)


def _new_candidate(document: dict[str, Any], latest: dict[str, Any], items: list[dict[str, Any]], target: Target,
                   field_name: str, value: Any, unit: str | None, place: dict[str, Any] | None,
                   number: int | None) -> dict[str, Any]:
    """The candidate for a value the read has no candidate for: made by the server, never taken from the client. On a record
    a reviewer built it carries that record's identity and its current index; on a record the read made, that record's
    index and key (so a re-read finds the record again)."""

    evidence_id = str(document.get("evidence_id") or latest.get("evidence_id") or (items[0].get("evidence_id") if items else ""))
    document_id = str(document["document_id"])
    candidate: dict[str, Any] = {
        "candidate_id": f"candidate::{evidence_id}::{document_id}::{field_name}::added-{uuid4().hex[:12]}",
        "evidence_id": evidence_id, "document_id": document_id, "field_name": field_name,
        "display_label": _label_of(items, latest.get("canonical_type_id"), field_name),
        "raw_value": None, "normalized_value": value, "unit": unit, "confidence": None,
        "source_reference": _source_of(document_id, place), "validation_flags": ["added_by_reviewer"],
    }
    if target.identity:
        candidate["added_record"] = target.identity
        candidate["record_index"] = number
        candidate["record_key"] = f"r{number}:{target.identity}"
    else:
        candidate["record_index"] = target.read_index
        sibling = next((record_key_of(i) for i in items if i.get("record_index") == target.read_index
                        and record_key_of(i)), None)
        if sibling:
            candidate["record_key"] = sibling
    return candidate


def _refuse_if_filed_in_summary_block(place: Place | None, document: dict[str, Any], results: list[dict[str, Any]],
                                      decisions: list[dict[str, Any]], entries: list[dict[str, Any]]) -> None:
    """A record is filed by what it says, then by the reviewer's moves, so a new record (or one a value moves) can land
    in Block 1, where it cannot be reviewed or taken back: refused before it is saved."""

    moves = (place.decision or {}).get("placements") if place else None
    if place is None or not any(isinstance(m, dict) and m.get("to") == cl.BLOCK_SUMMARY for m in moves or []):
        return
    from backend.app.api import evidence_tree as tree_api  # imports the engagement routes: not at the top

    planned = [{"review_decision_id": f"planned-{n}", "candidate_id": e["candidate"]["candidate_id"],
                "candidate_snapshot": e["candidate"], "document_id": str(document["document_id"]),
                "field_name": e["candidate"]["field_name"], "decision": e["decision"],
                "reviewed_value": e["reviewed_value"], "reviewed_unit": e["reviewed_unit"], **e["extra"]}
               for n, e in enumerate(entries)]
    records = tree_api._service().summary_block_records(place.engagement, document, results, [*decisions, *planned],
                                                        place.decision)
    # a decision taken back is not saved there: its candidate may have moved to Block 1 with a re-read
    saving = {str(e["candidate"]["candidate_id"]) for e in entries if e["decision"] != "retracted"}
    if any(v.candidate_id in saving for r in records for f in r.fields.values() for v in f.each()):
        raise _refuse(409, "reference_document")


@router.post("/documents/{document_id}/added-values", status_code=201)
def add_value(
    document_id: str,
    payload: AddedValueRequest,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    """Save the value a reviewer selected on the document as the value of a field, with where it is: a candidate the
    read has (phase 1), or one it did not (phase 2). ``more`` saves other fields of the same record with it, as one unit.
    Answers the saved decision (the first one; every one in ``decisions`` when ``more`` is given), with ``record_index``
    (the record's current index) and, for a record a reviewer built, ``added_record`` (its identity)."""

    document = _visible_document(document_id, user)
    standing_at = _guard_writable(db, document, user, per_record=True)
    reference = standing_at.reference if standing_at else []
    service = reviews_api.current_service()

    results = visible(documents_api.current_pipeline_service().list_extraction_results_by_document(document_id), user)
    if not results:
        raise _refuse(409, "document_not_read")
    latest = results[-1]
    items = [i for i in (latest.get("items") or []) if isinstance(i, dict)]
    decisions = visible(service.list_by_document(document_id), user)
    canonical = latest.get("canonical_type_id")
    added = added_candidates(decisions)
    numbers = added_record_numbers(items_with_added(items, decisions))
    index = payload.record_index if payload.record is None else numbers.get(payload.record)
    if index != "new" and index in {r.record_index for r in reference}:
        raise _refuse(409, "reference_document")
    merged = items_with_added(items, decisions)  # the decision that stands on each candidate, judged in its record
    standing = {str(i.get("candidate_id")): r.decision for i, r in zip(merged, resolve_decisions(merged, decisions))}
    fresh = f"added-{uuid4().hex[:12]}" if payload.record_index == "new" else None
    fresh_number = top_record_index(items) + len(numbers) + 1

    specs: list[Any] = [payload, *(payload.more or [])]
    plan: list[tuple[Any, Target]] = []
    for spec in specs:
        if not _field_on_type(items, canonical, spec.field_name):
            raise HTTPException(status_code=422, detail="field_not_on_type")
        plan.append((spec, _target(spec.field_name, payload, items, decisions, added, numbers, fresh)))
    seen: set[str] = set()
    for spec, target in plan:  # one value per field of a record in one request
        key = f"{target.identity or target.read_index}:{spec.field_name}"
        if key in seen:
            raise HTTPException(status_code=422, detail="field_repeated")
        seen.add(key)

    entries: list[dict[str, Any]] = []
    evidence_id = ""
    run_id = str(latest["pipeline_run_id"]) if latest.get("pipeline_run_id") else None
    for spec, target in plan:
        group = uuid4().hex[:12]  # one highlight: its decisions (two, on twin readings) are taken back together
        item = target.item
        if item is not None:
            evidence_id = str(item.get("evidence_id") or document.get("evidence_id") or "")
            if not evidence_id or not is_acceptable_candidate(item, document_id, evidence_id):
                raise _refuse(409, "candidate_unusable")
        value = _checked_value(spec.value, _value_type(canonical, spec.field_name), spec.field_name)
        unit = spec.unit.strip() if spec.unit else None
        try:
            note = clean_note(spec.note)  # None when it shows nothing: an invisible note is no reason
        except NoteInvalid:
            raise HTTPException(status_code=422, detail="note_invalid") from None
        if unit and has_forbidden_control(unit):
            raise HTTPException(status_code=422, detail="unit_invalid")
        before = item or target.candidate or {}  # a unit not sent again stays: one added earlier is checked too
        saved = value if spec.field_name == "activity_unit" else unit or before.get("unit")
        if unreadable_value(str(canonical), spec.field_name, value, unit or (item or {}).get("unit")) \
                or partly_read_unit(str(canonical), spec.field_name, saved,
                                    fuel_of(items, before.get("record_index", target.read_index))):
            raise HTTPException(status_code=422, detail=UNREADABLE_UNIT)
        if not note and _replaces_a_value(target, standing):
            raise HTTPException(status_code=422, detail="reason_required")  # a correction says why
        place = None
        if spec.location is not None:
            _doc, path = stored_file(document_id, user)
            place = validated_location(spec.location, document, path)
        if item is not None:
            # The candidate is the read's own (never the client's), with its record so a re-read finds the record again.
            candidate = candidate_of(item)
            for key in ("record_index", "record_key"):
                if item.get(key) is not None:
                    candidate[key] = item[key]
            extra: dict[str, Any] = {"reviewed_location": place, "added_by_reviewer": False, "reviewer_entered": True,
                                     "entered_group": group}
        else:
            candidate = target.candidate or _new_candidate(
                document, latest, items, target, spec.field_name, value, unit, place,
                numbers.get(target.identity or "", fresh_number))
            candidate = {**candidate, READ_AT: latest.get("created_at")}
            evidence_id = str(candidate["evidence_id"])
            extra = {"reviewed_location": place, "added_by_reviewer": True, "reviewer_entered": True,
                     "added_record": target.identity, "entered_group": group}
        entries.append({"candidate": candidate, "decision": "edited", "reviewer_id": user.email,
                        "reviewed_value": value, "reviewed_unit": unit or None, "reviewer_note": note or None,
                        "org_id": org_of(user), "extra": extra})
        for twin in target.twins:  # the same value on every other reviewed reading of the field
            twin_candidate = candidate_of(twin)
            for key in ("record_index", "record_key"):
                if twin.get(key) is not None:
                    twin_candidate[key] = twin[key]
            entries.append({**entries[-1], "candidate": twin_candidate})
    for entry in entries:
        require_evidence(str(entry["candidate"]["evidence_id"]), user)
    _refuse_if_filed_in_summary_block(standing_at, document, results, decisions, entries)
    audit = _audit(request, user, document, evidence_id, run_id or reviews_api._latest_run_id(evidence_id, document_id))
    placing = reviews_api.placing_of(db, document)

    def checked_entries(stored: list[dict[str, Any]]) -> list[dict[str, Any]]:
        reviews_api.refuse_counted_in_total(placing, document, results, visible(stored, user), [e["candidate"] for e in entries])
        if unit_left_out(results, visible(stored, user), entries):
            raise HTTPException(status_code=422, detail=UNIT_LEFT_OUT)
        return entries

    try:
        saved = service.submit_locked(document_id, checked_entries, audit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except DBAPIError as exc:
        if is_lock_timeout(exc):  # another save of this document held its lock for 20 s: nothing was saved
            raise _refuse(409, "busy_try_again") from None
        raise
    # numbered as the document stands now (another request may have added a record at the same moment)
    now = added_record_numbers(items_with_added(items, visible(service.list_by_document(document_id), user)))
    shown = reviews_api.with_location_keys(saved, {str(d["review_decision_id"]) for d in saved})
    for decision in shown:
        identity = decision.get("added_record")
        decision["record_index"] = now.get(str(identity)) if identity else (decision["candidate_snapshot"].get("record_index"))
    answer = {**shown[0]}
    if len(shown) > 1:
        answer["decisions"] = shown
    return answer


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
    standing_at = _guard_writable(db, document, user, per_record=True)
    reference = standing_at.reference if standing_at else []
    service = reviews_api.current_service()
    first = next((d for d in with_hand_added_markers(visible(service.list_by_document(document_id), user))
                  if str(d.get("review_decision_id")) == review_decision_id and d.get("reviewer_entered")
                  and d.get("decision") == "edited"), None)
    if first is None:
        raise _refuse(404, "added_value_not_found")
    candidate_id = str(first["candidate_snapshot"].get("candidate_id"))
    if any(v.candidate_id == candidate_id for r in reference for f in r.fields.values() for v in f.each()):
        raise _refuse(409, "reference_document")
    evidence_id = str(first.get("evidence_id") or "")
    require_evidence(evidence_id, user)
    results = visible(documents_api.current_pipeline_service().list_extraction_results_by_document(document_id), user)
    placing = reviews_api.placing_of(db, document)

    def plan(stored: list[dict[str, Any]]) -> list[dict[str, Any]]:
        # worked out from the decisions as read under the document's lock: a request that comes second sees the first's
        # retractions and is refused, so a highlight is never taken back twice
        decisions = with_hand_added_markers(visible(stored, user))
        target = next((d for d in decisions if str(d.get("review_decision_id")) == review_decision_id), None)
        gone = retracted_ids(decisions)
        if target is None or review_decision_id in gone:
            raise _refuse(409, "already_removed")
        group = target.get("entered_group")
        members = [d for d in decisions if d.get("reviewer_entered") and d.get("decision") == "edited"
                   and str(d.get("review_decision_id")) not in gone
                   and (d is target or (group and d.get("entered_group") == group))]
        reviews_api.refuse_counted_in_total(placing, document, results, decisions, [d["candidate_snapshot"] for d in members])
        return [{"candidate": d["candidate_snapshot"], "decision": "retracted", "reviewer_id": user.email,
                 "org_id": org_of(user), "extra": {"retracts_review_decision_id": str(d["review_decision_id"])}}
                for d in members]

    try:
        saved = service.submit_locked(
            document_id, plan,
            _audit(request, user, document, evidence_id, reviews_api._latest_run_id(evidence_id, document_id)))
    except DBAPIError as exc:
        if is_lock_timeout(exc):
            raise _refuse(409, "busy_try_again") from None
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    shown = reviews_api.with_location_keys(saved, set())
    return {**shown[0], **({"decisions": shown} if len(shown) > 1 else {})}
