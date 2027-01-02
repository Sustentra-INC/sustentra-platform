"""PRO-198: the fields a person fills on Findings and conclusions. One ``workpaper_items`` row (kind ``findings_field``,
migration 0067) per engagement and field: ``{"value", "version", "by", "at"}``.

A save names the version it was written over. When someone else saved in between, nothing is written and the caller is
given what is there, so neither person's text is lost. Sending what is already stored again is not a conflict (a save
whose answer was lost is retried) and does not move who or when."""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import CurrentUser
from backend.app.services import engagement_service, request_service, workpaper_item_service

KIND = "findings_field"
TEXT_FIELDS = (
    "materiality_notes",
    "methodology_summary", "methodology_inventory_boundary", "methodology_method", "methodology_base_year",
    "verification_observations", "significant_judgment", "limitations", "subsequent_events", "conclusions",
)
NUMBER_FIELDS = ("corrected_location", "uncorrected_location", "corrected_market", "uncorrected_market")
FIELDS = TEXT_FIELDS + NUMBER_FIELDS
MAX_TEXT = 20_000
MAX_NUMBER = 30
# Thousands separators only where they belong, so "1,5" is refused rather than read as 15.
_NUMBER = re.compile(r"-?([0-9]{1,3}(,[0-9]{3})+|[0-9]+)(\.[0-9]+)?")


class FieldRefused(Exception):
    def __init__(self, status: int, code: str, current: dict[str, Any] | None = None) -> None:
        super().__init__(code)
        self.status, self.code, self.current = status, code, current


def clean_value(field: str, value: str) -> str:
    """The value as it is stored: text exactly as typed; a number without separators, or "" when cleared."""

    if field not in FIELDS:
        raise FieldRefused(422, "invalid_field")
    try:
        value.encode("utf-8")  # a lone surrogate passes the JSON parser and cannot be stored
    except UnicodeEncodeError:
        raise FieldRefused(422, "invalid_value") from None
    if "\x00" in value:
        raise FieldRefused(422, "invalid_value")
    if field in NUMBER_FIELDS:
        number = value.strip().replace("\u2212", "-")
        if not number:
            return ""
        if len(number) > MAX_NUMBER or not _NUMBER.fullmatch(number):
            raise FieldRefused(422, "invalid_number")
        return number.replace(",", "")
    if len(value) > MAX_TEXT:
        raise FieldRefused(422, "value_too_long")
    return value


def _item(field: str, payload: Mapping[str, Any] | None) -> dict[str, Any]:
    stored = payload or {}
    return {"field": field, "value": stored.get("value", ""), "version": stored.get("version", 0),
            "updated_by": stored.get("by"), "updated_at": stored.get("at")}


async def list_fields(db: AsyncSession, engagement_id: uuid.UUID) -> list[dict[str, Any]]:
    """The fields somebody has saved, in the page's order."""

    rows = {r["item_key"]: r["payload"] for r in await workpaper_item_service.list_items(db, engagement_id, KIND)}
    return [_item(field, rows[field]) for field in FIELDS if field in rows]


async def save_field(db: AsyncSession, engagement: Mapping[str, Any], user: CurrentUser, *, field: str, value: str,
                     base_version: int) -> tuple[dict[str, Any], bool]:
    """The field after the save, and whether anything was written."""

    cleaned = clean_value(field, value)
    locked = await engagement_service.lock_engagement(db, str(engagement["id"]))  # two first saves cannot both win
    if locked is None:  # pragma: no cover
        raise FieldRefused(404, "engagement_not_found")
    if locked["status"] != "active":
        raise FieldRefused(409, "engagement_archived")
    rows = await workpaper_item_service.get_items(db, engagement["id"], KIND, [field], for_update=True)
    current = _item(field, rows[0]["payload"] if rows else None)
    if current["value"] == cleaned:
        return current, False
    if current["version"] != base_version:
        raise FieldRefused(409, "field_changed", current)
    payload = {"value": cleaned, "version": current["version"] + 1, "by": request_service.actor_of(user).name,
               "at": request_service.stamp(datetime.now(timezone.utc))}
    await workpaper_item_service.save_item(
        db, org_id=engagement["org_id"], engagement_id=engagement["id"], kind=KIND, item_key=field,
        payload=payload, user_id=user.id)
    return _item(field, payload), True
