"""The company column of the stationary calculation panel (BE-11c, BE-11m; ``docs/company-column.md``).

* POST /v1/engagements/{id}/company-workbook/locate               {document_id}
      Sustentra's AI (rules first) locates each company value in the workbook; writes suggestions, never a decision.
* GET  /v1/engagements/{id}/company-workbook                      every company value, per line and engagement-wide
* POST /v1/engagements/{id}/company-workbook/values/{value_id}    {line_key?, action, value?, unit?, document_id?,
                                                                    sheet?, cell?, reason?}
      accept | edit | reject | revert one value; a linked value's cell is read again and must hold it (422).

The line's trace (``GET .../recalculation/lines/{line_key}/trace``) carries the same values as ``company_values``.

Writes are s1_writer on an open engagement (archived 409, another org's 404). Each move inserts one add-only
``workpaper_items`` row (kind ``calc_line``, ``target: "company"``, migration 0028: no new migration) and one audit
event in the same transaction: ``company_workbook_located`` (document id and counts) or ``company_value_decision``
(line key, value id, action, status; never a value, cell text or reason). These rows are no line decisions
(``calc_line_review.current``); what the recalculation reads from them is the line's company side and its default method
(``company_column.method``).

No ``from __future__ import annotations``: FastAPI resolves these at runtime.
"""

import logging
import uuid
from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api import documents as documents_api
from backend.app.api import recalculation as recalculation_api
from backend.app.api.engagement_access import body_guard
from backend.app.api.engagements import _visible, require_open_engagement
from backend.app.api.s1_access import s1_reader, s1_writer
from backend.app.core.auth import CurrentUser
from backend.app.core.db import get_db_session
from backend.app.services import calc_line_review as line_store
from backend.app.services import category_lock, facility_list, reported_totals
from backend.app.services.audit_log import write_audit_event
from backend.app.services.calculation_lines import ALL_PLACES, BLOCK_SUMMARY, LINE_KEY
from backend.app.services.classification_service import ClassificationService
from backend.app.services.company_column import column, locate as locator, panel, periods, values as cv
from backend.app.services.company_column.ai import AiLocator
from backend.app.services.company_column.rules import LineRef
from backend.app.services.document_content_service import (
    FocusError,
    UnreadableContent,
    UnsupportedContent,
    document_content_at,
)
from backend.app.services.engagement_recalculation_service import materiality_tolerance, setup_facilities
from backend.app.services.parser_service import ParserService
from backend.app.services.request_service import actor_of, stamp
from backend.app.services.review_field import ReviewConflict, ReviewInvalid, status_of

router = APIRouter(prefix="/v1", tags=["company-column"])
STATIONARY_CATEGORY = "stationary"
WORKBOOK_KINDS = ("excel", "xls")
logger = logging.getLogger("sustentra.company_workbook")
_ai = AiLocator()


def current_ai() -> AiLocator:
    """The AI locator (tests swap it for one with a fake client)."""

    return _ai


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LocateBody(_Body):
    document_id: str = Field(min_length=1, max_length=200)


class ValueBody(_Body):
    line_key: str | None = Field(None, max_length=200)
    action: Literal["accept", "edit", "reject", "revert"]
    value: Any = None
    unit: str | None = Field(None, max_length=40)
    document_id: str | None = Field(None, max_length=200)
    sheet: str | None = Field(None, max_length=255)
    cell: str | None = Field(None, max_length=12)
    reason: str | None = Field(None, max_length=2000)


async def _audit(db: AsyncSession, request: Request, user: CurrentUser, engagement: dict[str, Any], event: str,
                 metadata: dict[str, Any]) -> None:
    await write_audit_event(
        db, event, org_id=engagement["org_id"], actor_user_id=user.id, actor_role=user.role,
        target_type="engagement", target_id=str(engagement["id"]),
        request_id=getattr(request.state, "request_id", None),
        ip_address=request.client.host if request.client else None, user_agent=request.headers.get("user-agent"),
        metadata=metadata)


def _reporting_year(engagement: dict[str, Any]) -> int | None:
    """The year the reporting period ends in: sheets naming only other years are not read for lines."""

    end = str(engagement.get("reporting_period_end") or "")
    return int(end[:4]) if len(end) >= 4 and end[:4].isdigit() else None


def _reporting_period(engagement: dict[str, Any]) -> periods.Span | None:
    return periods.span_of_reporting(engagement.get("reporting_period_start"), engagement.get("reporting_period_end"))


def _workbook(document_id: str, user: CurrentUser, engagement: dict[str, Any]) -> tuple[dict[str, Any], Any]:
    document, path = documents_api._stored_file(document_id, user)
    if str(document.get("engagement_id")) != str(engagement["id"]):
        raise HTTPException(status_code=404, detail="Document not found.")
    if ParserService.parser_kind(path, document.get("mime_type")) not in WORKBOOK_KINDS:
        raise HTTPException(status_code=422, detail="Only an Excel workbook (.xlsx or .xls) can be read for the "
                                                    "company column.")
    return document, path


@router.post("/engagements/{engagement_id}/company-workbook/locate", response_model=dict[str, Any],
             dependencies=[Depends(body_guard("document_id", lambda b: b.get("document_id")))])
async def locate_company_values(
    body: LocateBody,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    engagement: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    """Reads the workbook, locates every company value of every stationary line (rules, then Sustentra's AI for what
    they left empty) and stores what it found as suggestions. Nothing is decided and no number changes."""

    category_lock.require_unlocked(engagement.get("settings"), STATIONARY_CATEGORY)  # BE-14: a locked category
    document, path = _workbook(body.document_id, user, engagement)
    if str(document["document_id"]) in await set_aside(db, engagement):
        raise HTTPException(status_code=409, detail="The document is in Excluded documents.")
    result = await recalculation_api.run_recalculation(db, engagement, user)
    lines = locator.line_refs(result.get("calculation_lines") or [], setup_facilities(engagement.get("settings")))
    if not lines:
        raise HTTPException(status_code=409, detail="This engagement has no stationary combustion lines yet.")
    try:
        grid = await run_in_threadpool(locator.parse_workbook, path, str(document["document_id"]),
                                       document.get("mime_type"))
    except Exception as exc:  # noqa: BLE001 - any parse failure is "unreadable"
        raise HTTPException(status_code=422, detail="The workbook could not be read.") from exc
    located = await run_in_threadpool(partial(
        locator.locate, grid, lines, ai=current_ai(), org_id=str(engagement["org_id"]),
        engagement_id=str(engagement["id"]), document_id=str(document["document_id"]),
        year=_reporting_year(engagement), reporting=_reporting_period(engagement),
        client=str(engagement.get("client_name") or ""),
        facilities=await _facility_names(db, engagement, user, lines)))
    actor = actor_of(user)
    summary, written = await save_located(
        db, engagement, document, lines, located, by={"name": actor.name, "login": actor.login}, user_id=user.id,
        now=datetime.now(UTC))
    origins = Counter(found.origin for part in (*(located.line(ln.key) for ln in lines), located.engagement)
                      for found in part.found.values())
    await _audit(db, request, user, engagement, "company_workbook_located", {
        "document_id": str(document["document_id"]), "lines": len(lines), "found_by_rules": origins.get("rules", 0),
        "found_by_ai": origins.get("ai", 0), "ai": located.ai, "written": written})
    return summary


async def save_located(db: AsyncSession, engagement: dict[str, Any], document: dict[str, Any], lines: Sequence[LineRef],
                       located: cv.Located, *, by: dict[str, str], user_id: uuid.UUID | None, now: datetime,
                       only: Collection[str] | None = None) -> tuple[dict[str, Any], int]:
    """Store what one read found, one add-only record per line and one for the engagement, and answer (what was found,
    how many records were written). A record that says the same as the stored one is not written again. ``only``: the
    automatic read's lines (``company_column_auto``); one somebody read from this workbook meanwhile is left as it is."""

    document_id, file_name = str(document["document_id"]), document.get("file_name")
    summary: dict[str, Any] = {"document_id": document_id, "file_name": file_name, "ai": located.ai,
                               "read_in_part": located.read_in_part, "lines": [], "engagement": {}}
    written = 0
    targets = [(line.key, cv.LINE, located.line(line.key)) for line in lines] + [
        (cv.ENGAGEMENT_KEY, cv.ENGAGEMENT, located.engagement)]
    for line_key, level, found in targets:
        if only is not None and line_key not in only:
            continue
        record = column.located_record(found, document_id=document_id, file_name=file_name, at=stamp(now), by=by,
                                       ai=located.ai, read_in_part=located.read_in_part, level=level)
        await line_store.lock(db, engagement["id"], line_key)
        stored = next((e for e in await line_store.current(db, engagement["id"], line_key, company=True)
                       if e.get("stream") == column.LOCATED_STREAM), None)
        before = (stored or {}).get("record")
        same_file = only is not None and (before or {}).get("document_id") == document_id
        read_since = same_file and (before or {}).get("reader") == column.READER
        if same_file and before and not read_since:
            record = column.with_ai_answers(record, before, partial(located.refuses, line_key), located.lower_at,
                                            located.scaled_at)
        if not read_since and not column.same_located(before, record):
            with _refusals():
                await line_store.append(
                    db, org_id=engagement["org_id"], engagement_id=engagement["id"], line_key=line_key,
                    stream=column.LOCATED_STREAM, target=column.TARGET, target_id=column.LOCATED, side=None,
                    previous_seq=int(stored["seq"]) if stored else 0, record=record, user_id=user_id)
            written += 1
        part = {"found": sorted(record["found"], key=cv.order_key), "not_found": record["not_found"],
                "ambiguous": sorted(record["ambiguous"])}
        if level == cv.LINE:
            summary["lines"].append({"line_key": line_key, **part})
        else:
            summary["engagement"] = part
    return summary, written


async def set_aside(db: AsyncSession, engagement: dict[str, Any]) -> dict[str, str]:
    """document id -> why it is left out (withdrawn, duplicate, superseded), by the rule the Evidence tree uses."""

    from backend.app.api import evidence_tree  # imports this module's neighbours, so not at the top

    return documents_api.set_aside_states(await evidence_tree.document_decisions(db, engagement))


async def current_events(db: AsyncSession, engagement: dict[str, Any]) -> list[dict[str, Any]]:
    """The company column's current events, without what a workbook that is set aside gave (``column.counted``). Every
    reader of company values reads them here."""

    events = await line_store.current(db, engagement["id"], company=True)
    if not events:
        return events
    heat_decided = any(str(e.get("target_id")).startswith("hhv.") for e in events)  # only then is the history read
    history = await line_store.company_events(db, engagement["id"]) if heat_decided else None
    return column.counted(events, await set_aside(db, engagement), history)


def shown(values: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """The values the screen is given. A lower heating value, and a suggested figure stated on that basis, stay off it
    (they are stored, and no method is read from them); one a reviewer took keeps its unit as the screen writes units."""

    out: list[dict[str, Any]] = []
    for value in values:
        unit = str(value.get("unit") or (value.get("suggestion") or {}).get("unit") or "")
        lower = unit.endswith(" (LHV)")
        if str(value["id"]).startswith("lhv.") or (lower and value.get("status") == "suggested"):
            continue
        if lower:
            value = {**value, "unit": unit.removesuffix(" (LHV)")}
        out.append(value)
    return out


def _states(events: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return column.by_line(events)


async def current_states(db: AsyncSession, engagement: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """``{line key: what its company column is built from}``, the engagement-wide values under their own key."""

    return _states(await current_events(db, engagement))


def line_column(states: Mapping[str, dict[str, Any]], line_key: str, trace: Mapping[str, Any] | None = None,
                tolerance_pct: float = 0.0, levels: Collection[str] = (cv.LINE, cv.ENGAGEMENT)
                ) -> list[dict[str, Any]]:
    """THE company column of one line, as the screen is given it: what its sign-off holds too
    (``line_signoff_basis``). ``trace`` and ``tolerance_pct`` only judge each value against the recomputed one."""

    return shown(column.company_values(states.get(line_key), states.get(cv.ENGAGEMENT_KEY), trace, tolerance_pct,
                                       levels=levels))


async def _facility_names(db: AsyncSession, engagement: dict[str, Any], user: CurrentUser,
                          lines: Sequence[LineRef]) -> list[str] | None:
    """The names on the engagement's facility list, as Methodology review has it: the stored one and, while a list found
    in the documents waits for Accept, that one too. None where no company-wide line asks, or it cannot be known."""

    if not any(line.key.endswith(":company") for line in lines):
        return None
    from backend.app.api import methodology_review  # imports this module's neighbours, so not at the top

    settings = engagement.get("settings")
    try:
        loaded = await methodology_review._loaded(db, engagement, user)
        if loaded is None:
            return None
        suggestion = await methodology_review._suggested_facilities(db, engagement, loaded, {})
        if any(d.get("is_list") for d in suggestion.get("unread_documents") or []):
            return None  # a facility list nobody could read: the list may not be the whole one
        listed = list(setup_facilities(settings))
        if facility_list.state_of(suggestion, settings) == "pending":
            listed += facility_list.waiting(suggestion, settings)[0]
    except Exception as exc:  # noqa: BLE001 - an unknown list only leaves a company-wide line empty
        logger.warning("company_column_facility_list_unread", extra={"error_type": type(exc).__name__})
        return None
    return list({" ".join(str(f["name"]).split()).casefold(): str(f["name"]) for f in listed if f.get("name")}.values())


def _inventory_workbooks(engagement_id: str, decisions: Mapping[str, Any], user: CurrentUser) -> list[str]:
    """The ids of the company's inventory workbooks, what Read workbook starts on: the Excel files last read as one,
    and those a person moved to Summary documents and workbook that read as one (the way a wrong type is put right).
    A document that is not Excel is never one, whatever its type says."""

    runs = documents_api.latest_pipeline_runs(engagement_id)
    typed = {document_id for document_id, run in runs.items()
             if run.get("canonical_type_id") == reported_totals.WORKBOOK_TYPE_ID}
    if typed:
        uploads = documents_api.current_upload_service()
        typed -= {str(d["document_id"]) for d in (uploads.list_documents(engagement_id) if uploads else [])
                  if ParserService.parser_kind(Path(str(d.get("file_name") or "")), d.get("mime_type"))
                  not in WORKBOOK_KINDS}
    moved = {document_id for document_id, decision in decisions.items()
             if document_id not in typed and _moved_to_summary(decision) and _reads_as_workbook(document_id, user)}
    return sorted(typed | moved)


def _moved_to_summary(decision: Mapping[str, Any] | None) -> bool:
    """Whether a person's moves put the document, or a part of it, in Summary documents and workbook."""

    inside = False
    for move in (decision or {}).get("placements") or []:
        if isinstance(move, Mapping):
            if move.get("to") == BLOCK_SUMMARY:
                inside = True
            elif move.get("from") in (BLOCK_SUMMARY, ALL_PLACES):
                inside = False
    return inside


_SHAPES: dict[str, bool] = {}  # by document id: a stored file never changes


def _reads_as_workbook(document_id: str, user: CurrentUser) -> bool:
    """Whether the stored file is Excel and reads as a company's inventory workbook, as the classifier tells one."""

    try:
        document, path = documents_api._stored_file(document_id, user)
        if document_id not in _SHAPES:
            if len(_SHAPES) >= 512:
                _SHAPES.clear()
            mime_type = document.get("mime_type")
            _SHAPES[document_id] = (
                ParserService.parser_kind(path, mime_type) in WORKBOOK_KINDS
                and ClassificationService._reads_as_inventory_workbook(
                    ParserService().parse_document(path, document_id, "company-workbook-shape", mime_type)))
    except Exception:  # noqa: BLE001 - gone, not to be opened or unreadable: not a workbook
        return False
    return _SHAPES[document_id]


@router.get("/engagements/{engagement_id}/company-workbook", response_model=dict[str, Any])
async def get_company_values(
    engagement_id: str,
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    """Every company value: per stationary line (compared with the line's recomputed working) and engagement-wide
    (compared with the stationary category and Scope 1 totals)."""

    from backend.app.api import evidence_tree  # imports this module's neighbours, so not at the top

    engagement = await _visible(db, engagement_id, user)
    result = await recalculation_api.traced_recalculation(db, engagement, user)
    tolerance = float(result.get("tolerance_pct") or materiality_tolerance(engagement.get("settings")))
    states = await current_states(db, engagement)
    shared = states.get(cv.ENGAGEMENT_KEY)
    lines: dict[str, list[dict[str, Any]]] = {}
    for line in result.get("calculation_lines") or []:
        if line.get("counts_toward") != locator.STATIONARY or not line.get("key"):
            continue
        lines[str(line["key"])] = line_column(states, str(line["key"]), line.get("trace"), tolerance, (cv.LINE,))
    located = (shared or {}).get("located") or {}
    return {"document_id": located.get("document_id"), "located_at": located.get("located_at"), "lines": lines,
            "inventory_workbooks": await run_in_threadpool(
                _inventory_workbooks, engagement_id, await evidence_tree.document_decisions(db, engagement), user),
            "engagement": column.company_values(None, shared, None, tolerance, levels=(cv.ENGAGEMENT,),
                                                totals=column.engagement_totals(result))}


async def with_company_values(db: AsyncSession, engagement: dict[str, Any], line_key: str, trace: dict[str, Any],
                              tolerance_pct: float) -> dict[str, Any]:
    """The trace with ``company_values`` (the line's, then the engagement-wide ones) and the company side of its boxes
    filled from them (``panel.fill``). Display only."""

    values = line_column(await current_states(db, engagement), line_key, trace, tolerance_pct)
    panel.pair_records(trace, values)
    return {**panel.fill(trace, values), "company_values": values}


class _refusals:
    """ReviewConflict -> 409, ReviewInvalid -> 422, with the rule's own sentence."""

    def __enter__(self) -> None:
        return None

    def __exit__(self, kind: Any, exc: Any, tb: Any) -> Literal[False]:
        if isinstance(exc, ReviewConflict):
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if isinstance(exc, ReviewInvalid):
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return False


def _cell_reader(user: CurrentUser, engagement: dict[str, Any]) -> Any:
    """(document id, sheet, cell) -> the cell's text as saved, read with the open-at-cell reader (BE-11d)."""

    def read(document_id: str, sheet: str, cell: str) -> str | None:
        try:
            document, path = _workbook(document_id, user, engagement)
        except HTTPException as exc:
            raise ReviewInvalid("That workbook can't be opened here.") from exc
        try:
            content = document_content_at(path, document.get("mime_type"), sheet, cell)
        except FocusError as exc:
            raise ReviewInvalid(f"That cell can't be read: {exc.code.replace('_', ' ')}.") from exc
        except (UnsupportedContent, UnreadableContent) as exc:
            raise ReviewInvalid("That workbook can't be read.") from exc
        value = (content.get("focus") or {}).get("value")
        return None if value is None else str(value)

    return read


@router.post("/engagements/{engagement_id}/company-workbook/values/{value_id}", response_model=dict[str, Any],
             dependencies=[Depends(body_guard("document_id", lambda b: b.get("document_id")))])
async def decide_company_value(
    value_id: str,
    body: ValueBody,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    engagement: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    """One reviewer move on one company value: of a line (``line_key``) or engagement-wide (no ``line_key``)."""

    level = cv.ENGAGEMENT if body.line_key is None else cv.LINE
    line_key = cv.ENGAGEMENT_KEY if body.line_key is None else body.line_key
    if level == cv.LINE and (not LINE_KEY.fullmatch(line_key) or line_key == cv.ENGAGEMENT_KEY):
        raise HTTPException(status_code=422, detail="line_key: letters, digits and : . _ - only (max 200).")
    spec = cv.spec(value_id, level)
    if spec is None:
        raise HTTPException(status_code=404, detail="That company value is not on this line.")
    if level == cv.LINE:
        category_lock.require_unlocked(engagement.get("settings"), category_lock.category_of_target(line_key))
    elif value_id.startswith("category.stationary."):
        category_lock.require_unlocked(engagement.get("settings"), STATIONARY_CATEGORY)
    reader = _cell_reader(user, engagement)
    await line_store.lock(db, engagement["id"], line_key)
    aside = await set_aside(db, engagement)
    events = await line_store.current(db, engagement["id"], line_key, company=True)
    located = next((e for e in events if e.get("stream") == column.LOCATED_STREAM), None)
    if located is None:
        raise HTTPException(status_code=409, detail="The company workbook has not been read for this line yet. Run "
                                                    "Locate first.")
    stream = column.stream(value_id)
    stored = next((e for e in events if e.get("stream") == stream), None)
    seen = column.counted([located, stored] if stored else [located], aside)
    read_in = seen[0]["record"]
    kept = (stored or {}).get("record")
    if kept and seen[1]["record"].get(column.SUPERSEDED):  # it no longer counts, so it refuses no new move
        kept = {**kept, "decision": None}
    record = column.seeded(kept, value_id, read_in)
    if body.document_id in aside:
        raise HTTPException(status_code=409, detail="The document is in Excluded documents.")
    now, actor = datetime.now(UTC), actor_of(user)
    with _refusals():
        updated = await run_in_threadpool(partial(
            column.decide, record, spec, body.action, value=body.value, unit=body.unit, document_id=body.document_id,
            sheet=body.sheet, cell=body.cell, reason=body.reason, read_cell=reader, actor=actor, now=now,
            line_key=line_key or ""))
        event = await line_store.append(
            db, org_id=engagement["org_id"], engagement_id=engagement["id"], line_key=line_key, stream=stream,
            target=column.TARGET, target_id=value_id, side=column.TARGET,
            previous_seq=int(stored["seq"]) if stored else 0, record=updated, user_id=user.id)
    await _audit(db, request, user, engagement, "company_value_decision", {
        "line_key": None if level == cv.ENGAGEMENT else line_key, "id": value_id, "action": body.action,
        "status": status_of(updated)})
    return {"line_key": None if level == cv.ENGAGEMENT else line_key, "id": value_id, "seq": event["seq"],
            "suggestion": updated.get("suggestion"), "decision": column._wire(updated.get("decision")),
            "history": updated.get("history", []), "value_history": updated.get("value_history", [])}
