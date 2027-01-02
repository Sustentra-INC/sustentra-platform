"""BE-12 - the engagement activity log (the "Activity log" page and the audit file).

* GET /v1/engagements/{id}/activity              a page of events, newest first, cursor-paginated
* GET /v1/engagements/{id}/activity/export.csv   the same events and filters, streamed as CSV

Who: the engagement's team (org_admin / org_member of its org; a provider_admin may read, for support). Another
org's engagement is 404 ``engagement_not_found``; so is any other role, a client portal user included: the log
is team-internal and the route must not reveal that it exists. The engagement guard is the shared
``engagements._visible``, so whatever it checks (org now, the engagement's own team later) applies here too.

Every item is built by ``services/activity_log.py``: names are resolved when read, and no value, note or comment
text can appear. Every refusal is ``{"detail": "<code>"}``.

No ``from __future__ import annotations``: FastAPI resolves these at runtime.
"""

import csv
import io
import logging
import uuid
from collections.abc import AsyncIterator, Awaitable
from datetime import UTC, datetime
from typing import Any, TypeVar

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.api import documents as documents_api
from backend.app.api import evidence_tree as tree_api
from backend.app.api import methodology_review as methodology_api
from backend.app.api import reviews as reviews_api
from backend.app.api.engagement_access import register_coded_errors
from backend.app.api.engagements import _visible
from backend.app.api.s1_access import visible
from backend.app.core.auth import CLIENT_REFUSED_DETAIL, CLIENT_ROLE, CurrentUser, get_current_user
from backend.app.core.db import get_db_session, get_sessionmaker_dependency, set_provider, set_tenant
from backend.app.services import activity_changes as changes_service
from backend.app.services import activity_log as log
from backend.app.services import activity_rows as rows_service
from backend.app.services import category_lock, consolidation_basis, engagement_member_service, workpaper_item_service
from backend.app.services.activity_words import Words
from backend.app.services.activity_log import ActivityError
from backend.app.services.reviewed_evidence import REVIEWED

router = APIRouter(prefix="/v1", tags=["engagement-activity"])
register_coded_errors(__name__)  # BE-9: the engagement guard answers with this router's codes
logger = logging.getLogger("sustentra.activity_log")
T = TypeVar("T")

TEAM_ROLES = ("org_admin", "org_member", "provider_admin")


class Actor(BaseModel):
    name: str
    initials: str
    role: str
    kind: str  # team | client | system
    user_id: str | None = None  # DA-3: null for an automatic event


class Target(BaseModel):
    type: str
    id: str
    name: str | None = None


class ActivityItem(BaseModel):
    id: str
    at: str
    actor: Actor
    event_type: str
    label: str
    target: Target
    summary: str
    count: int | None = None  # B-7: saves shown as this one row (only a run of Setup saves)
    first_at: str | None = None
    event_ids: list[str] | None = None


class ActivityPage(BaseModel):
    items: list[ActivityItem]
    next_cursor: str | None


async def activity_reader(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    """The team only. Anyone else (a client, a role added later) gets the answer a stranger gets: 404."""

    if user.role == CLIENT_ROLE:  # the central denial's answer (BE-8), as every other route gives a client
        raise HTTPException(status_code=404, detail=CLIENT_REFUSED_DETAIL)
    if user.role not in TEAM_ROLES:
        raise HTTPException(status_code=404, detail="engagement_not_found")
    return user


def _fail(exc: ActivityError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.code)


async def _engagement(db: AsyncSession, engagement_id: str, user: CurrentUser) -> dict[str, Any]:
    try:
        return await _visible(db, engagement_id, user)
    except HTTPException as exc:
        if exc.status_code == 404:
            raise HTTPException(status_code=404, detail="engagement_not_found") from exc
        raise


def _document_names(engagement_id: str) -> Any:
    """A loader for the engagement's document names (id -> file name): one listing, read when first needed."""

    def load() -> dict[str, str]:
        listed = documents_api.current_upload_service().list_documents(engagement_id)
        return {str(d["document_id"]): str(d.get("file_name") or "") for d in listed if d.get("document_id")}

    return load


async def _filters(types: str | None, user_id: str | None, from_: str | None, to: str | None,
                   target_type: str | None, target_id: str | None) -> log.Filters:
    try:
        return log.parse_filters(types=types, user_id=user_id, from_=from_, to=to, target_type=target_type,
                                 target_id=target_id)
    except ActivityError as exc:
        raise _fail(exc) from exc


@router.get("/engagements/{engagement_id}/activity", response_model=ActivityPage, response_model_exclude_unset=True)
async def list_activity(
    engagement_id: str,
    cursor: str | None = Query(None, max_length=512),
    limit: int = Query(log.DEFAULT_LIMIT),
    types: str | None = Query(None, max_length=2000),
    user_id: str | None = Query(None, max_length=64),
    from_: str | None = Query(None, alias="from", max_length=40),
    to: str | None = Query(None, max_length=40),
    target_type: str | None = Query(None, max_length=40),
    target_id: str | None = Query(None, max_length=400),
    user: CurrentUser = Depends(activity_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> ActivityPage:
    engagement = await _engagement(db, engagement_id, user)
    try:
        size = log.check_limit(limit)
        filters = await _filters(types, user_id, from_, to, target_type, target_id)
        rows, more = await log.fetch_rows(db, engagement, filters, cursor=cursor, after=None, limit=size,
                                          as_listed=True)
        rows, more = await log.finish_last_group(db, engagement, filters, rows, more)
    except ActivityError as exc:
        raise _fail(exc) from exc
    shown = log.group_saves(rows)  # repeated Setup saves by one person show once; the CSV keeps every event
    ctx = await _context(db, engagement, shown)
    items = log.build_items(shown, ctx, str(engagement["id"]))
    return ActivityPage(items=[ActivityItem(**i) for i in items],
                        next_cursor=log.next_cursor(engagement, filters, rows, more))


async def _context(db: AsyncSession, engagement: dict[str, Any], rows: list[Any],
                   names: dict[str, str] | None = None) -> log.Context:
    """Names for a page. The document listing is a sync store call: off the event loop, once, and only when
    the page names a document."""

    loaded: dict[str, str] = {}
    if names is not None:
        loaded = names
    elif log.needs_documents(rows):
        loaded = await run_in_threadpool(_document_names(str(engagement["id"])))
    return await log.build_context(db, engagement, rows, loaded)


@router.get("/engagements/{engagement_id}/activity/export.csv")
async def export_activity(
    engagement_id: str,
    types: str | None = Query(None, max_length=2000),
    user_id: str | None = Query(None, max_length=64),
    from_: str | None = Query(None, alias="from", max_length=40),
    to: str | None = Query(None, max_length=40),
    target_type: str | None = Query(None, max_length=40),
    target_id: str | None = Query(None, max_length=400),
    user: CurrentUser = Depends(activity_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
    sessions: async_sessionmaker[AsyncSession] = Depends(get_sessionmaker_dependency),
) -> StreamingResponse:
    engagement = await _engagement(db, engagement_id, user)
    filters = await _filters(types, user_id, from_, to, target_type, target_id)
    names = await run_in_threadpool(_document_names(str(engagement["id"])))
    provider = user.is_provider
    stamp = datetime.now().strftime("%Y%m%d")

    async def stream() -> AsyncIterator[str]:
        # The request's session is closed by the time this runs: each chunk gets its own short transaction in the
        # same RLS scope, so memory stays at one chunk however long the log is.
        yield log.csv_header()
        position: tuple[datetime, uuid.UUID] | None = None
        while True:
            async with sessions() as session, session.begin():
                if provider:
                    await set_provider(session)
                else:
                    await set_tenant(session, engagement["org_id"])
                rows, more = await log.fetch_rows(session, engagement, filters, cursor=None, after=position,
                                                  limit=log.EXPORT_PAGE)
                ctx = await _context(session, engagement, rows, names)
                chunk = log.csv_rows(log.build_items(rows, ctx, str(engagement["id"])))
            if chunk:
                yield chunk
            if not (more and rows):
                return
            position = (rows[-1]["created_at"], rows[-1]["id"])

    return StreamingResponse(
        stream(), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="activity-{str(engagement["id"])[:8]}-{stamp}.csv"',
                 "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


# --- PRO-199: the Activity log page: one row per action ------------------------------------------------

class Who(BaseModel):
    kind: str  # team | client | system
    name: str
    initials: str
    company: str | None = None  # a client's, for the badge's hover


class Row(BaseModel):
    id: str
    at: str
    who: Who
    action: str
    detail: str
    step: str
    count: int  # events this row stands for


class Person(BaseModel):
    user_id: str
    name: str
    initials: str


class Summary(BaseModel):
    accepted: int
    after_edit: int


class LogPage(BaseModel):
    items: list[Row]
    next_cursor: str | None
    # the first page only (no ``cursor``): counted over the whole log
    shown: int | None = None
    total: int | None = None
    summary: Summary | None = None
    people: list[Person] | None = None


async def _query(db: AsyncSession, engagement: dict[str, Any], who: str | None, step: str | None, from_: str | None,
                 to: str | None, since_signoff: bool) -> rows_service.Query:
    since = await rows_service.last_signoff(db, engagement) if since_signoff else None
    try:
        start = log._moment(from_, end=False) if from_ else None
        stop = log._moment(to, end=True) if to else None
        if start and stop and stop <= start:
            raise ActivityError("invalid_date_range")
        return rows_service.Query(engagement, who=who or None, step=step or None, from_ts=start, to_ts=stop,
                                  since_signoff=since_signoff, since=since)
    except ActivityError as exc:
        raise _fail(exc) from exc


def _document_ids(events: list[dict[str, Any]]) -> set[str]:
    return {str(e["metadata"].get("document_id")) for e in events if e["metadata"].get("document_id")}


async def _changes(db: AsyncSession, engagement: dict[str, Any], events: list[dict[str, Any]], user: CurrentUser,
                   names: dict[str, str]) -> dict[Any, str]:
    """Old → new of the edits among ``events``, from the engagement's own records."""

    values = [e for e in events if changes_service.is_value_edit(e)]
    out: dict[Any, str] = {}
    ids = sorted(_document_ids(values) & set(names))  # a deleted document's values are not shown
    if ids:
        def read() -> dict[str, list[dict[str, Any]]]:
            return {k: visible(v, user) for k, v in reviews_api.current_service().list_by_documents(ids).items()}

        out.update(changes_service.value_changes(values, await run_in_threadpool(read)))
    edits = [e for e in events if e["metadata"].get("action") == "edit"]
    out.update(await changes_service.line_changes(
        db, engagement["id"], [e for e in edits if e["event_type"] in ("calc_line_decision", "company_value_decision")]))
    out.update(await changes_service.methodology_changes(
        db, engagement["id"], [e for e in edits if e["event_type"] == "methodology_decision"]))
    return out


async def _words(db: AsyncSession, engagement: dict[str, Any], events: list[dict[str, Any]], user: CurrentUser,
                 names: dict[str, str] | None) -> Words:
    """Names and values for ``events``, resolved in batch."""

    documents: dict[str, str] = names or {}
    if names is None and (log.needs_documents(events) or any(e["metadata"].get("document_ids") for e in events)):
        documents = await run_in_threadpool(_document_names(str(engagement["id"])))
    asked: set[str] = set()
    for e in events:
        meta = e["metadata"]
        ids = meta.get("ask_ids") if isinstance(meta.get("ask_ids"), list) else []
        item = meta.get("item_key") if meta.get("kind") == "ask" else None
        asked.update(str(i) for i in [meta.get("ask_id"), item, *ids] if i)
        if meta.get("target_type") == "request" and meta.get("target_key"):
            asked.add(str(meta["target_key"]))
    labels: dict[str, str] = {}
    numbers: dict[str, int] = {}
    if asked:
        for found in await workpaper_item_service.get_items(db, engagement["id"], "ask", sorted(asked)[:2000]):
            payload = log._meta(found["payload"])
            source = log._meta(payload.get("source"))
            labels[str(found["item_key"])] = (log._text(source.get("itemLabel")) or log._text(payload.get("itemLabel"))
                                              or "request")
            number = payload.get("requestNumber")
            if isinstance(number, int):
                numbers[str(found["item_key"])] = number
    ctx = await log.build_context(db, engagement, [{**e, "metadata": {k: v for k, v in e["metadata"].items()
                                                                     if k not in ("ask_id", "item_key")}}
                                                   for e in events], documents)
    ctx.requests.update(labels)
    return Words(ctx, numbers, await _changes(db, engagement, events, user, documents))


def _who(row: dict[str, Any], company: str | None) -> Who:
    if row["actor_user_id"] is None or row["metadata"].get("automatic"):
        return Who(kind="system", name=log.AI, initials="")
    name = row["actor_name"] or row["actor_email"] or "Deleted user"
    if row["actor_role"] == "provider_admin" and not row["actor_name"]:
        name = "Sustentra support"
    if row["actor_role"] == "client":
        return Who(kind="client", name=name, initials=log.initials(name), company=company)
    return Who(kind="team", name=name, initials=log.initials(name))


async def _people(db: AsyncSession, engagement: dict[str, Any]) -> list[Person]:
    names = {str(m["user_id"]): m.get("name") or m.get("email") or ""
             for m in await engagement_member_service.list_members(db, engagement["id"])}
    gone = [i for i in await rows_service.actor_ids(db, engagement) if i not in names]
    names.update(await log._user_names(db, gone[:500]))
    return sorted((Person(user_id=k, name=v, initials=log.initials(v)) for k, v in names.items() if v),
                  key=lambda p: p.name.lower())


async def _summary(db: AsyncSession, engagement: dict[str, Any], user: CurrentUser) -> Summary:
    """What stands accepted now, and how much of it a person edited first. Values on documents: the records and the
    statuses Supporting documents counts (``value_totals``), so the two cannot disagree. Methodology answers: as they
    are stored now. Calculation line values: their latest decision."""

    service = tree_api._service()
    stamp = await service.cache_stamp(db, engagement)
    loaded, _ = await tree_api.loaded_for(db, engagement, user, service, stamp)

    def values() -> tuple[int, int]:
        accepted = edited = 0
        for record in service.reviewable_records(engagement, loaded):
            for field in record.fields.values():
                for item in field.each():
                    if not (item.counts_as_value and item.status in REVIEWED):
                        continue
                    accepted += 1
                    standing = next((d for d in item.history if d.get("review_decision_id") == item.decision_id), {})
                    # a value typed where none was read is typed, not edited
                    edited += item.status == "edited" and not standing.get("added_by_reviewer")
        return accepted, edited

    accepted, edited = await run_in_threadpool(values)
    stored = {str(r["item_key"]): log._meta(r["payload"])
              for r in await workpaper_item_service.list_items(db, engagement["id"], "methodology")}
    answers = [d for r in stored.values()  # a removed row keeps its decision and is no answer any more
               if not r.get("removed") and (d := r.get("decision")) and d.get("status") == "accepted"]
    shares = 0
    if consolidation_basis.ACCEPTED_KEY in (engagement.get("settings") or {}):
        shares = int((await methodology_api._list_state(db, user, engagement, stored))[0] == "accepted")
    accepted += len(answers) + shares + await _line_values(db, engagement, user)
    return Summary(accepted=accepted, after_edit=edited + sum(bool(d.get("edited")) for d in answers))


async def _line_values(db: AsyncSession, engagement: dict[str, Any], user: CurrentUser) -> int:
    """Accepted calculation line and company values, on lines the calculation still has. A value on a line that was
    deleted or renamed is kept but applied to nothing; a locked category's line is not built and is not gone."""

    keys = await rows_service.accepted_line_values(db, engagement)
    if not any(keys):  # only company-wide values: no line to look for
        return len(keys)
    try:
        async with db.begin_nested():  # a failed query in there must not end the page's transaction
            result = await tree_api.recalculation_for(db, engagement, user)
    except Exception as exc:  # which lines are gone is not known: every accepted value counts
        logger.warning("activity_log_lines_unchecked", extra={"error_type": type(exc).__name__})
        return len(keys)
    current = {str(line["key"]) for line in result.get("calculation_lines") or [] if line.get("key") is not None}
    locked = category_lock.locked_set(engagement.get("settings"))
    return sum(k is None or k in current or category_lock.category_of_target(k) in locked for k in keys)


async def _beside_the_list(db: AsyncSession, part: str, load: Awaitable[T]) -> T | None:
    """A part of the first page that is not the list itself. None when it cannot be read: the page opens without it."""

    try:
        async with db.begin_nested():  # the next part reads in the same transaction
            return await load
    except Exception as exc:
        logger.warning("activity_log_part_unread", extra={"part": part, "error_type": type(exc).__name__})
        return None


@router.get("/engagements/{engagement_id}/activity-log", response_model=LogPage, response_model_exclude_none=True)
async def activity_log_page(
    engagement_id: str,
    cursor: str | None = Query(None, max_length=512),
    limit: int = Query(log.DEFAULT_LIMIT),
    who: str | None = Query(None, max_length=64),
    step: str | None = Query(None, max_length=32),
    from_: str | None = Query(None, alias="from", max_length=40),
    to: str | None = Query(None, max_length=40),
    since_signoff: bool = Query(False),
    user: CurrentUser = Depends(activity_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> LogPage:
    engagement = await _engagement(db, engagement_id, user)
    query = await _query(db, engagement, who, step, from_, to, since_signoff)
    try:
        rows, next_cursor = await rows_service.page(db, query, cursor=cursor, limit=log.check_limit(limit))
    except ActivityError as exc:
        raise _fail(exc) from exc
    events = [m for row in rows for m in row["members"]]
    words = await _words(db, engagement, events, user, None)
    company = engagement.get("client_name")
    items = []
    for row in rows:
        action, detail = words.row(row)
        items.append(Row(id=str(row["id"]), at=row["created_at"].isoformat(), who=_who(row, company), action=action,
                         detail=detail, step=rows_service.STEPS[row["step"]], count=len(row["members"])))
    answer = LogPage(items=items, next_cursor=next_cursor)
    if cursor is None:
        answer.shown, answer.total = await rows_service.count_rows(db, query)
        answer.summary = await _beside_the_list(db, "summary", _summary(db, engagement, user))
        answer.people = await _beside_the_list(db, "people", _people(db, engagement))
    return answer


_EXPORT_COLUMNS = ("time_utc", "who", "action", "detail", "step")


def _csv(rows: list[tuple[str, ...]]) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    for row in rows:
        writer.writerow([log._cell(v) for v in row])
    return out.getvalue()


def _export_who(who: Who, event_type: str) -> str:
    if who.kind == "system":  # the export keeps apart what the screen calls one name
        by_ai = event_type.startswith(("methodology_prefill", "line_suggestion", "company_"))
        return "AI" if by_ai else "Automated check"
    return f"{who.name} (client)" if who.kind == "client" else who.name


@router.get("/engagements/{engagement_id}/activity-log/export.csv")
async def export_activity_log(
    engagement_id: str,
    who: str | None = Query(None, max_length=64),
    step: str | None = Query(None, max_length=32),
    from_: str | None = Query(None, alias="from", max_length=40),
    to: str | None = Query(None, max_length=40),
    since_signoff: bool = Query(False),
    user: CurrentUser = Depends(activity_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
    sessions: async_sessionmaker[AsyncSession] = Depends(get_sessionmaker_dependency),
) -> StreamingResponse:
    """The record: every stored event the filters match (rows are folded on the page only), in five columns. No line for
    the values an Accept or its Undo took back (the action's line says it), a client reply's second event, or an Accept
    all's total (its values each have a line)."""

    engagement = await _engagement(db, engagement_id, user)
    query = await _query(db, engagement, who, step, from_, to, since_signoff)
    names = await run_in_threadpool(_document_names(str(engagement["id"])))
    provider = user.is_provider
    stamp = datetime.now(UTC).strftime("%Y%m%d")

    async def stream() -> AsyncIterator[str]:
        yield _csv([_EXPORT_COLUMNS])
        position: tuple[datetime, uuid.UUID] | None = None
        while True:
            async with sessions() as session, session.begin():
                if provider:
                    await set_provider(session)
                else:
                    await set_tenant(session, engagement["org_id"])
                rows, more = await rows_service.fetch(session, query, after=position, limit=log.EXPORT_PAGE,
                                                      listed=False)
                words = await _words(session, engagement, rows, user, names)
                out: list[tuple[str, ...]] = []
                for row in rows:
                    if row["event_type"] == "review_value_removed" and row.get("part_of"):
                        continue  # what an Accept or its Undo took back is said by that action's one line
                    if row["said_elsewhere"]:
                        continue  # a client's reply (its other event), or an Accept all (each of its values has its line)
                    action, detail = words.row(row, export=True)
                    out.append((row["created_at"].astimezone(UTC).isoformat(),
                                _export_who(_who(row, None), row["event_type"]), action, detail,
                                rows_service.STEPS[row["step"]]))
            if out:
                yield _csv(out)
            if not (more and rows):
                return
            position = (rows[-1]["created_at"], rows[-1]["id"])

    return StreamingResponse(
        stream(), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="activity-{str(engagement["id"])[:8]}-{stamp}.csv"',
                 "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})
