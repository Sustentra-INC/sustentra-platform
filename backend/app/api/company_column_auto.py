"""The company's workbook is read by itself for the calculation panel's Company row (``docs/company-column.md`` 2a).

``notice`` is called at the end of a recalculation that was worked out afresh, which is whenever anything it is built
from changed (a document read, a value accepted, a line's settings): so once an engagement has its inventory workbook
and stationary lines, whichever came last. It starts the read on the background reader (``auto_read``'s loop and
database pool) and returns: no request waits for it.

It is the "Read workbook" button without Sustentra's AI: **the rules only, so no paid call**. And it is careful:

* it reads only the engagement's own inventory workbook, when there is exactly one (or the one last read, which may be
  one a reviewer chose); of several it chooses none;
* it writes only lines that have nothing read from that workbook yet (or read by an older version of the rules), so it
  can run any number of times, and what a read with Sustentra's AI found is never replaced by the rules' lesser answer;
* it writes suggestions, as the button does. What a reviewer accepted, typed or rejected is another record, never touched;
* not on an archived engagement, a locked category, or where the organization switched automatic reading off.

It never raises: a workbook that cannot be read is logged by type, and tried again when something next changes.
"""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from fastapi.concurrency import run_in_threadpool

from backend.app.api import documents as documents_api
from backend.app.core.auth import CurrentUser
from backend.app.core.s1_scope import S1Scope, scoped
from backend.app.services import calc_line_review as line_store
from backend.app.services import category_lock
from backend.app.services.audit_log import write_audit_event
from backend.app.services.company_column import column, locate as locator, values as cv
from backend.app.services.company_column.rules import LineRef
from backend.app.services.engagement_recalculation_service import setup_facilities

logger = logging.getLogger("sustentra.company_workbook")
READER = {"name": "Sustentra", "login": ""}


@dataclass(frozen=True)
class _Job:
    org_id: uuid.UUID
    engagement_id: str
    lines: tuple[LineRef, ...]
    workbooks: tuple[str, ...]
    set_aside: frozenset[str]


_lock = threading.Lock()
_next: dict[str, _Job] = {}  # the latest state to read, per engagement
_running: set[str] = set()


async def notice(engagement: Mapping[str, Any], user: CurrentUser, result: Mapping[str, Any],
                 set_aside: Collection[str], decisions: Mapping[str, Any]) -> None:
    """Start the read when the engagement has stationary lines and an inventory workbook. Never raises."""

    from backend.app.api import company_column, methodology_review

    try:
        if user.is_provider or engagement.get("status") != "active" or category_lock.is_locked(
                engagement.get("settings"), company_column.STATIONARY_CATEGORY):
            return
        lines = locator.line_refs(result.get("calculation_lines") or [], setup_facilities(engagement.get("settings")))
        if not lines:
            return
        engagement_id = str(engagement["id"])
        found = await run_in_threadpool(company_column._inventory_workbooks, engagement_id, decisions, user)
        workbooks = tuple(d for d in found if d not in set_aside)
        if not workbooks:
            return
        with _lock:
            _next[engagement_id] = _Job(uuid.UUID(str(engagement["org_id"])), engagement_id, tuple(lines), workbooks,
                                        frozenset(set_aside))
            if engagement_id in _running:
                return  # the read under way takes this state next
            _running.add(engagement_id)
        try:
            methodology_review._start_background(lambda sessions: _work(sessions, engagement_id))
        except BaseException:
            with _lock:
                _running.discard(engagement_id)
                _next.pop(engagement_id, None)
            raise
    except Exception as exc:
        logger.error("company_workbook_read_not_started", extra={"error_type": type(exc).__name__})


async def _work(sessions: Any, engagement_id: str) -> None:
    while True:
        with _lock:
            job = _next.pop(engagement_id, None)
            if job is None:
                _running.discard(engagement_id)
                return
        try:
            await read(sessions, job)
        except Exception as exc:  # the type only: never a workbook's text
            logger.error("company_workbook_read_failed", extra={"error_type": type(exc).__name__})


def choose(last: str | None, workbooks: Sequence[str], set_aside: Collection[str], stands: bool) -> str | None:
    """The workbook to read: the one last read while it still counts, else the only inventory workbook."""

    if last is not None and last not in set_aside and (last in workbooks or stands):
        return last
    return workbooks[0] if len(workbooks) == 1 else None


async def read(sessions: Any, job: _Job) -> int:
    """One automatic read. Returns how many records it wrote."""

    from backend.app.api import company_column as api
    from backend.app.api import methodology_review as review

    with scoped(S1Scope.tenant(job.org_id)):
        engagement, enabled = await review._auto_read_context(sessions, review._Caller(org_id=job.org_id),
                                                              job.engagement_id)
        if engagement is None or enabled is False or category_lock.is_locked(
                engagement.get("settings"), api.STATIONARY_CATEGORY):
            return 0
        async with review._short_transaction(sessions, job.org_id) as db:
            states = column.by_line(await line_store.current(db, engagement["id"], company=True))

        def read_from(key: str) -> str | None:
            return ((states.get(key) or {}).get("located") or {}).get("document_id")

        def current(key: str) -> bool:
            located = (states.get(key) or {}).get("located") or {}
            return located.get("document_id") == document_id and located.get("reader") == column.READER

        last = read_from(cv.ENGAGEMENT_KEY)
        system = _system_user(job.org_id)
        stands = last is not None and await run_in_threadpool(_stands, last, system)
        document_id = choose(last, job.workbooks, job.set_aside, stands)
        if document_id is None:
            return 0
        missing = {key for key in (*(ln.key for ln in job.lines), cv.ENGAGEMENT_KEY) if not current(key)}
        if not missing:
            return 0

        async with review._short_transaction(sessions, job.org_id) as db:
            facilities = await api._facility_names(db, engagement, system, job.lines)

        def rules() -> tuple[dict[str, Any], Any]:
            document, path = api._workbook(document_id, system, engagement)
            grid = locator.parse_workbook(path, document_id, document.get("mime_type"))
            return document, locator.locate(grid, job.lines, year=api._reporting_year(engagement),
                                              reporting=api._reporting_period(engagement),
                                              client=str(engagement.get("client_name") or ""),
                                              facilities=facilities)

        document, located = await run_in_threadpool(rules)
        async with review._short_transaction(sessions, job.org_id) as db:
            _summary, written = await api.save_located(
                db, engagement, document, job.lines, located, by=READER, user_id=None, now=datetime.now(UTC),
                only=missing)
            if written:
                await write_audit_event(
                    db, "company_workbook_located", org_id=job.org_id, actor_user_id=None, actor_role=None,
                    target_type="engagement", target_id=job.engagement_id, request_id=None, ip_address=None,
                    user_agent=None, metadata={"document_id": document_id, "lines": len(job.lines), "ai": located.ai,
                                               "written": written, "automatic": True})
        return written


def _stands(document_id: str, user: CurrentUser) -> bool:
    try:
        documents_api._stored_file(document_id, user)
    except Exception:  # noqa: BLE001 - gone, or not to be opened: not a workbook to read again
        return False
    return True


def _system_user(org_id: uuid.UUID) -> CurrentUser:
    """Sustentra itself, seeing the organization's own documents and nothing else. Never stored as an actor."""

    return CurrentUser(id=uuid.UUID(int=0), email="", first_name=None, last_name=None, full_name="Sustentra",
                       role="org_member", org_id=org_id, org_slug=None, session_id=uuid.UUID(int=0))
