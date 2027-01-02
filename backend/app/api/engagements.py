"""S1-BE-002 - workpaper engagements, stored in Postgres (migration 0008, RLS).

* org_admin / org_member: list, create, read and update their own org's engagements;
* provider_admin: reads every org's (support) and gets 403 on writes;
* another org's engagement answers 404, like the other S1 routes (SEC-001).

``settings`` carries the rest of the Setup screen (facilities, regulation,
assurance, contacts ...) using the frontend's field names; only known keys are
accepted. Engagements are archived (``status``), never deleted.

No ``from __future__ import annotations``: FastAPI resolves these at runtime.
"""

import json
import re
import unicodedata
import uuid
from datetime import date, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.engagement_access import require_engagement_access
from backend.app.api.s1_access import s1_reader, s1_writer
from backend.app.core.auth import CurrentUser
from backend.app.core.db import get_db_session
from backend.app.services import (
    category_lock,
    client_portal_service,
    engagement_member_service,
    engagement_service,
    facility_list,
)
from backend.app.services.calculation_lines import assign_group_ids, check_new_lines
from backend.app.services.engagement_recalculation_service import (
    setup_facilities,
    validate_facilities,
    validate_out_of_scope,
    drops_a_typed_unit,
    validate_recalculation_settings,
)
from backend.app.services.audit_log import write_audit_event
from backend.app.services.document_record import UNREADABLE_UNIT
from backend.app.services.engagement_setup import SetupSettingsError, prepare_setup_settings, present_settings

router = APIRouter(prefix="/v1", tags=["engagements"])

# Setup-screen fields kept in `settings` (frontend EngagementConfig names).
SETTINGS_KEYS = frozenset(
    {
        "facilities",
        "regulation",
        "regulationJurisdiction",
        "conclusionType",
        "assuranceLevel",
        "boundaryApproach",
        "scopeBoundaryStatement",
        "methodology",
        "clientContact",
        "clientContacts",  # BE-1: several contacts; the first is mirrored into clientContact
        "materialityThresholdPct",  # derived and read-only: accepted (a client may echo GET back), then dropped
        "engagementTeam",
        "verifierEmail",
        "outOfScopeDataPoints",
        "dataScope",
        "assuranceStandard",
        "materialityThreshold",
        "enabledCategories",  # BE-14: emission categories not listed are locked; null/absent = all enabled
        "recalculation",
        # Retired (PRO-118): accepted and ignored, so settings stored with it can still be saved back.
        "period_allocation",
        # Calculation lines reviewers added on the Evidence page (the system's own lines are
        # never stored here). See services/calculation_lines.py.
        "evidenceLines",
        # Folders in Evidence Block 1 (the summary documents). Changed only through the Evidence actions.
        "evidenceFolders",
        # Renamed Level 2 fuels (id -> new label). Changed only through the Evidence actions.
        "evidenceLevel2Names",
        # The user's categories of the Requests tree. Changed only through the request-category actions.
        "requestCategories",
        # PRO-20: the facility share list's Accept on Methodology review (consolidation_basis.accept_record). Changed
        # only through that Accept.
        "facilityShares",
        # PRO-121: the reviewer's edits of the suggested facility list, and which list was accepted
        "facilityDraft",
        "facilityList",
        # PRO-97: the calculation lines the company's documents show (services/line_plan.py). Written only by the
        # line-suggestion actions, under their own size cap.
        "calculationLines",
        # PRO-97: the keys of deleted lines a reviewer had named, so none is given out again. Written only by the
        # Evidence actions.
        "retiredLineKeys",
    }
)
# Settings the Evidence actions own: a save through Setup never writes, drops or brings back any of them.
ACTION_OWNED_SETTINGS = ("evidenceLines", "evidenceFolders", "evidenceLevel2Names", "requestCategories",
                         "facilityShares", "facilityList", "calculationLines", "retiredLineKeys")
MAX_SETTINGS_BYTES = 64 * 1024
# PRO-121: the facility list and the reviewer's edits of the suggested one each have their own cap, apart from the 64 KB.
FACILITY_SETTINGS = ("facilities", facility_list.DRAFT_KEY)
FACILITY_LIST_TOO_LARGE = {"code": "facility_list_too_large",
                           "message": "The facility list is over the size limit, so it can't be saved."}
# a cheap guard before the setup keys are processed
MAX_SETTINGS_PRECHECK_BYTES = 1024 * 1024 + len(FACILITY_SETTINGS) * facility_list.MAX_LIST_BYTES
_NOT_FOUND = HTTPException(status_code=404, detail="Engagement not found.")


def _clean_name(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("must not be blank")
    return value


def _check_settings(value: dict[str, Any]) -> dict[str, Any]:
    # The reviewers' lines change only through the Evidence actions (api/evidence_actions.py), which
    # lock the engagement, check the line and write an audit event. Whatever a save sends for them is
    # dropped here, so a stale Setup autosave can never delete, rename or bring back a line.
    value = {k: v for k, v in value.items() if k not in ACTION_OWNED_SETTINGS}
    unknown = sorted(set(value) - SETTINGS_KEYS)
    if unknown:
        raise ValueError(f"unknown settings: {', '.join(unknown)}")
    if len(json.dumps(value)) > MAX_SETTINGS_PRECHECK_BYTES:  # the real 64 KB cap runs after _prepare_settings
        raise ValueError("settings are too large")
    if "recalculation" in value:
        validate_recalculation_settings(value["recalculation"])
    if "facilities" in value:
        validate_facilities(value["facilities"])
    if value.get("facilityDraft") is not None:
        draft = value["facilityDraft"]
        if not isinstance(draft, dict) or not isinstance(draft.get("signature"), str):
            raise ValueError("facilityDraft must hold the suggested list's signature and facilities")
        validate_facilities(draft.get("facilities"))
        removed = draft.get("removed", [])
        if not isinstance(removed, list) or not all(isinstance(key, str) for key in removed):
            raise ValueError("facilityDraft.removed must be a list of names")
    if "outOfScopeDataPoints" in value:
        validate_out_of_scope(value["outOfScopeDataPoints"])
    return value


def _check_typed_units(settings: dict[str, Any], stored: dict[str, Any] | None) -> None:
    if drops_a_typed_unit(settings.get("recalculation"), (stored or {}).get("recalculation")):
        raise HTTPException(status_code=422, detail=UNREADABLE_UNIT)


def _check_period(start: date | None, end: date | None) -> None:
    if start and end and end < start:
        raise ValueError("reporting_period_end must not be before reporting_period_start")


PERIOD_REQUIRED_MESSAGE = "A reporting period (start and end date) is required."


def _period_required() -> HTTPException:
    return HTTPException(status_code=422, detail={"code": "reporting_period_required",
                                                  "message": PERIOD_REQUIRED_MESSAGE})


class EngagementCreate(BaseModel):
    name: str = Field(max_length=200)
    client_name: str | None = Field(default=None, max_length=200)
    reporting_period_start: date | None = None
    reporting_period_end: date | None = None
    settings: dict[str, Any] = Field(default_factory=dict)

    _name = field_validator("name")(_clean_name)
    _settings = field_validator("settings")(_check_settings)

    @model_validator(mode="after")
    def _period(self) -> "EngagementCreate":
        _check_period(self.reporting_period_start, self.reporting_period_end)
        return self


class EngagementUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    client_name: str | None = Field(default=None, max_length=200)
    reporting_period_start: date | None = None
    reporting_period_end: date | None = None
    status: Literal["active", "archived"] | None = None
    settings: dict[str, Any] | None = None
    # PRO-121: the ``facilities_rev`` of the engagement the save's facility changes were made from
    facilities_rev: str | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, value: str | None) -> str | None:
        if value is None:
            raise ValueError("must not be null")
        return _clean_name(value)

    @field_validator("status")
    @classmethod
    def _status(cls, value: str | None) -> str | None:
        if value is None:
            raise ValueError("must not be null")
        return value

    @field_validator("settings")
    @classmethod
    def _settings(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        if value is None:
            raise ValueError("must not be null")
        return _check_settings(value)


def _out(row: dict[str, Any]) -> "EngagementResponse":
    """The engagement as the API answers: old settings shapes read as the new ones (BE-1)."""

    settings = present_settings(row.get("settings"), row["id"])
    if settings:
        settings = {k: v for k, v in settings.items() if k != engagement_service.LINES_BEFORE}
    missing = row.get("reporting_period_start") is None or row.get("reporting_period_end") is None
    open_items = [{"code": "reporting_period_missing", "message": PERIOD_REQUIRED_MESSAGE}] if missing else []
    return EngagementResponse(**{**row, "settings": settings, "setup_open_items": open_items,
                                 "facilities_rev": facility_list.rev_of(row.get("settings")), "enabledCategories": category_lock.enabled_categories(settings),
                                 "categories": category_lock.categories_view(settings)})


async def _out_with_portal(db: AsyncSession, row: dict[str, Any]) -> "EngagementResponse":
    """``_out`` plus each client contact's derived ``portal`` status (BE-8): read from the memberships, never stored."""

    out = _out(row)
    await client_portal_service.attach_portal(db, {"id": out.id, "settings": out.settings})
    return out


class EngagementResponse(BaseModel):
    id: uuid.UUID
    org_id: uuid.UUID
    name: str
    client_name: str | None
    reporting_period_start: date | None
    reporting_period_end: date | None
    status: str
    settings: dict[str, Any]
    # BE-14: the emission category lock (null = every category enabled) and the derived list the page draws
    enabledCategories: list[str] | None = None
    categories: list[dict[str, Any]] = Field(default_factory=list)
    # BE-15a: what Setup still needs ("reporting_period_missing" while either date is empty)
    setup_open_items: list[dict[str, str]] = Field(default_factory=list)
    # PRO-121: the version of the facility box (its list, the edits of a waiting one, its Accept); a save that changes it
    # sends back the one it was made from
    facilities_rev: str = ""
    # why facility changes in this save were not taken (null: they were, or there were none)
    facilities_not_saved: str | None = None
    created_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class EngagementListResponse(BaseModel):
    items: list[EngagementResponse]


class SetupEntryHTTPException(HTTPException):
    """A 422 whose ``detail`` is the code, with the list entry it is about beside it (DA-9): the body is
    ``{"detail": code, "entry": {"list", "index", "id"}}`` (see ``setup_entry_error_handler``)."""

    def __init__(self, code: str, entry: dict[str, Any]) -> None:
        super().__init__(status_code=422, detail=code)
        self.entry = entry


async def setup_entry_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, SetupEntryHTTPException)
    return JSONResponse(status_code=422, content={"detail": exc.detail, "entry": exc.entry},
                        headers=getattr(exc, "headers", None))


SCOPE3_NOT_AVAILABLE_MESSAGE = ("Scope 3 is not available yet. Sustentra calculates Scope 1 and Scope 2 only, "
                                "so the data scope cannot include Scope 3.")
ALLOWED_DATA_SCOPE = "Scope 1 & 2"
DATA_SCOPE_INVALID_MESSAGE = 'The data scope must be "Scope 1 & 2".'
# Anything that names a third scope, in any spelling: a 3 in any script (NFKC folds full-width digits), "three", "III".
_SCOPE3_RE = re.compile(r"\b(three|iii)\b|\d", re.IGNORECASE)


def _names_scope3(value: str) -> bool:
    folded = unicodedata.normalize("NFKC", value)
    return any(m.group(0) == "3" or m.group(0).lower() in ("three", "iii") for m in _SCOPE3_RE.finditer(folded))


def _check_data_scope(settings: dict[str, Any], stored: dict[str, Any] | None) -> None:
    """R-6 (M8): ``dataScope`` is exactly "Scope 1 & 2" (Scope 3 does not exist yet), or the value the engagement
    already stored, unchanged (the screen sends the whole settings back on every autosave: stored data is not touched).
    Anything else is 422: ``scope3_not_available`` when it names a third scope, else ``data_scope_invalid``."""

    if "dataScope" not in settings:
        return
    value = settings["dataScope"]
    if isinstance(value, str):
        if value == ALLOWED_DATA_SCOPE or (isinstance(stored, dict) and stored.get("dataScope") == value):
            return
        if _names_scope3(value):
            raise HTTPException(status_code=422, detail={"code": "scope3_not_available",
                                                         "message": SCOPE3_NOT_AVAILABLE_MESSAGE})
    raise HTTPException(status_code=422, detail={"code": "data_scope_invalid", "message": DATA_SCOPE_INVALID_MESSAGE})


async def _prepare_settings(db: AsyncSession, settings: dict[str, Any], org_id: Any,
                            stored: dict[str, Any] | None = None, engagement_id: Any = "") -> dict[str, Any]:
    _check_data_scope(settings, stored)
    try:
        out = await prepare_setup_settings(db, settings, org_id, stored, engagement_id)
    except SetupSettingsError as exc:
        if exc.entry is not None:
            raise SetupEntryHTTPException(exc.code, exc.entry) from exc
        raise HTTPException(status_code=422, detail=exc.code) from exc
    if any(facility_list.size_of(out.get(key)) > facility_list.MAX_LIST_BYTES for key in FACILITY_SETTINGS):
        raise HTTPException(status_code=422, detail=FACILITY_LIST_TOO_LARGE)
    # The 64 KB cap is checked on what will be stored (ids, mirrors and flags included).
    if settings_too_large(out):
        raise HTTPException(status_code=422, detail="settings_too_large")
    return out


def settings_too_large(settings: dict[str, Any]) -> bool:
    """Whether the settings are over the 64 KB cap (without what the actions own and the facility list)."""

    uncounted = (*ACTION_OWNED_SETTINGS, *FACILITY_SETTINGS)
    return len(json.dumps({k: v for k, v in settings.items() if k not in uncounted})) > MAX_SETTINGS_BYTES


def _changed_keys(before: dict[str, Any] | None, after: dict[str, Any] | None) -> list[str]:
    """Names of the settings keys a save added, removed or changed (never their values)."""

    before, after = before or {}, after or {}
    return sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))


async def _audit(db: AsyncSession, request: Request, user: CurrentUser, event: str, row: dict, fields: list[str],
                 changed_keys: list[str] | None = None) -> None:
    await write_audit_event(
        db,
        event,
        org_id=row["org_id"],
        actor_user_id=user.id,
        actor_role=user.role,
        target_type="engagement",
        target_id=str(row["id"]),
        request_id=getattr(request.state, "request_id", None),
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
        # names only, never values
        metadata={"fields": fields} if changed_keys is None else {"fields": fields, "changedKeys": changed_keys},
    )


async def _visible(db: AsyncSession, engagement_id: str, user: CurrentUser) -> dict[str, Any]:
    row = await engagement_service.get_engagement(db, engagement_id)
    # RLS already hides other orgs' rows; the check below is the belt to its braces.
    if row is None or (not user.is_provider and str(row["org_id"]) != str(user.org_id)):
        raise _NOT_FOUND
    # BE-9: an org member sees only the engagements they are a member of (404, never 403).
    await require_engagement_access(db, user, row["id"])
    return row


async def require_open_engagement(
    engagement_id: str,
    user: CurrentUser = Depends(s1_writer),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    """Dependency for routes that add documents to an engagement: it must exist in the
    caller's org (404 otherwise, like every cross-org S1 lookup) and be active (409)."""

    row = await _visible(db, engagement_id, user)
    if row["status"] != "active":
        raise HTTPException(status_code=409, detail="Engagement is archived.")
    return row


def _give_group_ids(settings: dict[str, Any] | None, stored: dict[str, Any] | None) -> None:
    """Every vehicle group of a save has a ``group_id``: the one it has, or a new one the server makes."""

    recalculation = (settings or {}).get("recalculation")
    if isinstance(recalculation, dict) and isinstance(recalculation.get("vehicle_groups"), list):
        before = (stored or {}).get("recalculation")
        settings["recalculation"] = {  # type: ignore[index]
            **recalculation,
            "vehicle_groups": assign_group_ids(recalculation["vehicle_groups"],
                                               before.get("vehicle_groups") if isinstance(before, dict) else None)}


def _check_line_anchors(settings: dict[str, Any] | None, current: dict[str, Any] | None) -> None:
    """New reviewer lines must sit on a facility or vehicle group in the same settings (422 otherwise)."""

    lines = (settings or {}).get("evidenceLines")
    if not lines:
        return
    stored = {str(line.get("key")) for line in ((current or {}).get("settings") or {}).get("evidenceLines") or []
              if isinstance(line, dict)}
    recalculation = (settings or {}).get("recalculation")
    groups = recalculation.get("vehicle_groups") if isinstance(recalculation, dict) else None
    try:
        check_new_lines(lines, stored_keys=stored, facilities=setup_facilities(settings),
                        vehicle_groups=[g for g in groups or [] if isinstance(g, dict)])
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


async def _reject_system_lines(db: AsyncSession, current: dict[str, Any], settings: dict[str, Any] | None,
                               user: CurrentUser) -> None:
    """settings["evidenceLines"] holds the reviewers' own lines only: a line the system already
    makes (a level 2 with documents, at a Setup facility or vehicle group) cannot be added to it.
    Lines already stored are left alone, so saving other settings never fails over an old line."""

    added = [line["key"] for line in (settings or {}).get("evidenceLines") or []]
    added = [key for key in added if key not in {line.get("key") for line in
                                                 (current.get("settings") or {}).get("evidenceLines") or []}]
    if not added:
        return
    from backend.app.api import evidence_tree  # imports this module, so not at the top
    from backend.app.api.s1_access import can_see

    decisions = await evidence_tree.document_decisions(db, current)
    system = evidence_tree.system_line_keys({**current, "settings": settings}, lambda r: can_see(r, user), decisions)
    clash = [key for key in added if key in system]
    if clash:
        raise HTTPException(
            status_code=422,
            detail=f"{clash[0]} is a line the system already creates for this engagement, so it can't be added "
                   "as your own. Use the existing line.")


@router.get("/engagements", response_model=EngagementListResponse)
async def list_engagements(
    include_archived: bool = Query(False),
    org_id: uuid.UUID | None = Query(None, description="provider_admin only: one org's engagements"),
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> EngagementListResponse:
    scope = org_id if user.is_provider else user.org_id
    # BE-9: an org member's list holds only their engagements (one query, no per-row lookups).
    if not (user.is_provider or user.role in ("org_admin", "org_member")):
        return EngagementListResponse(items=[])  # an allow-list: any other role sees nothing here
    rows = await engagement_service.list_engagements(
        db, include_archived=include_archived, org_id=scope,
        member_user_id=user.id if user.role == "org_member" else None)
    return EngagementListResponse(items=[await _out_with_portal(db, row) for row in rows])


@router.post("/engagements", response_model=EngagementResponse, status_code=201)
async def create_engagement(
    payload: EngagementCreate,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> EngagementResponse:
    assert user.org_id is not None  # s1_writer excludes provider_admin
    _check_typed_units(payload.settings, None)
    settings = await _prepare_settings(
        db, {k: v for k, v in payload.settings.items() if k != facility_list.ACCEPTED_KEY}, user.org_id)
    _give_group_ids(settings, None)
    row = await engagement_service.create_engagement(
        db,
        org_id=user.org_id,
        created_by=user.id,
        name=payload.name,
        client_name=payload.client_name,
        reporting_period_start=payload.reporting_period_start,
        reporting_period_end=payload.reporting_period_end,
        settings=settings,
    )
    await _audit(db, request, user, "engagement_created", row, sorted(payload.model_fields_set),
                 sorted(settings))
    if user.role == "org_member":  # BE-9: the creator can see what they made
        await engagement_member_service.add_member(
            db, org_id=user.org_id, engagement_id=row["id"], user_id=user.id, added_by=user.id)
        await write_audit_event(
            db, "engagement_member_added", org_id=row["org_id"], actor_user_id=user.id, actor_role=user.role,
            target_type="engagement", target_id=str(row["id"]), request_id=getattr(request.state, "request_id", None),
            ip_address=request.client.host if request.client else None, user_agent=request.headers.get("user-agent"),
            metadata={"user_id": str(user.id), "access": "member", "reason": "creator"})
    return _out(row)


@router.get("/engagements/{engagement_id}", response_model=EngagementResponse)
async def get_engagement(
    engagement_id: str,
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> EngagementResponse:
    return await _out_with_portal(db, await _visible(db, engagement_id, user))


@router.patch("/engagements/{engagement_id}", response_model=EngagementResponse)
async def update_engagement(
    engagement_id: str,
    payload: EngagementUpdate,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> EngagementResponse:
    current = await _visible(db, engagement_id, user)
    changes = payload.model_dump(exclude_unset=True)
    made_from = changes.pop("facilities_rev", None)
    if "settings" in changes:  # the evidence actions change lines too: take turns, and keep the lines they saved
        current = await engagement_service.lock_engagement(db, engagement_id) or current
        changes["settings"] = {k: v for k, v in changes["settings"].items() if k not in ACTION_OWNED_SETTINGS}
        for kept_key in ACTION_OWNED_SETTINGS:
            kept = (current.get("settings") or {}).get(kept_key)
            if kept is not None:
                changes["settings"][kept_key] = kept
    start = changes.get("reporting_period_start", current["reporting_period_start"])
    end = changes.get("reporting_period_end", current["reporting_period_end"])
    # BE-15a: legacy-tolerant, as BE-1. An old engagement with no period stays editable (an unchanged null passes);
    # only clearing a period that is set is refused.
    for field in ("reporting_period_start", "reporting_period_end"):
        if field in changes and changes[field] is None and current[field] is not None:
            raise _period_required()
    try:
        _check_period(start, end)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not changes:
        return await _out_with_portal(db, current)
    not_saved = False
    if "settings" in changes:
        _check_typed_units(changes["settings"], current.get("settings"))
        changes["settings"], not_saved = facility_list.merge_save(changes["settings"], current.get("settings"), made_from)
        changes["settings"] = await _prepare_settings(db, changes["settings"], current["org_id"],
                                                      current.get("settings"), current["id"])
    _give_group_ids(changes.get("settings"), current.get("settings"))
    row = await engagement_service.update_engagement(db, current["id"], changes)
    event = "engagement_archived" if changes.get("status") == "archived" else "engagement_updated"
    changed = _changed_keys(current.get("settings"), row.get("settings")) if "settings" in changes else []
    # B-7: log what a save really changed. The Setup autosaves the whole form, so most saves change nothing
    # (no event) or one field (only that field is named).
    really = sorted(k for k in changes if (bool(changed) if k == "settings" else current.get(k) != row.get(k)))
    if event == "engagement_archived":
        await _audit(db, request, user, event, row, sorted(changes), changed)
    elif really:
        await _audit(db, request, user, event, row, really, changed if "settings" in really else None)
    if "settings" in changes:  # BE-8: a contact removed from Setup, or given another email, loses its portal access
        await client_portal_service.revoke_changed_contacts(
            db, row, current.get("settings"), row.get("settings"), user,
            {"request_id": getattr(request.state, "request_id", None),
             "ip_address": request.client.host if request.client else None,
             "user_agent": request.headers.get("user-agent")})
    out = await _out_with_portal(db, row)
    return out.model_copy(update={"facilities_not_saved": facility_list.NOT_SAVED}) if not_saved else out
