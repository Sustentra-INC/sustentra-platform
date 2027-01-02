"""Emissions recalculation for an engagement, and the reference lists its inputs use.

GET /v1/engagements/{engagement_id}/recalculation runs the recalculation on the reviewed
evidence (see services/engagement_recalculation_service.py). The GWP set is the one chosen on
the Methodology review (services/methodology_gwp.py), not an input here. Its inputs (grid
region per facility, fuel choices, certificates, reported totals) are saved through
PATCH /v1/engagements/{engagement_id} under settings["recalculation"].
"""

from __future__ import annotations

import logging
import re
import uuid
from contextlib import nullcontext
from functools import partial
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api import documents as documents_api
from backend.app.api import partly_read as partly_read_api
from backend.app.api import reviews as reviews_api
from backend.app.api.engagements import _visible
from backend.app.api.s1_access import can_see, s1_reader
from backend.app.core.auth import CurrentUser
from backend.app.core.config import get_settings
from backend.app.core.db import get_db_session
from backend.app.reference import egrid_zip
from backend.app.reference.emission_factor_loader import (
    GWP_SETS,
    default_emission_factor_reference,
    emission_factor_sources,
)
from backend.app.services import (
    calc_line_review, comment_service, consolidation_basis, emissions_rollup, evidence_cache, methodology_gwp,
)
from backend.app.services import workpaper_export_service
from backend.app.services.company_column import column as company_column
from backend.app.services.company_column import company_side
from backend.app.services.company_column import method as company_method
from backend.app.services import request_reply_service, request_service, workpaper_item_service
from backend.app.services import workpaper_copy_service
from backend.app.services.audit_log import write_audit_event
from backend.app.services.document_total import Placing
from backend.app.services.engagement_recalculation_service import (
    DATA_POINT_CATALOGUE,
    DATA_POINTS,
    EngagementRecalculationService,
    materiality_tolerance,
)
from backend.app.services.workpaper_copy_store import (
    CopyRecord,
    PostgresWorkpaperCopyStore,
    WorkpaperCopyCorrupt,
    WorkpaperCopyStore,
)

logger = logging.getLogger("sustentra.workpaper_copies")
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
FILE_NAME_CHARS = 80  # of the engagement's name, in the file name

router = APIRouter(prefix="/v1", tags=["recalculation"])


def _service() -> EngagementRecalculationService:
    return EngagementRecalculationService(
        upload_service=documents_api.current_upload_service(),
        pipeline_service=documents_api.current_pipeline_service(),
        review_service=reviews_api.current_service(),
    )


@router.get("/engagements/{engagement_id}/recalculation")
async def get_recalculation(
    engagement_id: str,
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict:
    engagement = await _visible(db, engagement_id, user)
    return await run_recalculation(db, engagement, user)


LOAD = "load"  # run_recalculation's default: the engagement's current line decisions


async def run_recalculation(db: AsyncSession, engagement: dict, user: CurrentUser, *, with_traces: bool = False,
                            line_decisions: list[dict] | None | str = LOAD,
                            proposal: calc_line_review.Proposal | None = None) -> dict:
    """THE entry point of one recalculation (Results, the trace, the decision checks): the documents' decisions, the
    Methodology GWP and, by default, the reviewer's decisions on the calculation lines (``calc_line_review.current``),
    then ``EngagementRecalculationService.recalculate``. ``line_decisions=None`` runs without them; a list runs with
    exactly those. ``proposal``: a decision POST's move, made and checked in the same run. The engine is synchronous:
    it runs in a worker thread, never on the event loop.

    The result of a plain run (no traces, no proposal) is kept per organization and engagement while nothing it is
    built from has changed (``services/evidence_cache.py``: a digest of the engagement, every workpaper item, which
    includes the document and line decisions and the Methodology choice, and the documents, results and decisions),
    and the line decisions in use are part of the key. A run with a ``proposal`` or traces is never kept or served
    from the cache. The result is shared: treat it as read-only. Two requests for the same run at once take turns,
    and the second is served the first's only if its own stamp, taken before it waited, still matches."""

    service = _service()
    keep = proposal is None and not with_traces
    stamp = await service.cache_stamp(db, engagement) if keep else None  # before any read
    key: tuple | None = None
    if keep:
        # which line decisions: the engagement's current ones (covered by the stamp), none, or exactly this list
        which = "current" if line_decisions == LOAD else "none" if line_decisions is None else evidence_cache.digest(line_decisions)
        key = (evidence_cache.scope_of(user), str(engagement["id"]), which)
        found = evidence_cache.RECALCULATION.get(key, stamp)
        if found is not None:
            return found
    async with evidence_cache.RECALCULATION.turn(key) if key is not None else nullcontext():
        if key is not None:  # worked out while this request waited, from exactly what its stamp read
            found = evidence_cache.RECALCULATION.get(key, stamp)
            if found is not None:
                return found
        from backend.app.api import evidence_tree  # imports this module's neighbours, so not at the top

        decisions = await evidence_tree.document_decisions(db, engagement)  # parts of a set-aside file are set aside too
        resolutions = {  # the user's resolutions of possible duplicates and overlaps, by finding id (BE-15c)
            str(item["item_key"]): item["payload"]
            for item in await workpaper_item_service.list_items(db, engagement["id"], "quality_resolution")
        }
        engagement = await methodology_gwp.attach_choice(db, engagement)  # the Methodology review's GWP set
        engagement = await consolidation_basis.attach_basis(db, engagement)  # and its consolidation approach (BE-11b)
        # the company column's confirmed workbook values: each line's company figures before those typed in Setup
        aside = documents_api.set_aside_states(decisions)
        from_workbook = company_column.counted(await calc_line_review.current(db, engagement["id"], company=True), aside)
        events = await calc_line_review.current(db, engagement["id"]) if line_decisions == LOAD else line_decisions
        assert not isinstance(events, str)
        # and the method it shows per line: always against the reviewer's stored decisions, whatever this run is made with
        engagement = {**engagement, company_side.ATTACHED: from_workbook, company_method.ATTACHED: await company_method.methods_of(
            db, engagement["id"], from_workbook, events if line_decisions == LOAD else None, aside)}
        result = await run_in_threadpool(partial(
            service.recalculate, engagement, lambda record: can_see(record, user), decisions, with_traces=with_traces,
            line_decisions=events, proposal=proposal, quality_resolutions=resolutions))
        # Kept only when nothing changed while it was calculated: the stamp taken again must be the one taken before.
        if key is not None and stamp is not None and await service.cache_stamp(db, engagement, fresh=True) == stamp:
            evidence_cache.RECALCULATION.put(key, stamp, result, evidence_cache.size_of_response(result))
    if keep and line_decisions == LOAD:  # worked out afresh, so something changed: the workbook may be due a read
        from backend.app.api import company_column_auto

        await company_column_auto.notice(engagement, user, result, aside, decisions)
    return result


async def traced_recalculation(db: AsyncSession, engagement: dict, user: CurrentUser, *,
                               with_line_decisions: bool = True, line_decisions: list[dict] | None = None) -> dict:
    """One engine run with every line's trace (``with_traces``): the trace endpoint and the reviewer's decisions on
    a line (``calculation_line_review``) both read the line from it, so they agree with the recalculation.

    ``with_line_decisions`` reads the reviewer's decisions on the lines into their working (as the recalculation
    does); ``line_decisions`` runs with exactly those instead (a decision POST checking what it would do). The
    decision endpoints read the automatic working (off): the state machine and the stored context of a decision are
    the calculators' values, never an earlier decision's."""

    chosen: list[dict] | None | str = line_decisions if line_decisions is not None else (
        LOAD if with_line_decisions else None)
    return await run_recalculation(db, engagement, user, with_traces=True, line_decisions=chosen)


@router.get("/engagements/{engagement_id}/recalculation/lines/{line_key}/trace")
async def get_line_trace(
    engagement_id: str,
    line_key: str,
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict:
    """The step-level working of one calculation line (``services/calc_trace``), fetched when a panel is opened.
    The same engine run as the recalculation, so it agrees with it; the recalculation response itself never
    carries traces. ``trace`` is null when the line cannot be traced. The working is the decided one (accepted and
    edited values, chosen options); each choice and input side also carries the reviewer's decision on it
    (``decision``) and any AI suggestion. ``decisions`` says which were applied and which not, and why."""

    engagement = await _visible(db, engagement_id, user)
    stamp = await _service().cache_stamp(db, engagement)  # before the run: BE-11j keeps its boxes under it
    result = await traced_recalculation(db, engagement, user)
    await comment_service.remember_box_index(db, engagement, user, stamp, result)
    line = next((ln for ln in result.get("calculation_lines", []) if ln.get("key") == line_key), None)
    if line is None:
        raise HTTPException(status_code=404, detail="No such calculation line.")
    trace = line.get("trace")
    if trace:
        events = await calc_line_review.current(db, engagement["id"], line_key)
        trace = calc_line_review.with_decisions(trace, calc_line_review.records_of(events))
        # BE-11j: how many live notes each box has (one query for the line; counts only, never a note's text)
        counts = await comment_service.box_note_counts(db, engagement["id"], line_key)
        trace = comment_service.with_note_counts(trace, line_key, counts)
        if trace.get("panel") == "stationary":  # BE-11c: the company column's values, display only
            from backend.app.api.company_column import with_company_values

            tolerance = float(result.get("tolerance_pct") or materiality_tolerance(engagement.get("settings")))
            trace = await with_company_values(db, engagement, line_key, trace, tolerance)
    out = {"line_key": line_key, "trace": trace}
    if line.get("decisions"):
        out["decisions"] = line["decisions"]
    if line.get("incomplete"):  # C-1: the line holds accepted values of a document read only in part
        out["incomplete"], out["incomplete_documents"] = True, line.get("incomplete_documents") or []
    return out


def copy_store(db: AsyncSession) -> WorkpaperCopyStore:
    """Where kept copies live (tests swap it; a later S3 store is returned here)."""

    return PostgresWorkpaperCopyStore(db)


def _file_name(engagement: dict, day: datetime) -> str:
    name = re.sub(r"[^A-Za-z0-9 ._-]+", "", str(engagement.get("name") or "engagement"))[:FILE_NAME_CHARS]
    return f"{name.strip(' .-_') or 'engagement'} workpaper {day:%Y-%m-%d}.xlsx"


def _attachment(content: bytes, file_name: str, sha256: str) -> Response:
    return Response(
        content=content, media_type=XLSX,
        headers={"Content-Disposition": f'attachment; filename="{file_name}"', "ETag": f'"{sha256}"',
                 "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


def _audit(request: Request, user: CurrentUser, engagement: dict, event: str, metadata: dict) -> dict:
    return {
        "event_type": event, "org_id": engagement["org_id"], "actor_user_id": user.id, "actor_role": user.role,
        "target_type": "engagement", "target_id": str(engagement["id"]),
        "request_id": getattr(request.state, "request_id", None),
        "ip_address": request.client.host if request.client else None,
        "user_agent": request.headers.get("user-agent"), "metadata": metadata,
    }


async def _monthly_for_export(db: AsyncSession, engagement: dict, user: CurrentUser,
                              recalculation: dict) -> dict[str, list[dict]] | None:
    """The Monthly sheet's schedules. If they cannot be read the workpaper is still sent, and its Monthly sheet
    says it could not be produced (None)."""

    from backend.app.api import evidence_tree

    try:
        async with db.begin_nested():  # a database error in these reads must not spoil the export's own transaction
            return await evidence_tree.monthly_for_export(db, engagement, user, recalculation)
    except Exception:
        logger.exception("workpaper Monthly sheet left out: schedules not read (engagement %s)", engagement["id"])
        return None


async def _notes_for_export(db: AsyncSession, engagement: dict) -> list[dict] | None:
    """The Notes sheet's live notes. If they cannot be read the workpaper is still sent, and its Notes sheet says
    so (None)."""

    from backend.app.services import comment_service

    try:
        async with db.begin_nested():
            return await comment_service.list_for_export(db, engagement)
    except Exception:
        logger.exception("workpaper Notes sheet left out: notes not read (engagement %s)", engagement["id"])
        return None


async def _signoffs_for_export(db: AsyncSession, engagement: dict, user: CurrentUser) -> list[dict] | None:
    """The Sign-offs sheet's states (as the screens read them). If they cannot be read the workpaper is still sent,
    and its Sign-offs sheet says so (None)."""

    from backend.app.services import signoff_service

    try:
        async with db.begin_nested():
            return await signoff_service.current_states(db, engagement, user)
    except Exception:
        logger.exception("workpaper Sign-offs sheet left out: sign-offs not read (engagement %s)", engagement["id"])
        return None


@router.get("/engagements/{engagement_id}/export")
async def export_workpaper(
    engagement_id: str,
    request: Request,
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> Response:
    """The workpaper as an Excel file (the same numbers the screens show).

    The exact bytes served are kept first (``workpaper_copies``), in this request's transaction with the
    download record and the audit event. If any of that cannot be saved nothing is sent: 503, retry. A
    download is never served without a record of it. Allowed for an archived engagement, as before.
    """

    engagement = await _visible(db, engagement_id, user)
    as_read = engagement  # before the GWP choice is attached: what the other reads of this engagement are kept under
    stopped = await partly_read_api.refused(db, engagement, user)  # C-1: no workpaper while a document is partly read
    if stopped is not None:
        return stopped
    items = await workpaper_item_service.list_items(db, engagement["id"])
    # The Requests sheet states each request's status as the page does, which needs its replies.
    activity = await request_reply_service.activity(db, engagement["id"])
    items = [
        {**i, "payload": {**i["payload"], "statusLabel": request_service.STATUS_LABEL[
            request_service.status_of(i["payload"], activity.get(str(i["payload"].get("id"))))]}}
        if i.get("kind") == "ask" and isinstance(i.get("payload"), dict) else i
        for i in items
    ]
    service = _service()
    visible = lambda record: can_see(record, user)  # noqa: E731
    # the one run Results answers (kept while unchanged); given the engagement as read, so its stamp is the same
    recalculation = await run_recalculation(db, engagement, user)
    engagement = await methodology_gwp.attach_choice(db, engagement)
    if recalculation.get("gwp_blocked"):  # the workpaper must not state numbers Results does not show
        raise HTTPException(status_code=409, detail=recalculation["gwp_blocked"])
    if recalculation.get("period_blocked"):  # BE-15a
        raise HTTPException(status_code=409, detail={"code": "reporting_period_required",
                                                     "message": recalculation["period_blocked"]})
    from backend.app.api import evidence_tree  # imports this module's neighbours, so not at the top

    register = service.evidence_register(
        str(engagement["id"]), visible,
        Placing.of(engagement, await evidence_tree.stored_document_decisions(db, engagement), lambda: service.reference))
    settings = get_settings()
    request_id = getattr(request.state, "request_id", None)
    monthly = await _monthly_for_export(db, engagement, user, recalculation)
    notes = await _notes_for_export(db, engagement)
    signoffs = await _signoffs_for_export(db, as_read, user)  # shares the run above while nothing has changed
    try:
        kept = await workpaper_copy_service.keep_for_download(
            copy_store(db),
            build=lambda: workpaper_export_service.build_workbook_with_fingerprint(
                engagement=engagement, recalculation=recalculation, register=register, items=items,
                exported_by=user.email, monthly=monthly,
                monthly_unavailable=monthly is None, comments=notes, comments_unavailable=notes is None,
                signoffs=signoffs, signoffs_unavailable=signoffs is None),
            org_id=str(engagement["org_id"]), engagement_id=str(engagement["id"]),
            file_name=_file_name(engagement, datetime.now(UTC)), app_version=settings.git_sha,
            user_id=user.id, email=user.email, request_id=request_id, max_bytes=settings.workpaper_copy_max_bytes,
        )
        await write_audit_event(db, **_audit(request, user, engagement, "workpaper_exported", {
            "format": "xlsx", "copy_id": str(kept.copy.id), "sha256": kept.copy.sha256,
            "size_bytes": kept.copy.size_bytes, "copy_reused": kept.reused}))
    except workpaper_copy_service.CopyTooLarge as exc:
        logger.error("workpaper too large to keep: engagement %s, %s", engagement["id"], exc)
        raise HTTPException(
            status_code=413,
            detail=f"This workpaper is larger than the {settings.workpaper_copy_max_mb} MB Sustentra keeps for each "
                   "saved copy, so it was not downloaded. Please contact support.") from exc
    except Exception as exc:
        logger.exception("workpaper download refused: copy or audit event not saved (engagement %s)", engagement["id"])
        raise HTTPException(
            status_code=503, headers={"Retry-After": "5"},
            detail="The workpaper could not be saved, so it was not downloaded. Please try again in a moment."
        ) from exc
    return _attachment(kept.content, kept.copy.file_name, kept.copy.sha256)


def _copy_json(copy: CopyRecord) -> dict:
    return {
        "id": str(copy.id), "created_at": copy.created_at.isoformat() if copy.created_at else None,
        "prepared_by": copy.prepared_by_email, "file_name": copy.file_name, "size_bytes": copy.size_bytes,
        "sha256": copy.sha256, "app_version": copy.app_version, "downloads": copy.downloads,
    }


@router.get("/engagements/{engagement_id}/workpaper-copies")
async def list_workpaper_copies(
    engagement_id: str,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0, le=1_000_000),
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict:
    """The workpapers kept for this engagement, newest first: when, who, size, SHA-256 and how many times
    each was downloaded."""

    engagement = await _visible(db, engagement_id, user)
    copies, total = await copy_store(db).list(str(engagement["id"]), limit=limit, offset=offset)
    return {"items": [_copy_json(c) for c in copies], "total": total, "limit": limit, "offset": offset}


@router.get("/engagements/{engagement_id}/workpaper-copies/{copy_id}/download")
async def download_workpaper_copy(
    engagement_id: str,
    copy_id: str,
    request: Request,
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> Response:
    """One kept workpaper, byte for byte. Its SHA-256 is checked on the way out: a copy that no longer
    matches is not sent (500, and an error in the log). The download is recorded, with an audit event,
    before anything is sent (503 if that cannot be saved)."""

    engagement = await _visible(db, engagement_id, user)
    try:
        key = uuid.UUID(copy_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="No such saved workpaper.") from None
    store = copy_store(db)
    try:
        found = await store.read(str(engagement["id"]), key)
    except WorkpaperCopyCorrupt:
        logger.error("kept workpaper %s of engagement %s does not match its SHA-256 or size", key, engagement["id"])
        raise HTTPException(
            status_code=500,
            detail="This saved workpaper no longer matches its checksum, so it was not sent. "
                   "Please contact support.") from None
    if found is None:
        raise HTTPException(status_code=404, detail="No such saved workpaper.")
    copy, content = found
    try:
        await store.add_download(copy, kind="saved", user_id=user.id, email=user.email,
                                 request_id=getattr(request.state, "request_id", None))
        await write_audit_event(db, **_audit(request, user, engagement, "workpaper_copy_downloaded", {
            "copy_id": str(copy.id), "sha256": copy.sha256, "size_bytes": copy.size_bytes}))
    except Exception as exc:
        logger.exception("saved workpaper download refused: record not saved (copy %s)", key)
        raise HTTPException(
            status_code=503, headers={"Retry-After": "5"},
            detail="The download could not be recorded, so the workpaper was not sent. Please try again in a moment."
        ) from exc
    return _attachment(content, copy.file_name, copy.sha256)


@router.get("/reference/egrid-zip/{zip_code}")
def egrid_zip_lookup(zip_code: str, user: CurrentUser = Depends(s1_reader)) -> dict:
    """eGRID subregion(s) for a US ZIP code (EPA Power Profiler, eGRID2023): one is
    definitive; several mean the facility's utility decides."""

    if not re.fullmatch(r"\d{5}", zip_code):
        raise HTTPException(status_code=422, detail="A ZIP code is 5 digits.")
    subregions = egrid_zip.subregions_for_zip(zip_code)
    if not subregions:
        raise HTTPException(status_code=404, detail=f"ZIP code {zip_code} is not in the EPA lookup.")
    return {"zip": zip_code, "subregions": subregions, "dataset": egrid_zip.DATASET}


@router.get("/reference/recalculation")
def recalculation_reference(user: CurrentUser = Depends(s1_reader)) -> dict:
    """Choices for the recalculation inputs (grid regions, EPA fuels, vehicle types, GWP sets, data
    points) and the roll-up layout."""

    ref = default_emission_factor_reference()
    return {
        "dataset": ref.dataset,
        "ef_sources": emission_factor_sources(),  # additive: every source a calculation can read, by id
        "gwp_sets": list(GWP_SETS),
        "egrid_subregions": ref.egrid_subregions(),
        "stationary_fuels": ref.stationary_fuel_types(),
        "mobile_fuels": [row["fuel_type"] for row in ref.data["mobile_co2"]],
        "vehicle_types": ref.vehicle_types(),
        "reported_data_points": [
            {"key": key, "label": label, "workbook_row": row, "unit": unit} for key, label, row, unit in DATA_POINTS
        ],
        # Every reported data point in the workbook, for Setup's in-scope list.
        "data_points": [
            {"key": key, "label": label, "workbook_row": row, "unit": unit, "layer": layer,
             "requirement": requirement, "check": check}
            for key, label, row, unit, layer, requirement, check in DATA_POINT_CATALOGUE
        ],
        # The emissions roll-up's structure (no values): sources, Steps 1a/1b/2 and the final outputs.
        "rollup_layout": emissions_rollup.rollup_layout(),
    }
