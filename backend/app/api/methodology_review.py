"""Methodology review: the reviewer's decisions on the client's stated boundary, categories,
exclusions, factor sources, GWP and calculation methods (the page's fields).

* GET    /v1/engagements/{id}/methodology-review                  fields, catalog, boxes, AI status (s1_reader)
* GET    /v1/engagements/{id}/methodology-review/auto-read        the automatic read of summary documents, if one is waiting or running (s1_reader)
* POST   /v1/engagements/{id}/methodology-review/{field_id}/edit    {value}
* POST   /v1/engagements/{id}/methodology-review/{field_id}/reject  {reason}
* POST   /v1/engagements/{id}/methodology-review/{field_id}/revert  back to the previous value
* POST   /v1/engagements/{id}/methodology-review/{field_id}/resolve  {note?}: clear the red box (the issue) of an emission factor or GWP row
* POST   /v1/engagements/{id}/methodology-review/boxes/{box}/accept  accept every pending field of a box at once
* GET    /v1/engagements/{id}/methodology-review/boxes/{box}/history  the box's fields' events and its own, newest first (s1_reader)
* POST   /v1/engagements/{id}/methodology-review/rows               {group}: add an entity or factor row (201)
* DELETE /v1/engagements/{id}/methodology-review/{field_id}         remove a row the reviewer added
* GET    /v1/engagements/{id}/methodology-review/documents/{document_id}/locations  where each suggestion is printed on a PDF (s1_reader)

The rules are in ``services/methodology_review``; a move they refuse answers 409 (state) or
422 (input) with a sentence for the user and writes nothing. Each field is a
``workpaper_items`` row (kind ``methodology``) created on its first action. Who acted and
when come from the session, never the body (bodies forbid unknown fields). Each action
writes one ``methodology_decision`` audit event with the field id, action and status only,
never a value, quote or reason. Writes are s1_writer on an open engagement: another org's
engagement answers 404, a provider_admin 403 and an archived engagement 409.

No ``from __future__ import annotations``: FastAPI resolves these at runtime.
"""

from collections.abc import AsyncIterator, Iterator
import contextlib
from contextlib import asynccontextmanager, contextmanager
import asyncio
import json
from collections import Counter
import logging
from pathlib import Path
import time
from datetime import UTC, datetime
import uuid
from dataclasses import dataclass
from typing import Any, Literal, Protocol

import anyio
import anyio.to_thread
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.adapters.llm.base import (
    LlmClient,
    LlmNotConfigured,
    LlmProviderError,
    LlmRequestRejected,
    StructuredReply,
    TokenUsage,
)
from backend.app.adapters.llm.factory import get_llm
from backend.app.adapters.parsers.pdf_parser import PdfParser
from backend.app.api import documents as documents_api
from backend.app.api.engagements import _visible, require_open_engagement
from backend.app.api import evidence_tree as evidence_tree_api
from backend.app.api.evidence_tree import document_decisions
from backend.app.api.company_column import WORKBOOK_KINDS
from backend.app.api.s1_access import can_see, s1_reader, s1_writer
from backend.app.core.auth import CurrentUser
from backend.app.core.config import Settings, get_settings
from backend.app.core.db import get_db_session, get_sessionmaker_dependency, set_tenant
from backend.app.core.s1_scope import S1Scope, scoped
from backend.app.services import ai_usage, comment_service, consolidation_basis, ef_source, engagement_service
from backend.app.services import calculation_lines, facility_choices, facility_list, facility_tables, facility_undo
from backend.app.services.engagement_recalculation_service import validate_facilities
from backend.app.services import methodology_issues as issues
from backend.app.services.company_column import column as company_column
from backend.app.services import document_parts as dp
from backend.app.services import methodology_explanation as explanation
from backend.app.services import methodology_known as known
from backend.app.services import methodology_prefill as prefill
from backend.app.services import methodology_boxes as box_rules
from backend.app.services import methodology_review as rules
from backend.app.services import quote_locator, source_anchors
from backend.app.services.methodology_gwp import EMBEDDED, use_of
from backend.app.services.document_file_types import served_type
from backend.app.services import workpaper_item_service
from backend.app.services.audit_log import write_audit_event
from backend.app.services.methodology_review import KIND, MethodologyConflict, MethodologyInvalid
from backend.app.services.parser_service import ParserService
from backend.app.services.request_service import actor_of, stamp
from backend.app.services.workpaper_item_service import ITEM_KEY, MAX_PAYLOAD_BYTES

router = APIRouter(prefix="/v1", tags=["methodology-review"])

_NOT_FOUND = HTTPException(status_code=404, detail="That methodology field was not found. Reload the page to see the current fields.")


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EditBody(_Body):
    value: Any


class RejectBody(_Body):
    reason: str


class ResolveBody(_Body):
    note: str | None = None


class RowBody(_Body):
    group: Literal["entities", "factor:scope1", "factor:scope2", "gwp"]


class FacilityAcceptBody(_Body):
    signature: str | None = None
    facilities: list[dict[str, Any]] | None = None


class _Declined(HTTPException):
    """The prefill did not start (busy, switched off, over the limit, nothing to read): 409 with a
    sentence, and ``code`` for the automatic read's record."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(status_code=409, detail=detail)
        self.code = code


class _HasId(Protocol):
    @property
    def id(self) -> uuid.UUID | None: ...


AUTOMATIC_ACTOR = "Sustentra's AI (automatic)"
# An automatic read's marker older than this is stale (the process that wrote it stopped): not shown.
AUTO_READ_FRESH_SECONDS = 600
# What a finished read's marker may show a customer; never a price or a model id, even from an older marker.
_RESULT_KEYS = ("suggested", "dropped", "kept_reviewer_decision", "documents_read", "failed_sections", "reused",
                "read_at", "dropped_detail")


@dataclass(frozen=True)
class _Caller:
    """Who a prefill is for when no signed-in user asked: Sustentra's AI itself (the automatic read).
    It has no user id (rows it writes carry none), sees its own organization's records, and is audited by name."""

    org_id: uuid.UUID
    id: uuid.UUID | None = None
    role: str | None = None

    def can_see(self, record: dict[str, Any]) -> bool:
        owner = record.get("org_id")
        return owner is not None and str(owner) == str(self.org_id)


def auto_read_view(marker: Any, claim: Any = None, now: datetime | None = None) -> dict[str, Any] | None:
    """What the page shows of an automatic read: ``{state, file_names, reason}`` while one is waiting or
    running, and a skip or failure with its sentence (all while recent), else nothing. A "reading" marker whose
    claim has not been renewed for CLAIM_TTL_SECONDS (or is gone) belongs to a process that stopped: it
    reads as a failure, "Reading was interrupted"."""

    if not isinstance(marker, dict) or marker.get("state") not in ("waiting", "reading", "skipped", "failed", "done"):
        return None
    now = now or _now()
    state, reason = marker["state"], marker.get("reason")
    try:
        age = (now - datetime.fromisoformat(str(marker.get("at")).replace("Z", "+00:00"))).total_seconds()
        beat = datetime.fromisoformat(str((claim or {}).get("at")).replace("Z", "+00:00")) if isinstance(claim, dict) else None
    except ValueError:
        return None
    if age > AUTO_READ_FRESH_SECONDS:
        return None
    if state == "reading" and (beat is None or (now - beat).total_seconds() > CLAIM_TTL_SECONDS):
        state, reason = "failed", INTERRUPTED
    view: dict[str, Any] = {"state": state, "file_names": list(marker.get("file_names") or []), "reason": reason}
    if state == "done":  # a finished read (MVP-237): what it read, and each document read in part with its sentence
        view["not_read"] = [d for d in marker.get("not_read") or [] if isinstance(d, dict)]
        if isinstance(marker.get("result"), dict):  # only what a customer may see: a marker stored earlier may hold more
            view["result"] = {k: v for k, v in marker["result"].items() if k in _RESULT_KEYS}
    if state == "failed" and isinstance(marker.get("status"), int):
        view["status"] = marker["status"]
    return view


@contextmanager
def _rules() -> Iterator[None]:
    """Turn a refused move into 409 and malformed input into 422."""

    try:
        yield
    except MethodologyConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except MethodologyInvalid as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _public(record: dict[str, Any]) -> dict[str, Any]:
    """The record as the API returns it, with the explanation of its suggestion (why Sustentra's AI suggested it)."""

    out = rules.public(record)
    field = rules.catalog_field(str(record["field_id"])) or rules.row_field(str(record["field_id"]))
    if field is not None and isinstance(out.get("suggestion"), dict) and out["suggestion"].get("origin") not in known.ORIGINS:
        # (a value made from Setup or the documents is not an AI reading: it has no AI explanation)
        # from the suggestion as stored: its quotes are per entry, in the order the AI gave them
        out["explanation"] = explanation.explain(field, record.get("suggestion"))
    if field is not None and field.get("kind") == "factor":  # the database's full name, when the row names a listed one
        # several sources in one row: no single database name, so the company's words are shown
        named = ef_source.sources_of_row(issues.current_value(record)).taken
        out["database_name"] = ef_source.label_of(named[0]) if len(named) == 1 else None
        # what the calculation reads the row as: the editor shows it as selected while the value stores none
        out["database_sources"] = [{"id": i, "name": ef_source.label_of(i)} for i in named]
    return out


def _now() -> datetime:
    return datetime.now(UTC)


async def _facts(db: AsyncSession, engagement: dict[str, Any]) -> dict[str, Any]:
    """The emission factors and GWP values the company column holds from the company's workbook
    (``methodology_issues.workbook_facts``). Display and Accept checks only; no number reads it."""

    from backend.app.api.company_column import current_events  # imports the recalculation, so not at the top

    events = await current_events(db, engagement)  # nothing a withdrawn or replaced workbook gave
    return issues.workbook_facts(company_column.by_line(events))


def _with_issue(item: dict[str, Any], record: dict[str, Any], facts: dict[str, Any],
                stored: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """The row as the API returns it, with its ``issue`` (``{code, message, resolved, resolved_by, resolved_at}`` or
    null). ``stored``: every Methodology record, for the other Scope 1 rows a factor row is compared with."""

    return {**item, "issue": issues.view(str(record["field_id"]), record, facts, stored)}


async def _public_with_issue(db: AsyncSession, engagement: dict[str, Any], record: dict[str, Any]) -> dict[str, Any]:
    if not issues.has_issues(str(record["field_id"])):
        return _with_issue(_public(record), record, {})
    return _with_issue(_public(record), record, await _facts(db, engagement), await _all_records(db, engagement))


def new_client(settings: Settings) -> LlmClient | None:
    """The Claude client, or None when this deployment has none set up (tests replace this)."""

    try:
        return get_llm(settings, timeout_s=prefill.REQUEST_TIMEOUT_S)
    except LlmNotConfigured:
        return None


_CONFIG = "Sustentra's AI couldn't process this request (configuration)."


def _is_request_rejected(exc: BaseException) -> bool:
    """True when the provider refused the request itself (400, 401, 403, 404, 422): retrying cannot help."""

    return isinstance(exc, LlmRequestRejected)


def _reason(exc: BaseException) -> str:
    """A neutral word for what went wrong, safe for any customer: busy, rate limited, refused, timed out, not
    available or failed. The provider's own message (it can name the vendor or the model, billing or token counts)
    is never forwarded; ``_log_call_failure`` keeps it in the server log."""

    if not isinstance(exc, LlmProviderError):
        return "failed"
    status = exc.status_code
    text = f"{exc.cause_name} {exc.error_type or ''} {exc.message}".lower()
    if "credit balance" in text or "billing" in text or "connection" in text or status in (402, 404):
        return "not available"
    if "timeout" in text or "timed out" in text or status in (408, 504):
        return "timed out"
    if status == 429:
        return "rate limited"
    if status in (503, 529) or "overloaded" in text:
        return "busy"
    if isinstance(exc, LlmRequestRejected) or status in (400, 401, 403, 422):
        return "refused"
    return "failed"


def _log_call_failure(exc: BaseException, part: str = "") -> None:
    """Exception type, and for a provider answer its status, error type, message and request id.

    The provider's message describes the request's shape (for example a schema limit), not the
    document; the prompt and the documents are never logged.
    """

    if isinstance(exc, LlmProviderError) and exc.status_code is not None:
        logger.warning("methodology prefill: Claude call failed part=" + part + " (%s) status=%s error_type=%s request_id=%s message=%s",
                       exc.cause_name, exc.status_code, exc.error_type, exc.request_id, exc.message[:500])
    else:
        name = exc.cause_name if isinstance(exc, LlmProviderError) else type(exc).__name__
        logger.warning("methodology prefill: Claude call failed part=%s (%s)", part, name)


def _combine(results: list[prefill.PartResult]) -> tuple[StructuredReply[prefill.PrefillOutput] | None, list[dict[str, str]]]:
    """The calls as one reply (for the ledger and ``verify``), and the sections that gave nothing.

    The calls are the four questions of every part of every document read (MVP-237), in document and part
    order. The reply is "ok" when at least one call is; otherwise it carries the first call's outcome. None
    when every call raised. Usage and cost are the sum of the calls that were answered. A section is listed
    once, with the first reason, when any of its calls gave nothing.
    """

    failed: list[dict[str, str]] = []
    replies: list[StructuredReply[Any]] = []
    for result in results:
        label = prefill.PART_LABELS[result.part]
        known = any(f["section"] == label for f in failed)
        if result.reply is None:
            if not known:
                failed.append({"section": label, "reason": _reason(result.error) if result.error else "no answer"})
        elif result.reply.outcome == "ok" and result.reply.output is not None:
            replies.append(result.reply)
        else:
            if not known:
                failed.append({"section": label, "reason": result.reply.outcome})
            replies.append(result.reply)
    if not replies:
        return None, failed
    good = [r.reply.output for r in results if r.reply and r.reply.outcome == "ok" and r.reply.output is not None]
    first = next((r for r in replies if r.outcome == "ok"), replies[0])
    costs = [r.cost_microusd for r in replies]
    usage = sum((r.usage for r in replies), TokenUsage())
    combined = StructuredReply(
        outcome=first.outcome, output=prefill.merge_parts(good) if good else None, model=first.model, usage=usage,
        cost_microusd=None if any(c is None for c in costs) else sum(c for c in costs if c is not None),
        request_id=first.request_id, stop_reason=first.stop_reason, refusal_category=first.refusal_category)
    return combined, failed


CAP_REACHED_SENTENCE = "This month's limit on Sustentra's AI and scans has been reached."
CAP_WOULD_BE_PASSED_SENTENCE = ("This month's limit on Sustentra's AI and scans would be passed by reading the "
                                "documents, so they were not read.")


def _gate(settings: Settings, spent_microusd: int, candidates: list[dict[str, Any]]) -> tuple[str | None, str | None]:
    """Why Claude cannot be asked now (code, sentence), or (None, None)."""

    if not settings.ai_suggestions_enabled:
        return "off", "Suggestions from the documents are switched off for this deployment."
    if new_client(settings) is None:
        return "not_configured", ("Suggestions from the documents are switched on, but Sustentra's AI is not set up "
                                  "for this deployment. Contact support.")
    if ai_usage.cap_reached(spent_microusd, settings.ai_monthly_cap_usd):
        return "cap_reached", CAP_REACHED_SENTENCE
    if not candidates:
        return "no_documents", prefill.NO_DOCUMENTS
    return None, None


async def _candidates(db: AsyncSession, engagement: dict[str, Any], user: CurrentUser | _Caller
                      ) -> list[dict[str, Any]]:
    """The documents Claude would read: summary documents the reviewer has not set aside."""

    sees = user.can_see if isinstance(user, _Caller) else (lambda record: can_see(record, user))
    return prefill.candidate_documents(
        documents_api.current_upload_service(), documents_api.current_pipeline_service(),
        str(engagement["id"]), sees, await document_decisions(db, engagement))


async def ai_status(db: AsyncSession, engagement: dict[str, Any], user: CurrentUser,
                    settings: Settings | None = None) -> dict[str, Any]:
    """Whether Claude suggestions can be asked for now, and the numbers behind it."""

    settings = settings or get_settings()
    ai_microusd, scan_microusd, scan_pages = await ai_usage.month_breakdown(db, engagement["org_id"])
    spent = ai_microusd + scan_microusd  # the one limit counts both
    candidates = await _candidates(db, engagement, user) if settings.ai_suggestions_enabled else []
    code, reason = _gate(settings, spent, candidates)
    status: dict[str, Any] = {"enabled": code is None, "reason_code": code, "reason": reason}
    if user.role == "provider_admin":  # Sustentra staff only: no customer sees the price, the limit or the model
        status.update({"provider": settings.ai_provider, "model": settings.ai_model,
                       "month_spend_usd": round(ai_microusd / ai_usage.MICRO, 2),
                       "scan_spend_usd": round(scan_microusd / ai_usage.MICRO, 2), "scan_pages": scan_pages,
                       "cap_usd": settings.ai_monthly_cap_usd})
    return status


def _definition(field_id: str) -> dict[str, Any] | None:
    return rules.catalog_field(field_id) or rules.row_field(field_id)


async def _locked(db: AsyncSession, engagement: dict[str, Any], field_id: str, user: CurrentUser
                  ) -> tuple[dict[str, Any], dict[str, Any]]:
    """The field's definition and stored record, locked until the transaction ends. A fixed
    field gets its row on first use; a row that was never added, or was removed, is a 404."""

    field = _definition(field_id) if ITEM_KEY.match(field_id) else None
    if field is None:
        raise _NOT_FOUND
    if not field.get("user_added"):
        await workpaper_item_service.insert_item(
            db, org_id=engagement["org_id"], engagement_id=engagement["id"], kind=KIND, item_key=field_id,
            payload=rules.new_record(field_id), user_id=user.id)
    found = await workpaper_item_service.get_items(db, engagement["id"], KIND, [field_id], for_update=True)
    if not found or found[0]["payload"].get("removed"):
        raise _NOT_FOUND
    return field, found[0]["payload"]


async def _update_meta(db: AsyncSession, engagement: dict[str, Any], user: _HasId, *,
                       prefill_ran_at: str | None = None, covered: list[str] | None = None,
                       fingerprint: str | None = None, reveal: str | None = None, auto_read: dict[str, Any] | None = None) -> None:
    """The page-state item (prefill marker, revealed rows), created on first use and locked while
    it is changed."""

    await workpaper_item_service.insert_item(
        db, org_id=engagement["org_id"], engagement_id=engagement["id"], kind=KIND, item_key=rules.META_KEY,
        payload=rules.new_meta(), user_id=user.id)
    [row] = await workpaper_item_service.get_items(db, engagement["id"], KIND, [rules.META_KEY], for_update=True)
    meta = {**rules.new_meta(), **row["payload"]}
    if prefill_ran_at:
        meta["prefill_ran_at"] = prefill_ran_at
        meta["prefill_covered"] = covered or []
        meta["prefill_fingerprint"] = fingerprint  # what this read depended on; None: never reused
    if reveal and reveal not in meta["revealed"]:
        meta["revealed"] = [*meta["revealed"], reveal]
    if auto_read is not None:
        meta["auto_read"] = auto_read
    await workpaper_item_service.update_payload(db, engagement["id"], KIND, rules.META_KEY, meta, user.id)


async def _save(db: AsyncSession, engagement: dict[str, Any], field_id: str, record: dict[str, Any],
                user: CurrentUser) -> dict[str, Any]:
    if workpaper_item_service.payload_size(record) > MAX_PAYLOAD_BYTES:
        raise HTTPException(
            status_code=422,
            detail="This field's history is too long to record another change. Contact support if you need more.")
    row = await workpaper_item_service.update_payload(db, engagement["id"], KIND, field_id, record, user.id)
    return row["payload"]


async def _audit(db: AsyncSession, request: Request, user: CurrentUser, engagement: dict[str, Any],
                 field_id: str, action: str, status: str | None, restored: str | None = None) -> None:
    await write_audit_event(
        db,
        "methodology_decision",
        org_id=engagement["org_id"],
        actor_user_id=user.id,
        actor_role=user.role,
        target_type="engagement",
        target_id=str(engagement["id"]),
        request_id=getattr(request.state, "request_id", None),
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
        # never a value or reason; a revert also says what it restored: previous, detected or empty
        metadata={"field_id": field_id, "action": action, "status": status, **({"restored": restored} if restored else {})},
    )


async def _unplaced_notes(db: AsyncSession, engagement: dict[str, Any]) -> list[dict[str, Any]]:
    """The live notes the page has no line or box for: on a section key that is not a box now (the old combined
    ``scope2`` group) and on an entity row, which no screen draws (PRO-4). One entry per key, ``{notes_key,
    notes_count, latest_note_at}``; an entity row's also has ``target_type`` and ``label``. Notes are never moved: one
    stays on the key it was written under (ruling Q2). Empty when every note sits on a box."""

    def entry(key: str, n: int) -> dict[str, Any]:
        latest = getattr(n, "latest", None)
        return {"notes_key": key, "notes_count": int(n), "latest_note_at": latest.isoformat() if latest else None}

    counts = await comment_service.section_note_counts(db, engagement["id"])
    out = [entry(key, n) for key, n in sorted(counts.items()) if key not in rules.BOX_LABELS and int(n) > 0]
    entities = await comment_service.entity_note_counts(db, engagement["id"])
    out += [{**entry(key, n), "target_type": "methodology_field",
             "label": f"{rules.BOX_LABELS['boundary']} › Entity"} for key, n in sorted(entities.items())]
    return out


# (document id, content hash, whose inventory, whether it is the facility list) -> the facility rows of a workbook, so a page load parses each file once.
_WORKBOOK_ROWS: dict[tuple[str, str, facility_tables.Inventory, bool, bool], list[dict[str, Any]]] = {}
_WORKBOOK_ROWS_MAX = 128


def _workbook_rows(document: dict[str, Any], inventory: facility_tables.Inventory,
                   is_list: bool = False, ghg_workbook: bool = False) -> list[dict[str, Any]] | None:
    """The facility rows of one stored workbook or CSV, or of the facility tables of a Word document or PDF (none for any
    other file); None for a workbook or CSV that cannot be read. ``is_list``: it is the company's facility list, so every
    row of it is accounted for."""

    kind = None
    try:
        storage = documents_api.current_upload_service().storage_service
        uri = str(document.get("storage_uri") or "")
        owner = document.get("org_id")
        if not uri or (owner is not None and not storage.is_owned_by(uri, str(owner))):
            return []
        path = storage.resolve_storage_uri(uri)
        kind = ParserService.parser_kind(path, document.get("mime_type"))
        if kind not in (*WORKBOOK_KINDS, "csv", "pdf", "docx", "doc"):
            return []
        document_id = str(document["document_id"])
        key = (document_id, str(document.get("sha256") or document.get("content_hash") or uri), inventory, is_list, ghg_workbook)
        if key not in _WORKBOOK_ROWS and kind in ("pdf", "docx", "doc"):
            # a table written in a document. A PDF is read from its text layer only: a page load never calls OCR
            written = (PdfParser().parse(path, document_id, "facility-list") if kind == "pdf"
                       else ParserService().parse_document(path, document_id, "facility-list",
                                                           mime_type=document.get("mime_type")))
            if len(_WORKBOOK_ROWS) >= _WORKBOOK_ROWS_MAX:
                _WORKBOOK_ROWS.clear()
            _WORKBOOK_ROWS[key] = facility_tables.from_document(
                written, document_id, document.get("file_name"), inventory, is_list)
        if key not in _WORKBOOK_ROWS:
            parsed = ParserService().parse_document(path, document_id, "facility-list", mime_type=document.get("mime_type"))
            grid = facility_tables.grid_of(parsed)
            if not grid.sheets:  # the parser answers a damaged file with no cells
                raise ValueError("no cells")
            if len(_WORKBOOK_ROWS) >= _WORKBOOK_ROWS_MAX:
                _WORKBOOK_ROWS.clear()
            rows = facility_tables.from_grid(
                grid, document_id, document.get("file_name"), inventory, is_list, ghg_workbook) + facility_tables.hidden_lists(
                parsed, document_id, document.get("file_name"), is_list)
            earlier = facility_tables.earlier_workbook(grid, document.get("file_name"), inventory)
            _WORKBOOK_ROWS[key] = [{**row, "earlier": True} for row in rows] if earlier else rows
        return _WORKBOOK_ROWS[key]
    except Exception as exc:  # noqa: BLE001 - the page must open without it; log the type only
        logging.getLogger(__name__).warning("methodology: workbook %s not read for facilities (%s)",
                                            document.get("document_id"), type(exc).__name__)
        return [] if kind in ("pdf", "docx", "doc") else None  # a report that can't be read holds back no list


async def _loaded(db: AsyncSession, engagement: dict[str, Any], user: CurrentUser) -> Any:
    """The Evidence tree's loaded documents, or None when they cannot be read (the page opens without them)."""

    try:
        service = evidence_tree_api._service()
        loaded, _ = await evidence_tree_api.loaded_for(db, engagement, user, service,
                                                       await service.cache_stamp(db, engagement))
        return loaded
    except Exception:
        logging.getLogger(__name__).warning("methodology: could not read where the documents are placed", exc_info=True)
        return None


async def _suggested_facilities(db: AsyncSession, engagement: dict[str, Any], loaded: Any,
                                stored: dict[str, Any]) -> dict[str, Any]:
    """The company's facility list as its documents give it (``services/facility_list``). Set-aside documents are not
    read; a workbook is read when it is a summary document (Block 1, by its type or because a reviewer moved it there) or
    a facility list."""

    if loaded is None:  # not "the documents list nothing": nothing is suggested from what is left
        return facility_list.suggest([], [])
    docs = list(loaded.docs)
    tables: list[dict[str, Any]] = []
    unread: list[dict[str, Any]] = []
    inventory = facility_tables.inventory_of(
        engagement.get("client_name"), engagement.get("reporting_period_start"), engagement.get("reporting_period_end"))
    for doc in docs:
        is_list = doc.canonical_type_id in facility_list.LIST_TYPES
        if is_list or doc.canonical_type_id in calculation_lines.SUMMARY_TYPES or calculation_lines.in_summary_block(doc.slots):
            rows = await run_in_threadpool(_workbook_rows, doc.document, inventory, is_list,
                                           doc.canonical_type_id == "CT-GHG-WORKBOOK")
            if rows is None:
                unread.append({"document_id": str(doc.document_id), "file_name": doc.document.get("file_name") or "",
                               "is_list": is_list})
            tables += rows or []
    settings = engagement.get("settings")
    records = facility_list.from_records(docs)

    def suggested(rows: list[dict[str, Any]]) -> dict[str, Any]:
        return facility_list.suggest(
            records, rows, unread_documents=unread,
            exclusions=known.exclusions_of(stored.get(known.EXCLUSION_ID)), **facility_list.reviewer_of(settings))

    if _accepted_without_reports(settings) and any(row.get("report") or row.get("earlier") for row in tables):
        # as it was read then: no report's table, and an earlier year's workbook like any other
        before = suggested([{k: v for k, v in row.items() if k != "earlier"} for row in tables if not row.get("report")])
        if facility_list.state_of(before, settings) != "pending":
            return before
    return suggested(tables)


def _accepted_without_reports(settings: dict[str, Any] | None) -> bool:
    """A list accepted before the tables in reports were read: it is read as it was then, so it stays accepted, until
    the other documents change or the Accept is undone."""

    shares = (settings or {}).get(consolidation_basis.ACCEPTED_KEY)
    return bool(shares and not shares.get("reports"))


async def _refresh_known(db: AsyncSession, engagement: dict[str, Any], user: CurrentUser, loaded: Any,
                         excluded: list[dict[str, Any]]) -> None:
    """Suggest what Setup and the supporting documents already say (``services/methodology_known``). Nothing is
    decided: the values are pending suggestions, and a field a reviewer decided or the AI suggested is left alone. Only
    a writer on an active engagement (a provider_admin only reads). A documents read that fails leaves the suggestions
    made from documents as they are."""

    if user.role == "provider_admin" or engagement.get("status") != "active":
        return
    placed = None if loaded is None else known.placed_categories(loaded, engagement.get("settings"))
    try:
        async with db.begin_nested():  # a failed refresh is rolled back alone; the page still opens
            await known.refresh(db, engagement, user.id, known.known(engagement, placed or {}, excluded),
                                evidence=placed is not None, now=_now())
    except Exception:
        logging.getLogger(__name__).warning("methodology: could not suggest from Setup and the documents", exc_info=True)


@router.get("/engagements/{engagement_id}/methodology-review", response_model=dict[str, Any])
async def get_methodology_review(
    engagement_id: str,
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    engagement = await _visible(db, engagement_id, user)
    loaded = await _loaded(db, engagement, user)
    suggestion = await _suggested_facilities(db, engagement, loaded, await _all_records(db, engagement))
    await _refresh_known(db, engagement, user, loaded, suggestion["excluded"])
    stored = {row["item_key"]: row["payload"]
              for row in await workpaper_item_service.list_items(db, engagement["id"], KIND)}
    meta = {**rules.new_meta(), **stored.get(rules.META_KEY, {})}
    facts = await _facts(db, engagement)
    fields = []
    for f in rules.CATALOG:
        record = stored.get(f["field_id"]) or rules.new_record(f["field_id"])
        item = {**_with_issue(_public(record), record, facts, stored), "display_state": rules.display_state(record, meta),
                "shown": rules.is_shown(f, record, meta, stored)}
        fields.append(item)
    catalog = [dict(f) for f in rules.CATALOG]
    for key, record in stored.items():  # rows the reviewer added, oldest first
        definition = rules.row_field(key)
        if definition is not None and not record.get("removed"):
            definition["user_added"] = bool(record.get("user_added"))  # the record's flag is the truth
            fields.append({**_with_issue(_public(record), record, facts, stored), "display_state": rules.HAS_VALUE,
                           "shown": True})
            catalog.append(definition)
    return {
        "prefill_ran_at": meta.get("prefill_ran_at"),
        "auto_read": auto_read_view(meta.get("auto_read"), meta.get("claim")),
        "fields": fields,
        "catalog": catalog,
        "groups": [{"group": g, "label": label} for g, label in rules.GROUPS],
        # the page's boxes in the sheet's order; each says which fields it holds and whether it is shown
        "boxes": [{**b, "version": box_rules.version(b["box"], stored, engagement.get("settings"))}
                  for b in rules.page_boxes(stored)],
        # live notes on a section the page no longer has (the old combined Scope 2): counts only, never text
        "unplaced_notes": await _unplaced_notes(db, engagement),
        "row_groups": list(rules.ROW_GROUPS),
        # BE-11e: the emission factor source each scope calculates with, and why it is the default when it is
        "ef_sources": ef_source.choice_from_records(stored),
        # PRO-20: the Organizational boundary box's share column (one row per facility) and the list's one Accept
        "facility_shares": await _facility_shares(db, engagement, stored, suggestion),
        # PRO-121: the company's facility list as its documents give it, and whether it waits for Accept
        "facility_list": facility_list.view(suggestion, engagement.get("settings")),
        "ai": await ai_status(db, engagement, user),
    }


@router.get("/engagements/{engagement_id}/methodology-review/boundary-approach", response_model=dict[str, Any])
async def get_boundary_approach(
    engagement_id: str,
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    """PRO-125: the accepted organizational boundary approach, else ``null``. Small: the header reads it."""

    engagement = await _visible(db, engagement_id, user)
    return {"approach": await consolidation_basis.accepted_approach(db, engagement["id"])}


@router.get("/engagements/{engagement_id}/methodology-review/auto-read", response_model=dict[str, Any])
async def get_auto_read(
    engagement_id: str,
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    """Whether Sustentra's AI is about to read, or reading, this engagement's summary documents by itself
    (``{state: waiting | reading | skipped, file_names, reason}``), else ``null``. Small: the Evidence page polls it."""

    engagement = await _visible(db, engagement_id, user)
    found = await workpaper_item_service.get_items(db, engagement["id"], KIND, [rules.META_KEY])
    payload = found[0]["payload"] if found else {}
    return {"auto_read": auto_read_view(payload.get("auto_read"), payload.get("claim"))}


async def _act(action: str, field_id: str, request: Request, user: CurrentUser, engagement: dict[str, Any],
               db: AsyncSession, **inputs: Any) -> dict[str, Any]:
    with _busy():
        field, record = await _locked(db, engagement, field_id, user)
    now, actor = _now(), actor_of(user)
    latest_year = rules.period_end_year(engagement)  # the latest base year
    with _rules():
        if action == "edit":
            updated = rules.edit(record, field, inputs["value"], actor, now, latest_year)
        elif action == "reject":
            updated = rules.reject(record, field, inputs["reason"], actor, now)
        else:
            updated = rules.revert(record, field, actor, now, latest_year)
    saved = await _save(db, engagement, field_id, updated, user)
    restored = (saved.get("history") or [{}])[-1].get("restored") if action == "revert" else None
    await _audit(db, request, user, engagement, field_id, action, rules.status_of(saved), restored=restored)
    return await _public_with_issue(db, engagement, saved)


@router.post("/engagements/{engagement_id}/methodology-review/rows", status_code=201, response_model=dict[str, Any])
async def add_row(
    body: RowBody,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    engagement: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    field_id = rules.new_row_id(body.group)
    # Removed rows count on purpose: it bounds the rows an engagement can ever hold.
    added = [r for r in await workpaper_item_service.list_items(db, engagement["id"], KIND)
             if r["payload"].get("user_added")]
    if len(added) >= rules.MAX_ADDED_ROWS:
        raise HTTPException(
            status_code=409,
            detail=f"This engagement already has the most rows a reviewer can add ({rules.MAX_ADDED_ROWS}). "
                   "Edit an existing row instead.")
    record = rules.new_row(field_id, actor_of(user), _now())
    row = await workpaper_item_service.insert_item(
        db, org_id=engagement["org_id"], engagement_id=engagement["id"], kind=KIND, item_key=field_id,
        payload=record, user_id=user.id)
    if row is None:  # a random id colliding: not expected
        raise HTTPException(status_code=409, detail="The row could not be added. Try again.")
    await _audit(db, request, user, engagement, field_id, "add_row", rules.PENDING)
    return {**_public(row["payload"]), "field": {**(rules.row_field(field_id) or {}), "user_added": True}}


@router.post("/engagements/{engagement_id}/methodology-review/{field_id}/reveal", response_model=dict[str, Any])
async def reveal_field(
    field_id: str,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    engagement: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    """"Add an item": show a hidden optional row, ready for a value. Remembered per engagement."""

    field = rules.catalog_field(field_id) if ITEM_KEY.match(field_id) else None
    if field is None:
        raise _NOT_FOUND
    if field.get("required", True):
        raise HTTPException(status_code=422, detail=f"'{field['label']}' is always shown, so there is nothing to add.")
    await _update_meta(db, engagement, user, reveal=field_id)
    await _audit(db, request, user, engagement, field_id, "reveal", None)
    return {"field_id": field_id, "shown": True}


async def _facility_shares(db: AsyncSession, engagement: dict[str, Any], stored: dict[str, Any],
                           suggestion: dict[str, Any]) -> dict[str, Any]:
    basis = consolidation_basis.basis_from_records(stored)
    if basis is not None:  # the mapping feeds the pre-PRO-20 carry-over of an entity's equity %
        from backend.app.services import consolidation_mapping
        basis["mapping"] = await consolidation_mapping.current(db, engagement["id"])
    approach, settings = (basis or {}).get("approach"), engagement.get("settings") or {}
    shown = (facility_list.waiting(suggestion, settings)[0]  # the list the box shows
             if facility_list.state_of(suggestion, settings) == "pending" else settings.get("facilities"))
    return {**consolidation_basis.list_view(approach, settings, basis),
            "carried": consolidation_basis.carried_shares(approach, shown, basis)}


def _list_changed() -> HTTPException:
    return HTTPException(status_code=409, detail={
        "code": "facility_list_changed",
        "message": "The facility list changed, so check it and accept it again."})


def _take_over(settings: dict[str, Any], suggestion: dict[str, Any], signature: str | None,
               user: CurrentUser) -> dict[str, Any]:
    """The settings with the company's list, as the reviewer left it, in place of the facility list."""

    facilities, removed = facility_list.waiting(suggestion, settings)
    if signature != suggestion["signature"]:
        raise _list_changed()
    if facility_list.size_of(facilities) > facility_list.MAX_LIST_BYTES:
        raise HTTPException(status_code=422, detail={"code": "facility_list_too_large", "message": (
            "The facility list is over the size limit, so it can't be accepted.")})
    try:
        validate_facilities(facilities)  # a list a later save would refuse must not get in
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    out = {k: v for k, v in settings.items() if k != facility_list.DRAFT_KEY}
    out["facilities"] = facilities
    if "recalculation" in out:
        out["recalculation"] = facility_choices.keep_with_sites(out["recalculation"], settings.get("facilities") or [], facilities)
    out[facility_list.ACCEPTED_KEY] = {"signature": suggestion["signature"], "by": str(user.id), "at": stamp(_now()),
                                       "documents": suggestion["documents"],
                                       "removed": removed}
    return out


async def _accept_list(db: AsyncSession, request: Request, user: CurrentUser, engagement: dict[str, Any],
                       locked: dict[str, Any], body: FacilityAcceptBody | None, at: str) -> dict[str, Any]:
    """The facility list's Accept on the locked engagement, made at ``at``: its own button and the Organizational
    boundary box's Accept both write through here. Everything is checked before anything is written."""

    settings = dict(locked.get("settings") or {})
    found = dict(settings)
    stored = await _all_records(db, engagement)
    suggestion = await _suggested_facilities(db, locked, await _loaded(db, locked, user), stored)
    pending = facility_list.state_of(suggestion, settings) == "pending"
    current = facility_list.waiting(suggestion, settings)[0] if pending else settings.get("facilities") or []
    shown = body.facilities if body is not None else None
    if (pending and shown is None) or (shown is not None and not facility_list.same_list(shown, current)):
        raise _list_changed()  # what is accepted is what the page showed
    if any(not str(f.get("name") or "").strip() for f in current):
        raise HTTPException(status_code=422, detail="Every facility needs a name.")
    if pending:
        settings = _take_over(settings, suggestion, body.signature if body else None, user)
    basis = await consolidation_basis.load_basis(db, engagement["id"], settings)
    approach = (basis or {}).get("approach")
    chosen = consolidation_basis.control_choices(approach, settings)
    for facility in settings.get("facilities") or [] if pending else []:
        entered = chosen.get(calculation_lines.facility_anchor_id(facility))
        if entered is not None and not consolidation_basis.allowed(
                approach, entered, consolidation_basis.share_pct(facility.get("jointVenturePct"))):
            raise HTTPException(status_code=409, detail={
                "code": "facility_share_not_allowed",
                "message": f"{facility.get('name')}: {entered:g}% is not a share under {approach}."})
    try:
        record = consolidation_basis.accept_record(approach, settings, str(user.id), at, basis)
    except consolidation_basis.AcceptRefused as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code, "message": exc.message}) from exc
    before = settings.get(consolidation_basis.ACCEPTED_KEY)
    if pending or not _accepted_without_reports(found):  # this Accept was made with the report tables read
        record = {**record, "reports": True}
    if before:  # one step back, for Undo accept
        record = {**record, "previous": {k: v for k, v in before.items() if k != "previous"}}
    # A share chosen under another control approach ends here: back under it, the facility is at 100 until one is chosen again.
    settings["facilities"] = [{k: v for k, v in f.items() if k != "controlShare" or (v or {}).get("approach") == approach}
                              for f in settings.get("facilities") or []]
    settings[consolidation_basis.ACCEPTED_KEY] = {**record, "changed": facility_undo.changes(found, settings)}
    row = await engagement_service.update_engagement(db, engagement["id"], {"settings": settings})
    await write_audit_event(
        db, "facility_shares_accepted", org_id=engagement["org_id"], actor_user_id=user.id, actor_role=user.role,
        target_type="engagement", target_id=str(engagement["id"]),
        request_id=getattr(request.state, "request_id", None),
        ip_address=request.client.host if request.client else None, user_agent=request.headers.get("user-agent"),
        metadata={"approach": approach, "facilities": len(record["shares"])})  # ids and counts only, never a share
    return {**consolidation_basis.list_view(approach, settings, basis),
            "carried": consolidation_basis.carried_shares(approach, settings.get("facilities"), basis),
            "facilities": settings.get("facilities") or [],
            "accepted_list": settings.get(facility_list.ACCEPTED_KEY),
            "recalculation": settings.get("recalculation") or {},  # its inputs by facility follow the list
            # the engagement this leaves: the page's next save of the box is made from it (``facility_list.merge_save``)
            "facilities_rev": facility_list.rev_of(row.get("settings")), "updated_at": row["updated_at"].isoformat()}


@router.post("/engagements/{engagement_id}/methodology-review/facility-shares/accept", response_model=dict[str, Any])
async def accept_facility_shares(
    request: Request,
    body: FacilityAcceptBody | None = None,
    user: CurrentUser = Depends(s1_writer),
    engagement: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    """The one Accept of the facility list in the Organizational boundary box. ``body.facilities`` is the list the page
    shows; it is refused when the stored one is not the same. While the company's list (read from its documents) waits, it
    takes over ``settings.facilities`` as the reviewer left it (PRO-121); then the list and its shares are recorded as they
    stand under the accepted approach (``settings.facilityShares``, PRO-20). Audited."""

    with _busy():
        locked = await engagement_service.lock_engagement(db, str(engagement["id"])) or engagement
    return await _accept_list(db, request, user, engagement, locked, body, stamp(_now()))


@router.post("/engagements/{engagement_id}/methodology-review/{field_id}/edit", response_model=dict[str, Any])
async def edit_field(
    field_id: str,
    body: EditBody,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    engagement: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    return await _act("edit", field_id, request, user, engagement, db, value=body.value)


@router.post("/engagements/{engagement_id}/methodology-review/{field_id}/reject", response_model=dict[str, Any])
async def reject_field(
    field_id: str,
    body: RejectBody,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    engagement: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    return await _act("reject", field_id, request, user, engagement, db, reason=body.reason)


@router.post("/engagements/{engagement_id}/methodology-review/{field_id}/revert", response_model=dict[str, Any])
async def revert_field(
    field_id: str,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    engagement: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    return await _act("revert", field_id, request, user, engagement, db)


@router.post("/engagements/{engagement_id}/methodology-review/{field_id}/resolve", response_model=dict[str, Any])
async def resolve_field(
    field_id: str,
    request: Request,
    body: ResolveBody | None = None,
    user: CurrentUser = Depends(s1_writer),
    engagement: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    """Resolve the issue (the red box) of an emission factor or GWP row, with an optional note. It stores
    ``{code, fingerprint, by, at, note}`` for every open issue of the row, in the field's history and (the latest of each
    code) on the record, and writes one audit event. Nothing else changes: the
    decision, the value and every number stay as they are, and the calculation never reads it. The row is then still
    to be accepted. The issue opens again when what it compares changes. 409 when the row has no open issue."""

    with _busy():
        field, record = await _locked(db, engagement, field_id, user)
    facts, stored = await _facts(db, engagement), await _all_records(db, engagement)
    with _rules():
        updated = issues.resolve(field_id, record, str(field["label"]), facts, actor_of(user), _now(),
                                 body.note if body else None, stored)
    saved = await _save(db, engagement, field_id, updated, user)
    await _audit(db, request, user, engagement, field_id, issues.RESOLVE_ACTION, rules.status_of(saved))
    return _with_issue(_public(saved), saved, facts, {**stored, field_id: saved})


def _box_or_404(box: str) -> str:
    if box not in rules.BOX_LABELS:
        raise HTTPException(status_code=404, detail=box_rules.not_found_detail())
    return box


async def _all_records(db: AsyncSession, engagement: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {row["item_key"]: row["payload"] for row in await workpaper_item_service.list_items(db, engagement["id"], KIND)}


@contextmanager
def _busy() -> Iterator[None]:
    """A deadlock, serialization failure or lock timeout on a Methodology write: 409 ``busy_try_again``, never a 500."""

    try:
        yield
    except DBAPIError as exc:
        if box_rules.is_busy(exc):
            raise HTTPException(status_code=409, detail=box_rules.busy_detail()) from None
        raise


async def _locked_box(db: AsyncSession, engagement: dict[str, Any], box: str) -> dict[str, dict[str, Any]]:
    """Every Methodology record of the engagement, with the box's stored records read under a row lock (fixed fields,
    then rows: ``box_rules.lock_order``). A record that appeared between the two reads is locked as well, so nothing
    the plan is made from or saves over is unlocked."""

    stored = await _all_records(db, engagement)
    held: dict[str, dict[str, Any]] = {}
    for _ in range(3):
        wanted = [i for i in box_rules.field_ids_of(box, stored) if i in stored and i not in held]
        if not wanted:
            break
        held.update(await box_rules.lock_records(db, engagement["id"], wanted))
        stored = {**await _all_records(db, engagement), **held}
    return {**stored, **held}


@router.post("/engagements/{engagement_id}/methodology-review/boxes/{box}/accept", response_model=dict[str, Any])
async def accept_box(
    box: str,
    request: Request,
    body: FacilityAcceptBody | None = None,
    user: CurrentUser = Depends(s1_writer),
    engagement: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    """"Accept" on a whole box, the only Accept of a Methodology line: every field of the box that is pending (or edited)
    and has something to accept, in one transaction.

    Each field's history event says ``box``. Fields that cannot be accepted (not shown, already decided, nothing to
    accept, a value that no longer fits) are listed in ``skipped`` with a code and a sentence; they never stop the
    others. 409 (with the same
    ``skipped``) when nothing could be accepted, and 409 ``box_has_open_issues`` (with the ``lines`` that have one) while any
    line of the box has an open issue; nothing is accepted then. One audit event ``methodology_box_accepted`` with the box, the count
    and the field ids (never a value).

    The Organizational boundary box also holds the facility list: sent with the list the page shows (``facilities``), the
    Accept covers the list too while it waits, at the same moment. A list that is refused leaves the fields accepted and
    is said in ``list_refused``; with nothing else to accept, its refusal is the answer."""

    _box_or_404(box)
    now, actor = _now(), actor_of(user)
    with_list = box == "boundary" and body is not None and body.facilities is not None
    with _busy():
        if with_list:  # before any row, as the list's own Accept does
            engagement = await engagement_service.lock_engagement(db, str(engagement["id"])) or engagement
        stored = await _locked_box(db, engagement, box)
        facts = await _facts(db, engagement)
        blocking = box_rules.open_issue_lines(box, stored, facts)
        if blocking:  # a line with an open issue stops the whole box (Claire, 9 Dec)
            raise HTTPException(status_code=409, detail=box_rules.box_issue_detail(box, blocking))
        accepted, skipped = box_rules.plan_accept(box, stored, actor, now, rules.period_end_year(engagement))
        list_waits = with_list and (await _list_state(db, user, engagement, stored))[0] != "accepted"
        if not accepted and not list_waits:
            hidden = not rules.box_shown(box, stored)
            label = rules.BOX_LABELS[box]
            raise HTTPException(status_code=409, detail={
                "code": "box_hidden" if hidden else "nothing_to_accept",
                "message": f"Nothing in '{label}' is waiting to be accepted.", "box": box, "skipped": skipped})
        for field_id, record in accepted:  # one transaction: a failure here rolls every one of them back
            await _save(db, engagement, field_id, record, user)
    shares, list_refused = None, None
    if list_waits:
        try:
            shares = await _accept_list(db, request, user, engagement, engagement, body, stamp(now))
        except HTTPException as exc:
            if not accepted:
                raise
            list_refused = exc.detail["message"] if isinstance(exc.detail, dict) else str(exc.detail)
    if accepted or shares:
        await write_audit_event(
            db,
            "methodology_box_accepted",
            org_id=engagement["org_id"],
            actor_user_id=user.id,
            actor_role=user.role,
            target_type="engagement",
            target_id=str(engagement["id"]),
            request_id=getattr(request.state, "request_id", None),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            # ids and a count only: never a value, quote or reason. ``at`` is the time written on every field event.
            metadata={"box": box, "count": len(accepted) + bool(shares), "field_ids": [i for i, _ in accepted], "at": stamp(now)},
        )
    saved = {i: r for i, r in accepted}
    return {"box": box, "label": rules.BOX_LABELS[box], "accepted": list(saved), "skipped": skipped,
            "facility_shares": shares, "list_refused": list_refused,
            "fields": [_with_issue(_public(r), r, facts, {**stored, **saved}) for r in saved.values()]}


async def _list_state(db: AsyncSession, user: CurrentUser, engagement: dict[str, Any],
                      stored: dict[str, dict[str, Any]]) -> tuple[str, str | None]:
    """The facility list as the box shows it: ``accepted``, ``pending`` (a company list or an edit waits) or ``none``
    (no facility), and when the Accept in force was made."""

    settings = engagement.get("settings") or {}
    suggestion = await _suggested_facilities(db, engagement, await _loaded(db, engagement, user), stored)
    if facility_list.state_of(suggestion, settings) == "pending":
        return "pending", None
    if not settings.get("facilities"):
        return "none", None
    view = await _facility_shares(db, engagement, stored, suggestion)
    return ("accepted", str(view["accepted_at"])) if view["state"] == "accepted" else ("pending", None)


class UndoBody(_Body):
    version: str


@router.post("/engagements/{engagement_id}/methodology-review/boxes/{box}/undo-accept", response_model=dict[str, Any])
async def undo_accept_box(
    box: str,
    body: UndoBody,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    engagement: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    """"Undo accept" on a whole box (PRO-159): every field of its latest Accept goes back to what it was just before it,
    values kept, and with it the facility list's Accept when that was part of it. ``version`` is the box's as the page
    read it: 409 ``busy_try_again`` when somebody changed the box since. 409 ``not_accepted`` when nothing is accepted.
    One audit event ``methodology_box_accept_undone``."""

    _box_or_404(box)
    now = _now()
    with _busy():
        if box == "boundary":
            engagement = await engagement_service.lock_engagement(db, str(engagement["id"])) or engagement
        stored = await _locked_box(db, engagement, box)
        settings = dict(engagement.get("settings") or {})
        if body.version != box_rules.version(box, stored, settings):
            raise HTTPException(status_code=409, detail=box_rules.busy_detail())
        list_at = (await _list_state(db, user, engagement, stored))[1] if box == "boundary" else None
        undone, undo_list = box_rules.plan_undo(box, stored, list_at)
        if not undone and not undo_list:
            raise HTTPException(status_code=409, detail={
                "code": "not_accepted", "message": f"Nothing in '{rules.BOX_LABELS[box]}' is accepted.", "box": box})
        for field_id, record in undone:  # one transaction
            await _save(db, engagement, field_id, record, user)
        if undo_list:
            record = settings.pop(consolidation_basis.ACCEPTED_KEY)
            settings = facility_undo.restore(settings, record.get("changed"))
            before = record.get("previous")
            if before:
                settings[consolidation_basis.ACCEPTED_KEY] = before
            await engagement_service.update_engagement(db, engagement["id"], {"settings": settings})
    await write_audit_event(
        db,
        box_rules.BOX_UNDONE_EVENT,
        org_id=engagement["org_id"],
        actor_user_id=user.id,
        actor_role=user.role,
        target_type="engagement",
        target_id=str(engagement["id"]),
        request_id=getattr(request.state, "request_id", None),
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
        metadata={"box": box, "count": len(undone) + undo_list, "field_ids": [i for i, _ in undone], "at": stamp(now)},
    )
    return {"box": box, "label": rules.BOX_LABELS[box], "undone": [i for i, _ in undone]}


@router.get("/engagements/{engagement_id}/methodology-review/boxes/{box}/history", response_model=dict[str, Any])
async def box_history(
    engagement_id: str,
    box: str,
    limit: int = Query(box_rules.DEFAULT_HISTORY_LIMIT, ge=1, le=box_rules.MAX_HISTORY_LIMIT),
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    """The box's edit log: every event of every field in the box (each field keeps its newest 50) and the box's own
    events (a whole-box Accept), newest first. Each entry says what changed in plain words, by whom and when."""

    engagement = await _visible(db, engagement_id, user)
    _box_or_404(box)
    stored = await _all_records(db, engagement)
    entries = await box_rules.box_events(db, engagement, box, limit)
    return {"box": box, "label": rules.BOX_LABELS[box], "items": box_rules.merge_history(box, stored, entries, limit)}


@router.delete("/engagements/{engagement_id}/methodology-review/{field_id}", response_model=dict[str, Any])
async def remove_row(
    field_id: str,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    engagement: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    field, record = await _locked(db, engagement, field_id, user)
    with _rules():
        removed = rules.remove(record, field, actor_of(user), _now())
    saved = await _save(db, engagement, field_id, removed, user)
    await _audit(db, request, user, engagement, field_id, "remove_row", None)
    return {**_public(saved), "removed": True}


@router.get("/engagements/{engagement_id}/methodology-review/documents/{document_id}/locations",
            response_model=dict[str, Any])
async def document_locations(
    engagement_id: str,
    document_id: str,
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    """Where each methodology suggestion read from this document is printed on it, so the viewer can
    highlight it. A PDF is located from its own text layer (``quote_locator``: ``page`` and ``rects``); a workbook,
    CSV, Word, text or email file from the stored sheet and cell or line (``source_anchors``: ``anchors``). A quote
    that cannot be placed comes back ``located: false``, never placed approximately. Reads the stored suggestions
    and the stored file only."""

    engagement = await _visible(db, engagement_id, user)
    upload = documents_api.current_upload_service()
    document = next((d for d in upload.list_documents(str(engagement["id"]))
                     if str(d.get("document_id")) == document_id and can_see(d, user)), None)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    path = None
    storage_uri = str(document.get("storage_uri") or "")
    owner = document.get("org_id")
    try:
        if owner is None or upload.storage_service.is_owned_by(storage_uri, str(owner)):
            candidate = upload.storage_service.resolve_storage_uri(storage_uri)
            path = candidate if candidate.is_file() else None
    except ValueError:
        path = None
    media = served_type(path, document.get("file_name")).media_type if path is not None else None
    found: list[tuple[str, dict[str, Any]]] = [
        (row["item_key"], source)
        for row in await workpaper_item_service.list_items(db, engagement["id"], KIND)
        if not row["payload"].get("removed")
        for source in quote_locator.sources_on_document(row["payload"], document_id)]
    items = await _place_in_turn(found, path, media, document_id, document.get("mime_type"))
    return {"document_id": document_id, "items": items}


# One file is read at a time (a large workbook is large in memory), and one PDF, which PyMuPDF needs. A request waits
# for its turn here, holding no thread, and a PDF never behind a workbook.
_PDF_TURN = anyio.CapacityLimiter(1)
_FILE_TURN = anyio.CapacityLimiter(1)


async def _place_in_turn(found: list[tuple[str, dict[str, Any]]], path: Path | None, media: str | None,
                         document_id: str, mime_type: str | None) -> list[dict[str, Any]]:
    if not found:
        return []
    return await anyio.to_thread.run_sync(_placed, found, path, media, document_id, mime_type,
                                          limiter=_PDF_TURN if media == "application/pdf" else _FILE_TURN)


def _placed(found: list[tuple[str, dict[str, Any]]], path: Path | None, media: str | None, document_id: str,
            mime_type: str | None) -> list[dict[str, Any]]:
    """Each source's page and rects, or its cells, rows or lines. Blocking: a large file takes seconds."""

    source_file = (source_anchors.read_source(path, document_id, mime_type)
                   if found and path is not None and media != "application/pdf" else None)
    items: list[dict[str, Any]] = []
    for field_id, source in found:
        placed = (quote_locator.locate_on_pdf(path, source["quote"], source["page"])
                  if media == "application/pdf" and path else None)
        anchors = source_anchors.locate(source_file, source["quote"], source["reference"]) if source_file else []
        items.append({"field_id": field_id, "entry": source["entry"],
                      "page": placed.page if placed else source["page"],
                      "located": placed is not None or bool(anchors), "rects": placed.rects if placed else [],
                      "anchors": anchors,
                      "place": source_anchors.place(source_file, source["reference"])
                      if source_file and not anchors else None})
    return items


# --- Claude's suggestions ---------------------------------------------------------------------

logger = logging.getLogger(__name__)

_FAILED = {
    "refused": "Sustentra's AI declined to read these documents. Nothing was changed.",
    "incomplete": "The AI's answer was cut short, so none of it was kept. Try again.",
    "invalid": "The AI's answer could not be read, so none of it was kept. Try again.",
}


async def _replace_stale_rows(db: AsyncSession, engagement: dict[str, Any], user: _HasId,
                              wanted: list[tuple[str, Any]], read_groups: frozenset[str],
                              read_documents: frozenset[str] | None = None) -> set[str]:
    """Mark removed a row an earlier read suggested, when this read supersedes it: only rows in a group whose
    section ran, that no reviewer touched (see ``untouched_suggestion``) and that have no client follow-up
    request. ``wanted`` is (group, value) for each row this read suggests. A stale row is superseded when this read
    suggested the same thing in its group (``prefill.same_source``: the same database, set or entity, whatever
    the edition wording) or when the document it was read from is no longer among ``read_documents``. A row this
    read simply did not mention stays (a read varies in what it finds; a weaker one must not hide a source an earlier
    one found), and so does every row of a group this read returned nothing for. A group with no identity to
    compare falls back to removing all that this read does not suggest again. Returns the ids marked."""

    if not read_groups:
        return set()
    items = await workpaper_item_service.list_items(db, engagement["id"], KIND)
    # Client follow-up requests are stored under kind "ask" (api/requests.py), not under this kind: the rows they
    # were raised on are named by ``source.fieldKey`` (a request in any state counts: a reviewer touched the row).
    asked = {str(((ask["payload"].get("source") or {}).get("fieldKey")) or "").strip()
             for ask in await workpaper_item_service.list_items(db, engagement["id"], "ask")
             if (ask["payload"].get("source") or {}).get("origin") == "methodology_row"}
    candidates = []
    for row in items:
        group = rules.group_of_row(row["item_key"])
        if group is None or group not in read_groups or not rules.untouched_suggestion(row["payload"]):
            continue
        if row["item_key"] in asked:
            continue  # a request was raised on it: a reviewer touched it
        suggestion = row["payload"].get("suggestion") or {}
        mine = suggestion.get("value")
        values = [value for g, value in wanted if g == group]
        if any(prefill.same_row_value(group, mine, value) for value in values):
            continue  # suggested again as it was
        document_id = str(suggestion.get("document_id") or "")
        gone = read_documents is not None and bool(document_id) and document_id not in read_documents
        if not gone:
            if not values:
                continue  # this read found nothing in the group: keep what an earlier one found
            if prefill.has_identity(group) and not any(prefill.same_source(group, mine, value) for value in values):
                continue  # a source this read did not mention
        candidates.append(row["item_key"])
    if not candidates:
        return set()
    replaced: set[str] = set()
    # Lock, then look again: a reviewer may have decided the row since the list was read.
    for row in await workpaper_item_service.get_items(db, engagement["id"], KIND, sorted(candidates), for_update=True):
        if rules.untouched_suggestion(row["payload"]):
            await workpaper_item_service.update_payload(
                db, engagement["id"], KIND, row["item_key"], rules.replaced_by_read(row["payload"], _now()), user.id)
            replaced.add(row["item_key"])
    return replaced


async def _store(db: AsyncSession, engagement: dict[str, Any], user: _HasId,
                 verified: list[prefill.Verified], dropped: Counter[str],
                 read_groups: frozenset[str] = frozenset(),
                 read_documents: frozenset[str] | None = None) -> tuple[int, int, int]:
    """Put each verified suggestion on its field's record: (suggested, kept_reviewer_decision, replaced_rows).
    ``read_groups`` are the row groups whose section was read: rows an earlier read suggested in them that no
    reviewer touched and this read supersedes (the same source suggested again, or its document no longer read)
    are marked removed (``replaced_rows`` counts them); see ``_replace_stale_rows``.
    A field the reviewer has decided is left alone. An entity or factor source already on the
    page (suggested or decided), or already added by an earlier suggestion of this same reply, is
    not added again; a new one becomes a new row. A value the store refuses (too long for the
    record) is counted in ``dropped`` as invalid_value."""

    suggested = kept = 0
    fixed = {v.field_id: v for v in verified if v.field_id}
    # GWP: the report may name several sets. The fixed field takes one and every other is a row, whatever
    # the order of this reply: a pending suggestion keeps its set if this run still found it, and a set that
    # is already on a row never goes into the fixed field as well.
    gwp_all = [fixed.pop("gwp")] if "gwp" in fixed else []
    gwp_all += [v for v in verified if v.row_group == "gwp"]
    # A set the document only mentions inside other factors, or as the exception to its method, is information: it
    # is a row, whatever slot the reply (or the verifier) put it in, and never the fixed field.
    info_only = lambda g: use_of(g.suggestion["value"].get("applies_to")) == EMBEDDED  # noqa: E731
    gwp_items = [g for g in gwp_all if not info_only(g)]
    if gwp_all:
        fixed["gwp"] = gwp_items[0] if gwp_items else gwp_all[0]  # a record for the fixed field, so it can be locked and read
    for field_id in fixed:
        await workpaper_item_service.insert_item(
            db, org_id=engagement["org_id"], engagement_id=engagement["id"], kind=KIND, item_key=field_id,
            payload=rules.new_record(field_id), user_id=user.id)
    locked = {row["item_key"]: row["payload"] for row in await workpaper_item_service.get_items(
        db, engagement["id"], KIND, list(fixed), for_update=True)}
    stored_rows = [row for row in await workpaper_item_service.list_items(db, engagement["id"], KIND)
                   if row["item_key"].startswith("gwp:") and not row["payload"].get("removed")]
    row_values = [v for row in stored_rows for v in ((row["payload"].get("suggestion") or {}).get("value"),
                                                      (row["payload"].get("decision") or {}).get("value"))]
    same = lambda a, b: prefill.same_row_value("gwp", a, b)  # noqa: E731
    moved: list[prefill.Verified] = []  # the GWP sets that are not the fixed field's
    gwp_fixed_values: list[Any] = []
    if gwp_all:
        record = locked["gwp"]
        if rules.status_of(record) != rules.PENDING:
            # The decision's value, and the set that was suggested when it was decided: a rejected field has
            # no value, but the set it rejected must never come back as a row.
            decided = (record.get("decision") or {}).get("value")
            suggested_then = (record.get("suggestion") or {}).get("value")
            gwp_fixed_values += [decided, suggested_then]
            held = lambda g: same(decided, g.suggestion["value"]) or same(suggested_then, g.suggestion["value"])  # noqa: E731
            if any(held(g) for g in gwp_items):
                kept += 1
            moved = [prefill.Verified(None, "gwp", g.suggestion) for g in gwp_all if not held(g)]
            fixed.pop("gwp")
        else:
            current = (record.get("suggestion") or {}).get("value")
            chosen = next((g for g in gwp_items if current and same(current, g.suggestion["value"])), None) or next(
                (g for g in gwp_items if not any(same(v, g.suggestion["value"]) for v in row_values)), None)
            if chosen is None:
                fixed.pop("gwp")
                stale = (record.get("suggestion") or {}).get("value")
                if isinstance(stale, dict) and use_of(stale.get("applies_to")) == EMBEDDED:
                    # An earlier read put an information-only set in the fixed field: with no default found now,
                    # the field is empty again (the set stays as a row below).
                    await workpaper_item_service.update_payload(
                        db, engagement["id"], KIND, "gwp", {k: v for k, v in record.items() if k != "suggestion"}, user.id)
            else:
                fixed["gwp"] = chosen
                gwp_fixed_values.append(chosen.suggestion["value"])
            moved = [prefill.Verified(None, "gwp", g.suggestion) for g in gwp_all if g is not chosen]
    for field_id, item in fixed.items():
        if rules.status_of(locked[field_id]) != rules.PENDING:
            kept += 1
            continue
        try:
            saved = await rules.save_suggestion(db, org_id=engagement["org_id"], engagement_id=engagement["id"],
                                                field_id=field_id, suggestion=item.suggestion, user_id=user.id)
        except MethodologyInvalid:
            dropped["invalid_value"] += 1
            continue
        suggested += 1 if saved is not None else 0
    row_items = [*(v for v in verified if v.row_group and v.row_group != "gwp"), *moved]
    replaced = await _replace_stale_rows(
        db, engagement, user, [(str(i.row_group), i.suggestion["value"]) for i in row_items], read_groups,
        read_documents)
    existing = [row for row in await workpaper_item_service.list_items(db, engagement["id"], KIND)
                if rules.row_field(row["item_key"]) is not None and not row["payload"].get("removed")]
    for item in row_items:
        group = str(item.row_group)
        value = item.suggestion["value"]
        if group == "gwp" and any(prefill.same_row_value(group, mine, value) for mine in gwp_fixed_values):
            continue  # the fixed GWP field already holds this set
        if any(row["item_key"].startswith(rules.ROW_GROUPS[group][0] + ":") and any(
                prefill.same_row_value(group, mine, value)
                for mine in ((row["payload"].get("suggestion") or {}).get("value"),
                             (row["payload"].get("decision") or {}).get("value"))) for row in existing):
            continue
        field_id = rules.new_row_id(group)
        field = rules.row_field(field_id)
        assert field is not None
        try:  # a row Claude found: user_added stays false, so only a reviewer-made row can be removed
            record = rules.with_suggestion(rules.new_record(field_id), field, item.suggestion)
            if workpaper_item_service.payload_size(record) > MAX_PAYLOAD_BYTES:
                raise MethodologyInvalid("too long")
        except MethodologyInvalid:
            dropped["invalid_value"] += 1
            continue
        row = await workpaper_item_service.insert_item(
            db, org_id=engagement["org_id"], engagement_id=engagement["id"], kind=KIND, item_key=field_id,
            payload=record, user_id=user.id)
        if row is not None:  # None: the random id collided; not expected
            existing.append({"item_key": field_id, "payload": record})  # so a repeat in this reply is skipped
            suggested += 1
    return suggested, kept, len(replaced)


@dataclass(frozen=True)
class _RequestInfo:
    """What an audit event records of the request that asked for a read: kept, because the read itself runs after
    the request has answered (on the background reader)."""

    request_id: str | None
    ip_address: str | None
    user_agent: str | None


def _request_info(request: Request | _RequestInfo | None) -> _RequestInfo | None:
    if request is None or isinstance(request, _RequestInfo):
        return request
    return _RequestInfo(getattr(request.state, "request_id", None), request.client.host if request.client else None,
                        request.headers.get("user-agent"))


async def _audit_prefill(db: AsyncSession, request: Request | _RequestInfo | None, user: CurrentUser | _Caller,
                         engagement: dict[str, Any], metadata: dict[str, Any]) -> None:
    info = _request_info(request)
    if info is None:  # the automatic read: no request, no person; the event names its actor
        metadata = {**metadata, "actor": AUTOMATIC_ACTOR, "automatic": True}
    await write_audit_event(
        db, "methodology_prefill", org_id=engagement["org_id"], actor_user_id=user.id, actor_role=user.role,
        target_type="engagement", target_id=str(engagement["id"]),
        request_id=info.request_id if info else None, ip_address=info.ip_address if info else None,
        user_agent=info.user_agent if info else None,
        metadata=metadata)  # counts and cost only


@asynccontextmanager
async def _short_transaction(sessions: async_sessionmaker[AsyncSession], org_id: Any) -> AsyncIterator[AsyncSession]:
    """Its own short transaction in the organization's RLS scope, committed on exit."""

    async with sessions() as session, session.begin():
        await set_tenant(session, org_id)
        yield session


# Engagements with a prefill running in this process: a double click answers 409 instead of a second
# billed call. Across processes the claim below (``_claim``, in the database) does the same.
_RUNNING: set[str] = set()
_BUSY = "Suggestions are already being prepared for this engagement. Try again in a minute."
# A read renews its claim every HEARTBEAT_SECONDS; a claim not renewed for CLAIM_TTL_SECONDS belongs to a
# process that stopped, and is free (so is the "reading" marker it left: it reads as interrupted).
HEARTBEAT_SECONDS = 15.0
CLAIM_TTL_SECONDS = 60
# The automatic read finding the engagement busy waits for the current read to end (looking every
# BUSY_POLL_SECONDS, at most BUSY_WAIT_SECONDS) and tries once more.
BUSY_POLL_SECONDS = 2.0
BUSY_WAIT_SECONDS = 300.0
INTERRUPTED = "Reading was interrupted. Try again."

_CLAIM = text("""
    UPDATE workpaper_items
       SET payload = jsonb_set(payload, '{claim}', jsonb_build_object('by', CAST(:by AS text), 'at', to_jsonb(now()))),
           updated_at = now()
     WHERE engagement_id = :eid AND kind = :kind AND item_key = :key
       AND (payload->'claim' IS NULL OR jsonb_typeof(payload->'claim') = 'null'
            OR (payload->'claim'->>'at')::timestamptz < now() - make_interval(secs => :ttl))
 RETURNING 1""")
_BEAT = text("""
    UPDATE workpaper_items SET payload = jsonb_set(payload, '{claim,at}', to_jsonb(now()))
     WHERE engagement_id = :eid AND kind = :kind AND item_key = :key AND payload->'claim'->>'by' = :by""")
_RELEASE = text("""
    UPDATE workpaper_items SET payload = payload - 'claim'
     WHERE engagement_id = :eid AND kind = :kind AND item_key = :key AND payload->'claim'->>'by' = :by""")
_OWNED = text("""
    SELECT EXISTS (SELECT 1 FROM workpaper_items
     WHERE engagement_id = :eid AND kind = :kind AND item_key = :key AND payload->'claim'->>'by' = :by)""")
_FREE = text("""
    SELECT NOT EXISTS (SELECT 1 FROM workpaper_items
     WHERE engagement_id = :eid AND kind = :kind AND item_key = :key AND payload->'claim' IS NOT NULL
       AND jsonb_typeof(payload->'claim') <> 'null'
       AND (payload->'claim'->>'at')::timestamptz >= now() - make_interval(secs => :ttl))""")


def _claim_params(engagement: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {"eid": engagement["id"], "kind": KIND, "key": rules.META_KEY, **extra}


async def _claim(sessions: async_sessionmaker[AsyncSession], engagement: dict[str, Any], token: str) -> bool:
    """Take the engagement's read claim (compare-and-set on the page-state item, committed at once, so
    every process sees it): true when it was free or expired. Only one caller can hold it."""

    async with _short_transaction(sessions, engagement["org_id"]) as db:
        await workpaper_item_service.insert_item(
            db, org_id=engagement["org_id"], engagement_id=engagement["id"], kind=KIND, item_key=rules.META_KEY,
            payload=rules.new_meta(), user_id=None)
        got = (await db.execute(_CLAIM, _claim_params(engagement, by=token, ttl=CLAIM_TTL_SECONDS))).first()
    return got is not None


async def _claim_free(sessions: async_sessionmaker[AsyncSession], engagement: dict[str, Any]) -> bool:
    async with _short_transaction(sessions, engagement["org_id"]) as db:
        return bool((await db.execute(_FREE, _claim_params(engagement, ttl=CLAIM_TTL_SECONDS))).scalar())


async def _heartbeat(sessions: async_sessionmaker[AsyncSession], engagement: dict[str, Any], token: str) -> None:
    while True:
        await asyncio.sleep(HEARTBEAT_SECONDS)
        try:
            async with _short_transaction(sessions, engagement["org_id"]) as db:
                await db.execute(_BEAT, _claim_params(engagement, by=token))
        except Exception as exc:  # the read goes on; the claim just may expire
            logger.error("methodology prefill: heartbeat failed (%s)", type(exc).__name__)


@asynccontextmanager
async def _claimed(sessions: async_sessionmaker[AsyncSession], engagement: dict[str, Any],
                   token: str | None = None) -> AsyncIterator[str]:
    """One read of the engagement at a time, in this process (``_RUNNING``) and across processes (the claim,
    renewed while the read lasts, released at the end). Another read in flight: ``_Declined("busy")``. With
    ``token``, the claim was already taken (and the engagement put in ``_RUNNING``) by the request that started the
    read: it is held, renewed and released here, until the read finishes."""

    key = str(engagement["id"])
    if token is None:
        if key in _RUNNING:
            raise _Declined("busy", _BUSY)
        _RUNNING.add(key)
    try:
        if token is None:
            token = uuid.uuid4().hex
            if not await _claim(sessions, engagement, token):
                raise _Declined("busy", _BUSY)
        beat = asyncio.ensure_future(_heartbeat(sessions, engagement, token))
        try:
            yield token
        finally:
            beat.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await beat
            try:
                async with _short_transaction(sessions, engagement["org_id"]) as db:
                    await db.execute(_RELEASE, _claim_params(engagement, by=token))
            except Exception as exc:  # it expires on its own
                logger.error("methodology prefill: claim not released (%s)", type(exc).__name__)
    finally:
        _RUNNING.discard(key)


_NOT_SAVED = ("Sustentra's AI answered, but its suggestions could not be saved, so none were kept. "
              "The call was recorded. Try again.")


@router.post("/engagements/{engagement_id}/methodology-review/prefill", response_model=dict[str, Any])
async def prefill_methodology(
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    engagement: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
    sessions: async_sessionmaker[AsyncSession] = Depends(get_sessionmaker_dependency),
) -> Any:
    """Ask Sustentra's AI to propose values from the client's summary documents. Starts the read, or joins the one
    running, and answers at once (MVP-237): the read runs on the background reader the automatic read uses
    (``services/auto_read.py``), never inside this request, so a long set of reports cannot time the request out
    and a closed browser cannot stop a read that is paying for calls.

    In the request: the reuse check (nothing changed since the last read: answered at once, no call), then the gate
    (the organization's advisory lock is only tried; the switch, the client, this month's spend against the limit
    and the documents), each refusal a 409 with a sentence as before. Then the engagement's read claim is taken
    (``_claim``) and the page's marker says "reading". The answer is ``{state: "started", auto_read}``; a read
    already running is joined: ``{state: "joined", auto_read}``. The page polls the marker (GET .../auto-read, the
    same one the automatic read shows): it ends ``done`` (with what was read, and any document read in part) or
    ``failed`` with its sentence.

    On the reader: the claim is held, and renewed, until the read finishes, then released. Every call is written to
    the usage ledger as it comes back, and the limit is checked again before every part (``run_chunks``). A read
    that crashes releases its claim (or, when the process stops, the claim expires after CLAIM_TTL_SECONDS and the
    marker reads as interrupted), so it can be started again.
    """

    settings = get_settings()
    key = str(engagement["id"])
    if key in _RUNNING or not await _claim_free(sessions, engagement):
        return await _joined(db, engagement)
    plan = await _plan_prefill(request, user, engagement, db, settings)
    if isinstance(plan, dict):  # nothing changed since the last read: answered now
        return plan
    if key in _RUNNING:  # another click got here first
        return await _joined(db, engagement)
    token = uuid.uuid4().hex
    _RUNNING.add(key)
    names = [str(c.get("file_name") or "") for c in plan.candidates]
    try:
        if not await _claim(sessions, engagement, token):
            _RUNNING.discard(key)
            return await _joined(db, engagement)
        await _mark_auto_read(sessions, user, engagement, "reading", names)
        info = _request_info(request)

        async def job(job_sessions: async_sessionmaker[AsyncSession]) -> None:
            await _requested_read(job_sessions, info, user, engagement, plan, names, token)

        _start_background(job)
    except Exception as exc:  # the read did not start: free the engagement so it can be asked again
        logger.error("methodology prefill: not started (%s)", type(exc).__name__)
        with contextlib.suppress(Exception):
            async with _short_transaction(sessions, engagement["org_id"]) as release:
                await release.execute(_RELEASE, _claim_params(engagement, by=token))
        _RUNNING.discard(key)
        with contextlib.suppress(Exception):
            await _mark_auto_read(sessions, user, engagement, "failed", names, _NOT_STARTED)
        raise HTTPException(status_code=503, detail=_NOT_STARTED) from exc
    return {"state": "started", "auto_read": {"state": "reading", "file_names": names, "reason": None}}


_NOT_STARTED = "Sustentra's AI could not start reading the documents. Try again."


def _start_background(job: Any) -> None:
    """Run ``job(sessions)`` on the background reader (``auto_read``'s loop and its own database pool). Tests replace
    this to run the job where they can wait for it."""

    from backend.app.services import auto_read

    auto_read.default_reader().submit(job)


async def _joined(db: AsyncSession, engagement: dict[str, Any]) -> dict[str, Any]:
    """The read already running for the engagement, as the page shows it: ``{state: "joined", auto_read}``."""

    found = await workpaper_item_service.get_items(db, engagement["id"], KIND, [rules.META_KEY])
    payload = found[0]["payload"] if found else {}
    view = auto_read_view(payload.get("auto_read"), payload.get("claim"))
    return {"state": "joined", "auto_read": view or {"state": "reading", "file_names": [], "reason": None}}


async def _requested_read(sessions: async_sessionmaker[AsyncSession], info: _RequestInfo | None, user: CurrentUser,
                          engagement: dict[str, Any], plan: "_Plan", names: list[str], token: str) -> None:
    """The read a reviewer asked for, on the background reader: holds the claim the request took until it ends,
    then leaves the marker ``done`` (with what was read) or ``failed`` (with the sentence the request used to
    answer, and its status). Never raises."""

    try:
        async with _claimed(sessions, engagement, token=token):
            with scoped(S1Scope.tenant(engagement["org_id"])):
                try:
                    result = await _run_prefill(info, user, engagement, sessions, plan, token)
                except _ReadFailed as exc:
                    await _mark_auto_read(sessions, user, engagement, "failed", names, exc.detail, status=exc.status)
                    return
                except HTTPException as exc:
                    await _mark_auto_read(sessions, user, engagement, "failed", names, str(exc.detail),
                                          status=exc.status_code)
                    return
                except Exception as exc:  # never raises into the reader; the type only is logged
                    logger.error("methodology prefill: read failed (%s)", type(exc).__name__)
                    await _mark_auto_read(sessions, user, engagement, "failed", names, INTERRUPTED, status=500)
                    return
                await _mark_auto_read(sessions, user, engagement, "done", names, extra=_done_extra(result))
    except Exception as exc:  # the marker or the claim could not be written: the claim expires on its own
        logger.error("methodology prefill: background read not recorded (%s)", type(exc).__name__)


def _done_extra(result: dict[str, Any]) -> dict[str, Any]:
    """What a finished read leaves on the page's marker: the counts, the documents read, and each document read in
    part with its sentence (``not_read``), so the page can say so after it polled the read to its end."""

    documents = result.get("documents_read") or []
    return {"not_read": [d for d in documents if d.get("not_read")],
            "result": {**{k: result.get(k) for k in ("suggested", "dropped", "kept_reviewer_decision", "documents_read",
                                                      "failed_sections", "reused", "read_at")
                          if k in result},
                       "dropped_detail": list(result.get("dropped_detail") or [])[:100]}}


async def _reuse_last_read(request: Request | None, user: CurrentUser | _Caller, engagement: dict[str, Any],
                           db: AsyncSession, candidates: list[dict[str, Any]], fingerprint: str | None
                           ) -> dict[str, Any] | None:
    """The answer for a click when nothing the last successful read depended on has changed: no AI call,
    no usage row, one audit event (no document content). None when there is no such read."""

    if fingerprint is None:
        return None
    found = await workpaper_item_service.get_items(db, engagement["id"], KIND, [rules.META_KEY])
    meta = found[0]["payload"] if found else {}
    if meta.get("prefill_fingerprint") != fingerprint or not meta.get("prefill_ran_at"):
        return None
    metadata: dict[str, Any] = {"read_at": meta["prefill_ran_at"], "documents": len(candidates)}
    if request is None:
        metadata = {**metadata, "actor": AUTOMATIC_ACTOR, "automatic": True}
    await write_audit_event(
        db, "methodology_prefill_reused", org_id=engagement["org_id"], actor_user_id=user.id, actor_role=user.role,
        target_type="engagement", target_id=str(engagement["id"]),
        request_id=getattr(request.state, "request_id", None) if request else None,
        ip_address=(request.client.host if request.client else None) if request else None,
        user_agent=request.headers.get("user-agent") if request else None, metadata=metadata)
    await db.commit()
    read = [{"document_id": str(d["document_id"]), "file_name": str(d.get("file_name") or ""), "truncated": False}
            for d in candidates]
    return {"reused": True, "read_at": meta["prefill_ran_at"], "suggested": 0, "dropped": {}, "dropped_detail": [],
            "kept_reviewer_decision": 0, "documents_read": read, "failed_sections": []}


def _document_read(document: prefill.PrefillDocument, not_read: str | None,
                   reason: str = dp.LIMIT_REASON) -> dict[str, Any]:
    """One document of the read: ``truncated`` (and the "Read in part" sentence) when the monthly limit stopped the
    read before its end, so a partly read document is never shown as read."""

    out: dict[str, Any] = {"document_id": document.document_id, "file_name": document.file_name,
                           "truncated": bool(not_read)}
    if not_read:
        out["not_read"] = not_read
        out["note"] = dp.read_in_part(not_read, reason).split(": ", 1)[1]
    return out


@dataclass(frozen=True)
class _Plan:
    """What the gate decided, for the read that follows it (in the request, or on the background reader)."""

    candidates: list[dict[str, Any]]
    fingerprint: str | None
    spent: int
    client: LlmClient
    storage: Any
    settings: Settings


class _ReadFailed(Exception):
    """The read was made but ended without saved suggestions: the status and sentence the request answers with."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status, self.detail = status, detail


async def _plan_prefill(request: Request | None, user: CurrentUser | _Caller, engagement: dict[str, Any],
                        db: AsyncSession, settings: Settings) -> dict[str, Any] | _Plan:
    """The reuse check and the gate, in ``db``'s transaction, committed before the slow part. The reused answer
    (nothing changed since the last read), or the plan for the read. A refusal raises ``_Declined``."""

    org_id = engagement["org_id"]
    candidates = await _candidates(db, engagement, user)
    storage = documents_api.current_upload_service().storage_service
    fingerprint: str | None = None
    if settings.ai_suggestions_enabled and candidates:
        # Hashing reads the files' bytes only (or uses the stored hash): no parsing, no AI call.
        fingerprint = await asyncio.to_thread(
            prefill.read_fingerprint, candidates, storage=storage, provider=settings.ai_provider,
            model=settings.ai_model)
        reused = await _reuse_last_read(request, user, engagement, db, candidates, fingerprint)
        if reused is not None:
            return reused
    if not await ai_usage.try_lock_org(db, org_id):
        raise _Declined("busy", _BUSY)
    spent = await ai_usage.month_spend_microusd(db, org_id)
    code, reason = _gate(settings, spent, candidates)
    if code is not None:
        raise _Declined(code, str(reason))
    client = new_client(settings)
    assert client is not None
    await db.commit()  # releases the connection and the lock before the slow part
    return _Plan(candidates, fingerprint, spent, client, storage, settings)


class _LoopLedger:
    """The usage ledger as the read's worker threads use it: each call runs on the read's event loop in its own short
    transaction (``_short_transaction``), and the thread waits for it. So every call is recorded the moment it comes
    back, and the spend before each part is this month's as the database has it (AI and scans)."""

    def __init__(self, sessions: async_sessionmaker[AsyncSession], loop: asyncio.AbstractEventLoop, org_id: Any,
                 engagement_id: Any, user_id: Any, provider: str) -> None:
        self._sessions, self._loop = sessions, loop
        self._org_id, self._engagement_id, self._user_id, self._provider = org_id, engagement_id, user_id, provider

    def _wait(self, coro: Any) -> Any:
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout=120)

    def month_spend_microusd(self) -> int:
        async def spend() -> int:
            async with _short_transaction(self._sessions, self._org_id) as db:
                return await ai_usage.month_spend_microusd(db, self._org_id)

        return int(self._wait(spend()))

    def owns(self, engagement: dict[str, Any], token: str) -> bool:
        """Whether this read still holds the engagement's claim (a stalled heartbeat lets it expire and be taken)."""

        async def owned() -> bool:
            async with _short_transaction(self._sessions, self._org_id) as db:
                return bool((await db.execute(_OWNED, _claim_params(engagement, by=token))).scalar())

        return bool(self._wait(owned()))

    def record(self, reply: StructuredReply[Any], document_id: str | None) -> None:
        async def write() -> None:
            async with _short_transaction(self._sessions, self._org_id) as db:
                await ai_usage.record(db, org_id=self._org_id, engagement_id=self._engagement_id,
                                      feature=prefill.FEATURE, provider=self._provider, reply=reply,
                                      user_id=self._user_id, document_id=document_id)

        self._wait(write())


SHUTTING_DOWN = "the service restarted while Sustentra's AI was reading"
CLAIM_LOST = "another read of this engagement took over"


async def _run_prefill(info: _RequestInfo | None, user: CurrentUser | _Caller, engagement: dict[str, Any],
                       sessions: async_sessionmaker[AsyncSession], plan: _Plan,
                       token: str | None = None) -> dict[str, Any]:
    """Read the documents part by part and store what holds up. No transaction is held while documents are parsed
    or Sustentra's AI answers. Raises ``_ReadFailed`` (a call made, nothing saved), ``HTTPException`` (nothing
    read, or every call failed) or ``_Declined`` (the limit stopped the read before its first part)."""

    org_id = engagement["org_id"]
    client, settings, fingerprint = plan.client, plan.settings, plan.fingerprint
    documents = await asyncio.to_thread(
        prefill.read_documents, plan.candidates, storage=plan.storage, parser=ParserService())
    if not any(d.lines for d in documents):
        raise HTTPException(status_code=409, detail="The company's summary documents could not be read. "
                                                    "Upload a readable copy of the report or methodology document.")
    started = time.monotonic()
    ledger = _LoopLedger(sessions, asyncio.get_running_loop(), org_id, engagement["id"], user.id, client.provider)
    from backend.app.services import auto_read

    def stop() -> str | None:
        """Before every part: the service shutting down, or the claim gone to another read, stops the read there."""

        if auto_read.stopping():
            return SHUTTING_DOWN
        if token is not None and not ledger.owns(engagement, token):
            return CLAIM_LOST
        return None

    # Every part of every document; each call recorded as it comes back, the limit and the claim checked before each
    # part.
    whole = await asyncio.to_thread(prefill.run_chunks, client, documents, spent_microusd=plan.spent,
                                    cap_usd=settings.ai_monthly_cap_usd, ledger=ledger, stop=stop)
    results = whole.results
    if not results and whole.not_read and whole.reason != dp.LIMIT_REASON:
        raise HTTPException(status_code=503, detail=f"Sustentra's AI did not read the documents: {whole.reason}. Try again.")
    if not results and whole.not_read:  # the next part's cost would pass the limit: nothing was sent
        raise _Declined("cap_reached", CAP_WOULD_BE_PASSED_SENTENCE)
    for result in results:
        if result.error is not None:  # no usage to record; type, status and provider message are logged, never content
            _log_call_failure(result.error, result.part)
    reply, failed_sections = _combine(results)
    if reply is None:  # every call raised: nothing was billed
        errors = [r.error for r in results if r.error is not None]
        rejected = next((e for e in errors if _is_request_rejected(e)), None)
        if rejected is not None:
            raise HTTPException(status_code=500, detail=f"{_CONFIG[:-1]} ({_reason(rejected)}).") from rejected
        raise HTTPException(
            status_code=502, detail=f"Sustentra's AI could not be reached. Try again in a moment. ({_reason(errors[0])})"
        ) from errors[0]
    ok = reply.outcome == "ok" and reply.output is not None
    logger.info("methodology prefill: outcome=%s documents=%d cost_microusd=%s duration_ms=%d", reply.outcome,
                len(documents), reply.cost_microusd, int((time.monotonic() - started) * 1000))
    if not ok or reply.output is None:
        async with _short_transaction(sessions, org_id) as failed:
            await _audit_prefill(failed, info, user, engagement, {
                "outcome": reply.outcome, "documents": len(documents)})
        raise _ReadFailed(409, _FAILED.get(reply.outcome, _FAILED["invalid"]))
    read = [_document_read(d, whole.not_read.get(d.document_id), whole.reason) for d in documents]
    try:
        verified, dropped = prefill.verify(reply.output, documents, model=reply.model, request_id=reply.request_id,
                                           now_iso=stamp(_now()))
        for entry in dropped.detail:  # codes and locations only, never the document's words
            logger.info("methodology prefill: set aside field=%s reason=%s line=%s", entry["field"], entry["reason"],
                        entry["line"])
        async with _short_transaction(sessions, org_id) as work:
            failed_parts = {p for p, label in prefill.PART_LABELS.items() if label in {f["section"] for f in failed_sections}}
            read_groups = frozenset(g for g, part in rules.ROW_GROUP_PART.items() if part not in failed_parts)
            # Every document of the read is in scope, read whole, in part or not reached: a document the limit
            # stopped before is still the client's, so its earlier suggestions stand (they are never taken as gone).
            suggested, kept, replaced = await _store(
                work, engagement, user, verified, dropped, read_groups, frozenset(d.document_id for d in documents))
            answer = {"suggested": suggested, "dropped": dict(dropped), "dropped_detail": dropped.detail,
                      "kept_reviewer_decision": kept, "documents_read": read,
                      "failed_sections": failed_sections}
            await _update_meta(work, engagement, user, prefill_ran_at=stamp(_now()),
                               covered=[f["field_id"] for f in rules.CATALOG],
                               # a read with a failed part, or one the limit stopped, is not reusable: the next
                               # click tries again
                               fingerprint=None if failed_sections or whole.not_read else fingerprint,
                               auto_read={"state": "done", "file_names": [d.file_name for d in documents],
                                          "reason": None, "at": stamp(_now()), **_done_extra(answer)})
            await _audit_prefill(work, info, user, engagement, {
                "outcome": "ok", "documents": len(documents), "suggested": suggested,
                "dropped": sum(dropped.values()), "kept_reviewer_decision": kept, "replaced_rows": replaced,
                **({"failed_sections": [f["section"] for f in failed_sections]} if failed_sections else {}),
                **({"read_in_part": len(whole.not_read)} if whole.not_read else {})})
    except Exception as exc:  # the calls are already recorded; keep nothing and say so
        logger.error("methodology prefill: suggestions not saved (%s)", type(exc).__name__)
        try:
            async with _short_transaction(sessions, org_id) as failed:
                await _audit_prefill(failed, info, user, engagement, {
                    "outcome": "not_saved", "documents": len(documents)})
        except Exception as audit_exc:  # best effort
            logger.error("methodology prefill: audit not written (%s)", type(audit_exc).__name__)
        raise _ReadFailed(502, _NOT_SAVED) from exc
    return answer


async def _prefill(request: Request | None, user: CurrentUser | _Caller, engagement: dict[str, Any],
                   db: AsyncSession, sessions: async_sessionmaker[AsyncSession], settings: Settings,
                   token: str | None = None) -> Any:
    """The gate and the read in one go: the automatic read's path (it already runs on the background reader)."""

    plan = await _plan_prefill(request, user, engagement, db, settings)
    if isinstance(plan, dict):
        return plan
    try:
        return await _run_prefill(_request_info(request), user, engagement, sessions, plan, token)
    except _ReadFailed as exc:
        return JSONResponse(status_code=exc.status, content={"detail": exc.detail})


# --- the automatic read ---------------------------------------------------------------------------
# Started by services/auto_read.py after a summary document finishes reading and the engagement has
# had no new one for the debounce time. It is the button's own code path (``_prefill``) with Sustentra's
# AI as the caller: the same busy lock, the same switch, client and monthly cap check (``_gate``), the
# same usage ledger, and ``_store`` never overwrites a reviewer's decision (``kept_reviewer_decision``).

@dataclass(frozen=True)
class AutoReadResult:
    state: Literal["done", "skipped", "failed"]
    reason_code: str | None = None
    reason: str | None = None


async def _mark_auto_read(sessions: async_sessionmaker[AsyncSession], caller: _HasId, engagement: dict[str, Any],
                          state: str, file_names: list[str], reason: str | None = None, *, status: int | None = None,
                          extra: dict[str, Any] | None = None) -> None:
    """The page's "Sustentra's AI is reading ..." marker (engagement page state), in its own transaction. A finished
    read carries what it read (``extra``: ``_done_extra``); a failed one the status the request would have had."""

    async with _short_transaction(sessions, engagement["org_id"]) as db:
        await _update_meta(db, engagement, caller, auto_read={
            "state": state, "file_names": file_names, "reason": reason, "at": stamp(_now()),
            **({"status": status} if status is not None else {}), **(extra or {})})


async def _auto_read_context(sessions: async_sessionmaker[AsyncSession], caller: _Caller, engagement_id: str
                            ) -> tuple[dict[str, Any] | None, bool | None]:
    """The engagement (None when it is gone or closed) and the organization's switch."""

    async with _short_transaction(sessions, caller.org_id) as db:
        engagement = await engagement_service.get_engagement(db, engagement_id)
        enabled = (await db.execute(text("SELECT auto_read_summaries FROM organizations WHERE id = :id"),
                                    {"id": caller.org_id})).scalar()
    if engagement is None or engagement["status"] != "active":
        return None, enabled
    return engagement, enabled


async def prepare_automatic_prefill(org_id: str, engagement_id: str, file_names: list[str],
                                    sessions: async_sessionmaker[AsyncSession]) -> bool:
    """Before the debounce wait: false (and nothing shown) when the organization switched the automatic
    read off or the engagement is closed; else the page says Sustentra's AI will read the documents shortly."""

    caller = _Caller(org_id=uuid.UUID(str(org_id)))
    engagement, enabled = await _auto_read_context(sessions, caller, engagement_id)
    if engagement is None or enabled is False:
        return False
    await _mark_auto_read(sessions, caller, engagement, "waiting", file_names)
    return True


async def run_automatic_prefill(org_id: str, engagement_id: str, file_names: list[str],
                                sessions: async_sessionmaker[AsyncSession],
                                settings: Settings | None = None) -> AutoReadResult:
    """Read the engagement's summary documents as Sustentra's AI. Skips, and records why (the page
    marker and an audit event), when the organization switched it off, the engagement is closed, a
    prefill is already running, or the gate says no (switch, client, monthly limit, no documents)."""

    settings = settings or get_settings()
    caller = _Caller(org_id=uuid.UUID(str(org_id)))
    with scoped(S1Scope.tenant(caller.org_id)):
        engagement, enabled = await _auto_read_context(sessions, caller, engagement_id)
        if engagement is None:
            return AutoReadResult("skipped", "engagement_unavailable", "The engagement is closed or gone.")
        if enabled is False:
            await _mark_auto_read(sessions, caller, engagement, "skipped", file_names, None)
            return AutoReadResult("skipped", "setting_off", "Reading summary documents automatically is off.")
        outcome = await _read_when_free(sessions, caller, engagement, file_names, settings)
        return outcome


async def _read_when_free(sessions: async_sessionmaker[AsyncSession], caller: _Caller, engagement: dict[str, Any],
                          file_names: list[str], settings: Settings) -> AutoReadResult:
    """Claim the engagement and read. Busy (the button, or a read in another process): wait for that read to
    end and try once more, so a document that arrived meanwhile is not lost; busy again: skip, and say so."""

    for attempt in (1, 2):
        try:
            async with _claimed(sessions, engagement) as token:
                await _mark_auto_read(sessions, caller, engagement, "reading", file_names)
                async with sessions() as db, db.begin():
                    await set_tenant(db, caller.org_id)
                    answer = await _prefill(None, caller, engagement, db, sessions, settings, token)
                if isinstance(answer, JSONResponse):  # the call was made but gave nothing, or nothing was saved
                    detail = json.loads(bytes(answer.body)).get("detail")
                    await _mark_auto_read(sessions, caller, engagement, "failed", file_names, str(detail))
                    return AutoReadResult("failed", "not_saved", str(detail))
                await _mark_auto_read(sessions, caller, engagement, "done", file_names,
                                      extra=_done_extra(answer) if isinstance(answer, dict) else None)
                return AutoReadResult("done")
        except _Declined as exc:
            if exc.code == "busy" and attempt == 1 and await _wait_until_free(sessions, engagement):
                await _mark_auto_read(sessions, caller, engagement, "waiting", file_names)
                continue
            await _record_auto_read_skip(sessions, caller, engagement, file_names, exc.code, str(exc.detail), "skipped")
            return AutoReadResult("skipped", exc.code, str(exc.detail))
        except HTTPException as exc:
            state = "skipped" if exc.status_code == 409 else "failed"
            code = "not_read" if exc.status_code == 409 else "error"
            await _record_auto_read_skip(sessions, caller, engagement, file_names, code, str(exc.detail), state)
            return AutoReadResult(state, code, str(exc.detail))  # type: ignore[arg-type]
        except Exception as exc:  # never raises into the scheduler; the type only is logged
            logger.error("methodology auto read: failed (%s)", type(exc).__name__)
            reason = "Sustentra's AI could not read the documents automatically."
            await _record_auto_read_skip(sessions, caller, engagement, file_names, "error", reason, "failed")
            return AutoReadResult("failed", "error", reason)
    raise AssertionError("unreachable")


async def _wait_until_free(sessions: async_sessionmaker[AsyncSession], engagement: dict[str, Any]) -> bool:
    """Wait for the read in flight to end: true when the engagement is free, false after BUSY_WAIT_SECONDS."""

    waited = 0.0
    while waited <= BUSY_WAIT_SECONDS:
        if str(engagement["id"]) not in _RUNNING and await _claim_free(sessions, engagement):
            return True
        await asyncio.sleep(BUSY_POLL_SECONDS)
        waited += BUSY_POLL_SECONDS
    return False


async def _record_auto_read_skip(sessions: async_sessionmaker[AsyncSession], caller: _Caller,
                                 engagement: dict[str, Any], file_names: list[str], code: str, reason: str,
                                 state: str) -> None:
    try:
        async with _short_transaction(sessions, caller.org_id) as db:
            await _audit_prefill(db, None, caller, engagement, {
                "outcome": state, "reason_code": code, "documents": len(file_names)})
        await _mark_auto_read(sessions, caller, engagement, state, file_names, reason)
    except Exception as exc:  # best effort: the read itself is already decided
        logger.error("methodology auto read: skip not recorded (%s)", type(exc).__name__)
