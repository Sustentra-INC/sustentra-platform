"""The verifier's work on an engagement, saved: evidence requests, findings and
examination states (migration 0012). Before this they lived only in the browser.

* GET  /v1/engagements/{id}/workpaper-items[?kind=ask]      list (s1_reader)
* PUT  /v1/engagements/{id}/workpaper-items/{kind}/{key}    create or replace (s1_writer)

The payload is the frontend's own object (an Ask, a Finding, an Examination); the API
checks its shape and size, not its fields, so the screens can evolve without a
migration. Another org's engagement answers 404, like every S1 route.

Requests (asks) also have action endpoints that check their state, number them and
record who acted (``requests.py``, MVP-86). Asks are refused here (409): they change
only through the request actions.

No ``from __future__ import annotations``: FastAPI resolves these at runtime.
"""

import uuid
from datetime import datetime, timezone
from typing import Any, Literal

from fastapi.concurrency import run_in_threadpool
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.engagements import _visible, require_open_engagement
from backend.app.api.s1_access import can_see, s1_reader, s1_writer
from backend.app.core.auth import CurrentUser
from backend.app.core.db import get_db_session
from backend.app.services import engagement_service, methodology_review, request_service, workpaper_item_service
from backend.app.services.audit_log import write_audit_event
from backend.app.services.request_origin import is_request_relationship
from backend.app.services.workpaper_item_service import ITEM_KEY, MAX_PAYLOAD_BYTES

router = APIRouter(prefix="/v1", tags=["workpaper"])

Kind = Literal["ask", "finding", "examination", "document", "methodology"]

ASKS_HAVE_ACTIONS = "Requests are saved through their own actions now. Reload the page to continue."


def _relationship_kinds(decision: dict[str, Any]) -> set[tuple[str, str]]:
    found = decision.get("relationships")
    return {(str(r.get("kind")), str(r.get("otherDocumentId"))) for r in found if isinstance(r, dict)} \
        if isinstance(found, list) else set()


def document_decision_kind(before: dict[str, Any], after: dict[str, Any]) -> str:
    """What a save of a document's decision changed, as one fixed word (DA-6): ``withdraw``, ``restore`` (a withdrawn
    document brought back), ``duplicate``, ``supersede`` (the document now replaces another), ``superseded`` (another now replaces it), ``unmark`` (a duplicate or
    replaces mark removed), ``note``, ``relationship`` (another relationship added or removed) or ``update``. Only these words reach the audit log, never a value from the payload."""

    was, now = before.get("disposition") == "withdrawn", after.get("disposition") == "withdrawn"
    if now and not was:
        return "withdraw"
    if was and not now:
        return "restore"
    old_rel, new_rel = _relationship_kinds(before), _relationship_kinds(after)
    added = {kind for kind, _ in new_rel - old_rel}
    for kind, word in (("duplicate", "duplicate"), ("supersedes", "supersede"),
                       ("superseded_by", "superseded")):
        if kind in added:
            return word
    if {kind for kind, _ in old_rel - new_rel} & {"duplicate", "supersedes", "superseded_by"}:
        return "unmark"
    if new_rel != old_rel:
        return "relationship"
    if any(before.get(k) != after.get(k) for k in ("note", "notes")):
        return "note"
    return "update"


class WorkpaperItemSave(BaseModel):
    payload: dict[str, Any]

    @field_validator("payload")
    @classmethod
    def _small_enough(cls, value: dict[str, Any]) -> dict[str, Any]:
        if workpaper_item_service.payload_size(value) > MAX_PAYLOAD_BYTES:
            raise ValueError(f"must be at most {MAX_PAYLOAD_BYTES // 1024} KB")
        return value


class WorkpaperItem(BaseModel):
    kind: str
    item_key: str
    payload: dict[str, Any]
    created_by: uuid.UUID | None
    created_at: datetime
    updated_by: uuid.UUID | None
    updated_at: datetime


class WorkpaperItemList(BaseModel):
    items: list[WorkpaperItem]


@router.get("/engagements/{engagement_id}/workpaper-items", response_model=WorkpaperItemList)
async def list_workpaper_items(
    engagement_id: str,
    kind: Kind | None = Query(None),
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> WorkpaperItemList:
    engagement = await _visible(db, engagement_id, user)
    rows = await workpaper_item_service.list_items(db, engagement["id"], kind)
    items = []
    for row in rows:
        if row["kind"] == "ask" and request_service.removed_draft(row["payload"]):
            continue  # taken back by the Inquiry hand-over before anyone used it
        if row["kind"] == "methodology":  # same shape as the review's GET; removed rows are not listed
            if row["payload"].get("removed") or row["item_key"] == methodology_review.META_KEY:
                continue  # the page-state item is not a field
            row = {**row, "payload": methodology_review.public(row["payload"])}
        items.append(WorkpaperItem(**row))
    return WorkpaperItemList(items=items)


async def _require_known_replacements(engagement: dict[str, Any], user: CurrentUser, payload: dict[str, Any]) -> None:
    """A ``supersedes`` / ``superseded_by`` relationship a reviewer writes must name a document of this engagement the
    caller can see, or the old document would be left out of the totals for a replacement that does not exist."""

    from backend.app.api import documents as documents_api  # imported late: documents imports engagements too

    relationships = payload.get("relationships")
    if not isinstance(relationships, list):
        return
    for rel in relationships:
        if not isinstance(rel, dict) or rel.get("kind") not in ("supersedes", "superseded_by") \
                or is_request_relationship(rel):
            continue
        other = rel.get("otherDocumentId")
        found = None
        if isinstance(other, str) and ITEM_KEY.match(other):
            found = await run_in_threadpool(documents_api.current_upload_service().get_document, other)
        if found is None or str(found.get("engagement_id")) != str(engagement["id"]) or not can_see(found, user):
            raise HTTPException(status_code=422, detail="unknown_document")


@router.put("/engagements/{engagement_id}/workpaper-items/{kind}/{item_key}", response_model=WorkpaperItem)
async def save_workpaper_item(
    kind: Kind,
    item_key: str,
    body: WorkpaperItemSave,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    engagement: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> WorkpaperItem:
    if kind == "ask":
        raise HTTPException(status_code=409, detail=ASKS_HAVE_ACTIONS)
    if kind == "methodology":  # decisions are recorded by the review actions, which name who acted
        raise HTTPException(status_code=422, detail="Methodology decisions are changed through the methodology review actions.")
    if not ITEM_KEY.match(item_key):
        raise HTTPException(status_code=422, detail="item_key: letters, digits and : . _ - only (max 200).")
    assert user.org_id is not None  # s1_writer excludes provider_admin
    payload = body.payload
    before_decision: dict[str, Any] = {}
    if kind == "document":
        # A document's placements change only through the Evidence actions (which log each move). This
        # save keeps whatever is stored, so a stale tab cannot put a document back where it was.
        await engagement_service.lock_engagement(db, str(engagement["id"]))
        stored = await workpaper_item_service.get_items(db, engagement["id"], "document", [item_key], for_update=True)
        # The same goes for the folder a summary document sits in (Evidence Block 1 folders) and for a re-read a
        # move asked for (``rereadPending``).
        # And a person's "reviewed as is" of a partly read document (``partialAccepted``, kept by its own route only), and the
        # document's record with its Accept (``documentRecord``, PRO-101: kept by the record's own routes only).
        # Also where it came from when it was saved or replaced from a request reply's file (``origin``), and the
        # ``supersedes`` that replace added: the reviewers' other relationships stay theirs to edit.
        payload = {k: v for k, v in payload.items() if k not in ("placements", "folderId", "rereadPending", "origin",
                                                     "partialAccepted", "placedOn", "documentRecord")}
        for kept_key in ("placements", "folderId", "rereadPending", "origin", "partialAccepted", "placedOn", "documentRecord"):
            if stored and kept_key in stored[0]["payload"]:
                payload[kept_key] = stored[0]["payload"][kept_key]
        await _require_known_replacements(engagement, user, payload)
        before_decision = stored[0]["payload"] if stored and isinstance(stored[0]["payload"], dict) else {}
        before = stored[0]["payload"].get("relationships") if stored else None
        kept = [r for r in before if is_request_relationship(r)] if isinstance(before, list) else []
        if kept:
            sent = payload.get("relationships")
            payload["relationships"] = [*(r for r in sent if not is_request_relationship(r)), *kept] \
                if isinstance(sent, list) else kept
    client_actor_ignored = False
    actor = request_service.actor_of(user)
    now = request_service.stamp(datetime.now(timezone.utc))
    if kind == "document":
        payload = workpaper_item_service.stamp_notes(
            payload, before_decision or None, author=actor.name, author_id=actor.user_id, now=now)  # R-1: a note's author and time
    elif kind in workpaper_item_service.SERVER_STAMPED:
        # R-1: who did it and when come from the session and the server clock, never from the payload.
        await engagement_service.lock_engagement(db, str(engagement["id"]))  # two first saves cannot both win
        stored = await workpaper_item_service.get_items(db, engagement["id"], kind, [item_key], for_update=True)
        try:
            payload, client_actor_ignored = workpaper_item_service.stamp_actors(
                kind, payload, stored[0]["payload"] if stored else None,
                name=actor.name, login=actor.login, now=now)
        except ValueError:
            raise HTTPException(status_code=422, detail="examinationState: not_examined, examined_no_exceptions or finding_raised.")
    row = await workpaper_item_service.save_item(
        db,
        org_id=engagement["org_id"],
        engagement_id=engagement["id"],
        kind=kind,
        item_key=item_key,
        payload=payload,
        user_id=user.id,
    )
    event = "workpaper_item_saved"
    metadata: dict[str, Any] = {"kind": kind, "item_key": item_key}  # never the payload
    if client_actor_ignored:
        metadata["client_actor_ignored"] = True  # the browser named someone or a time; the server's own were stored
    if kind == "document":  # DA-6: a document's decision has its own event, so the feed can tell it from a finding
        event = "document_decision_saved"
        metadata = {**metadata, "document_id": item_key, "decision": document_decision_kind(before_decision, payload)}
    await write_audit_event(
        db,
        event,
        org_id=engagement["org_id"],
        actor_user_id=user.id,
        actor_role=user.role,
        target_type="engagement",
        target_id=str(engagement["id"]),
        request_id=getattr(request.state, "request_id", None),
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
        metadata=metadata,
    )
    return WorkpaperItem(**row)
