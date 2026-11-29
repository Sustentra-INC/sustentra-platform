"""BE-5: the Requests tree and its categories.

* GET    /v1/engagements/{id}/requests/tree?tab=documents|methodology|verification   the tree of one sub-tab (s1_reader)
* POST   /v1/engagements/{id}/request-categories                add a user category ({tab, parentKey?, label})
* PATCH  /v1/engagements/{id}/request-categories/{key}          rename a user category ({label})
* DELETE /v1/engagements/{id}/request-categories/{key}          delete it; its requests go to the sub-tab's Uncategorised
* POST   /v1/engagements/{id}/requests/{ask_id}/category        move a request ({category}), in any state

Changes are s1_writer: another org's engagement answers 404, a provider_admin 403 and an archived engagement 409. Every
change takes the engagement's row lock first (user categories live in ``settings.requestCategories``, which only these
routes write), writes one audit event with ids and labels, never a request's text. Errors are ``{"detail": "<code>"}``.
The rules and the tree are in ``services/request_tree_service.py`` (pure).

No ``from __future__ import annotations``: FastAPI resolves these at runtime.
"""

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api import evidence_tree as tree_api
from backend.app.api.engagements import _visible, require_open_engagement
from backend.app.api.s1_access import s1_reader, s1_writer
from backend.app.core.auth import CurrentUser
from backend.app.core.db import get_db_session
from backend.app.services import engagement_service, request_service, workpaper_item_service
from backend.app.services import request_tree_service as rts
from backend.app.services.audit_log import write_audit_event
from backend.app.services.workpaper_item_service import ITEM_KEY, MAX_PAYLOAD_BYTES

router = APIRouter(prefix="/v1", tags=["request-categories"])

KIND = "ask"
CATEGORY_CREATED = "request_category_created"
CATEGORY_RENAMED = "request_category_renamed"
CATEGORY_DELETED = "request_category_deleted"
REQUEST_MOVED = "request_moved"
_NO_REQUEST = HTTPException(status_code=404, detail="Request not found.")


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CategoryCreate(_Body):
    tab: str = Field(max_length=40)
    parentKey: str | None = Field(default=None, max_length=200)
    label: Any  # cleaned and limited (80) by the rules, which answer with a code


class CategoryRename(_Body):
    label: Any


class RequestMove(_Body):
    category: str  # a node key: the rules answer ``invalid_category`` for anything that is not one


def _now() -> str:
    return request_service.stamp(datetime.now(UTC))


def _refuse(exc: rts.CategoryError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.code)


async def _audit(db: AsyncSession, request: Request, user: CurrentUser, engagement: dict[str, Any], event: str,
                 metadata: dict[str, Any]) -> None:
    await write_audit_event(
        db, event,
        org_id=engagement["org_id"],
        actor_user_id=user.id,
        actor_role=user.role,
        target_type="engagement",
        target_id=str(engagement["id"]),
        request_id=getattr(request.state, "request_id", None),
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
        metadata=metadata,  # ids and labels only: never a request's text
    )


async def _locked(db: AsyncSession, engagement: dict[str, Any]) -> dict[str, Any]:
    """The engagement under its row lock, as it stands now (two writers take turns and neither loses the other's change)."""

    row = await engagement_service.lock_engagement(db, str(engagement["id"]))
    if row is None:
        raise HTTPException(status_code=404, detail="Engagement not found.")
    if row["status"] != "active":
        raise HTTPException(status_code=409, detail="Engagement is archived.")
    return row


async def _context(db: AsyncSession, engagement: dict[str, Any], user: CurrentUser) -> rts.DocumentContext:
    """The Evidence tree's lines and documents (kept while nothing they are built from changes: ``evidence_cache``)."""

    service = tree_api._service()
    stamp = await service.cache_stamp(db, engagement)
    loaded, _decisions = await tree_api.loaded_for(db, engagement, user, service, stamp)
    return rts.DocumentContext(lines=list(loaded.lines), docs={d.document_id: d for d in loaded.docs})


async def _existing_keys(db: AsyncSession, engagement: dict[str, Any], user: CurrentUser,
                         stored: list[dict[str, Any]], key: str) -> tuple[bool, bool]:
    """(is it a node now, is it a system node) for ``key``. A documents-tab fuel needs the Evidence data to tell."""

    if key in {e["key"] for e in stored}:
        return True, False
    if key in rts.STATIC_KEYS:
        return True, True
    if rts.looks_like_fuel_key(key):
        context = await _context(db, engagement, user)
        found = key in {n["key"] for n in rts.walk(rts.documents_nodes(context.lines))}
        return found, found
    return False, False


async def valid_category(db: AsyncSession, engagement: dict[str, Any], user: CurrentUser, key: str) -> None:
    """422 ``invalid_category`` unless ``key`` is a node of one of the three sub-tabs now (a fixed node, a fuel the
    Evidence tree has, a sub-tab's root, or a user category of this engagement)."""

    if not rts.KEY_SHAPE.match(key):
        raise HTTPException(status_code=422, detail="invalid_category")
    exists, _system = await _existing_keys(db, engagement, user, rts.stored_categories(engagement.get("settings")), key)
    if not exists:
        raise HTTPException(status_code=422, detail="invalid_category")


async def _save_categories(db: AsyncSession, engagement: dict[str, Any], stored: list[dict[str, Any]]) -> None:
    settings = {**(engagement.get("settings") or {}), rts.SETTINGS_KEY: stored}
    await engagement_service.update_engagement(db, engagement["id"], {"settings": settings})


# --- the tree --------------------------------------------------------------------------------
@router.get("/engagements/{engagement_id}/requests/tree")
async def get_request_tree(
    engagement_id: str,
    tab: str = Query("documents", max_length=40, description="documents | methodology | verification"),
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    """One sub-tab's tree: ``{tab, nodes, uncategorised, openCount, closedCount}``. Each node is
    ``{key, label, kind: system|user|general, children, requests, openCount, closedCount}`` (a user node also has
    ``depth``). A node's counts include everything under it; its ``requests`` are the ones filed on it."""

    if tab not in rts.TABS:
        raise HTTPException(status_code=422, detail="invalid_tab")
    engagement = await _visible(db, engagement_id, user)
    rows = await workpaper_item_service.list_items(db, engagement["id"], KIND)
    context = await _context(db, engagement, user) if tab == "documents" else None
    return rts.build_tree(tab, engagement.get("settings"), [r["payload"] for r in rows if isinstance(r["payload"], dict)],
                          context)


# --- categories --------------------------------------------------------------------------------
@router.post("/engagements/{engagement_id}/request-categories", status_code=201)
async def create_category(
    body: CategoryCreate,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    engagement: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    engagement = await _locked(db, engagement)
    try:
        stored, entry = rts.add_category(
            rts.stored_categories(engagement.get("settings")), body.tab, body.parentKey, body.label,
            key=f"cat-{uuid.uuid4().hex[:12]}", user_id=str(user.id), now=_now())
    except rts.CategoryError as exc:
        raise _refuse(exc) from exc
    await _save_categories(db, engagement, stored)
    await _audit(db, request, user, engagement, CATEGORY_CREATED, {
        "key": entry["key"], "tab": entry["tab"], "parent_key": entry["parent"], "label": entry["label"]})
    return {"category": rts.public_category(entry)}


async def _user_category_or_refuse(db: AsyncSession, engagement: dict[str, Any], user: CurrentUser,
                                   stored: list[dict[str, Any]], key: str) -> None:
    """Nothing when ``key`` is one of the engagement's user categories; 409 ``system_category`` for a system node;
    404 ``category_not_found`` otherwise."""

    if not rts.KEY_SHAPE.match(key):
        raise HTTPException(status_code=404, detail="category_not_found")
    exists, system = await _existing_keys(db, engagement, user, stored, key)
    if system:
        raise HTTPException(status_code=409, detail="system_category")
    if not exists:
        raise HTTPException(status_code=404, detail="category_not_found")


@router.patch("/engagements/{engagement_id}/request-categories/{key}")
async def rename_category(
    key: str,
    body: CategoryRename,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    engagement: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    engagement = await _locked(db, engagement)
    stored = rts.stored_categories(engagement.get("settings"))
    await _user_category_or_refuse(db, engagement, user, stored, key)
    try:
        updated, entry, old = rts.rename_category(stored, key, body.label, user_id=str(user.id), now=_now())
    except rts.CategoryError as exc:
        raise _refuse(exc) from exc
    if entry["label"] != old:  # the same name again: nothing to save, nothing to record
        await _save_categories(db, engagement, updated)
        await _audit(db, request, user, engagement, CATEGORY_RENAMED, {
            "key": key, "tab": entry["tab"], "old_label": old, "new_label": entry["label"]})
    return {"category": rts.public_category(entry)}


@router.delete("/engagements/{engagement_id}/request-categories/{key}")
async def delete_category(
    key: str,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    engagement: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    """Delete a user category and the ones under it. Their requests are never deleted: they go to the sub-tab's
    Uncategorised (``movedTo``), and the answer says how many."""

    engagement = await _locked(db, engagement)
    stored = rts.stored_categories(engagement.get("settings"))
    await _user_category_or_refuse(db, engagement, user, stored, key)
    try:
        remaining, entry, removed = rts.delete_category(stored, key)
    except rts.CategoryError as exc:
        raise _refuse(exc) from exc
    target = rts.root_key(entry["tab"])
    rows = await workpaper_item_service.list_items(db, engagement["id"], KIND)
    affected = [r["item_key"] for r in rows if isinstance(r["payload"], dict) and r["payload"].get("category") in removed]
    moved = 0
    for row in await workpaper_item_service.get_items(db, engagement["id"], KIND, affected, for_update=True) if affected else []:
        ask = {**row["payload"], "category": target}
        if workpaper_item_service.payload_size(ask) > MAX_PAYLOAD_BYTES:
            raise HTTPException(status_code=422, detail="request_too_large")
        await workpaper_item_service.update_payload(db, engagement["id"], KIND, row["item_key"], ask, user.id)
        moved += 1
    await _save_categories(db, engagement, remaining)
    await _audit(db, request, user, engagement, CATEGORY_DELETED, {
        "key": key, "tab": entry["tab"], "label": entry["label"], "deleted_keys": removed,
        "moved_requests": moved, "moved_to": target})
    word = "request was" if moved == 1 else "requests were"
    return {"deleted": removed, "movedRequests": moved, "movedTo": target,
            "message": (f"{moved} {word} moved to Uncategorised." if moved else "No requests were in it.")}


# --- moving a request ----------------------------------------------------------------------------
@router.post("/engagements/{engagement_id}/requests/{ask_id}/category", response_model=dict[str, Any])
async def move_request(
    ask_id: str,
    body: RequestMove,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    engagement: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    """File a request under another node, in any state (sent, resolved and withdrawn ones too). Answers with the
    saved request, whose ``category`` is the new key. Moving to where it already is changes and records nothing."""

    if not ITEM_KEY.match(ask_id):
        raise _NO_REQUEST
    engagement = await _locked(db, engagement)
    rows = await workpaper_item_service.get_items(db, engagement["id"], KIND, [ask_id], for_update=True)
    if not rows:
        raise _NO_REQUEST
    ask = rows[0]["payload"]
    await valid_category(db, engagement, user, body.category)
    before = rts.key_of(ask)
    if before == body.category:
        return ask
    moved = {**ask, "category": body.category}
    if workpaper_item_service.payload_size(moved) > MAX_PAYLOAD_BYTES:
        raise HTTPException(status_code=422, detail="request_too_large")
    row = await workpaper_item_service.update_payload(db, engagement["id"], KIND, ask_id, moved, user.id)
    await _audit(db, request, user, engagement, REQUEST_MOVED, {
        "ask_id": ask_id, "from": before, "to": body.category, "request_number": request_service.request_number(ask)})
    return row["payload"]

