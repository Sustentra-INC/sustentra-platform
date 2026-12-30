"""Methodology review values the engagement already knows (no AI, no cost).

Setup holds the reporting period and the data scope; the supporting documents show which emission categories have
evidence and which facilities the company lists as out of scope. This module turns that into suggestions on the Methodology review fields, through the same
suggestion mechanism the AI read uses (``methodology_review.with_suggestion``): a suggestion is only a proposal, the
reviewer still accepts, edits or rejects it, and a field a reviewer decided is never touched.

Origins (``suggestion.origin``), shown to the reviewer as "From Engagement setup" / "From supporting documents", never
with the AI marker:

    setup     reporting_period, scopes:covered
    evidence  category:scope1:{stationary,mobile,fugitive}, category:{location,market}:{electricity,heating,steam,cooling}
              "Yes" (included) when at least one supporting document is placed in the category; the documents are
              listed on the suggestion (``documents``, at most ``MAX_DOCUMENTS``, and ``documents_total``).
              exclusion:boundary: the facilities the company's documents list as out of scope, each with the
              company's reason when it gave one.

Rules of ``refresh``: a field with an AI or rules suggestion keeps it; a field a reviewer decided (accepted, edited or
rejected) is never changed; a suggestion of this module is rewritten when what it came from changed and removed when
nothing supports it any more (only while still pending). A value is never silently changed once accepted: if Setup
changes afterwards the accepted value stays and the page has no "changed" prompt for it yet.

Pure functions plus ``refresh``, which saves under a row lock. The caller (``api/methodology_review``) loads the
engagement and the placed documents.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.services import category_lock, workpaper_item_service
from backend.app.services import methodology_review as rules
from backend.app.services.facility_list import excluded_text
from backend.app.services.request_service import stamp

ORIGIN_SETUP = "setup"
ORIGIN_EVIDENCE = "evidence"
ORIGINS = (ORIGIN_SETUP, ORIGIN_EVIDENCE)
SETUP_LABEL = "Engagement setup"
EVIDENCE_LABEL = "Supporting documents"
MAX_DOCUMENTS = 5
YES = "Yes"

PERIOD_ID = "reporting_period"
SCOPES_ID = rules.SCOPES_ID
EXCLUSION_ID = "exclusion:boundary"

_SCOPE1_CATEGORIES = ("stationary", "mobile", "fugitive")
_PURCHASED = ("electricity", "heating", "steam", "cooling")
_DIGITS = re.compile(r"[123]")


def _as_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return rules.parse_iso_date(str(value)[:10]) if value else None


def _suggestion(value: Any, origin: str, **extra: Any) -> dict[str, Any]:
    return {"value": value, "origin": origin, "quote": "", "document_id": "", "file_name": "",
            "source_reference": None, **extra}


def _setup_value(engagement: Mapping[str, Any], field_id: str) -> Any:
    settings = engagement.get("settings") or {}
    if field_id == PERIOD_ID:
        start, end = _as_date(engagement.get("reporting_period_start")), _as_date(engagement.get("reporting_period_end"))
        return {"start": start.isoformat(), "end": end.isoformat()} if start and end and end >= start else None
    if field_id == SCOPES_ID:
        text = settings.get("dataScope")
        digits = set(_DIGITS.findall(text)) if isinstance(text, str) else set()
        options = [*(["Scope 1"] if "1" in digits else []), *(rules.SCOPE_2_BOTH if "2" in digits else [])]
        return [{"option": o, "wording": ""} for o in options] or None
    return None


def from_setup(engagement: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Field id -> suggestion for what Engagement setup already says. A field Setup leaves empty is not listed."""

    out: dict[str, dict[str, Any]] = {}
    for field_id, label in ((PERIOD_ID, "Reporting period"), (SCOPES_ID, "Data scope")):
        value = _setup_value(engagement, field_id)
        if value is not None:
            out[field_id] = _suggestion(value, ORIGIN_SETUP, **{"from": f"{SETUP_LABEL} · {label}"})
    return out


def placed_categories(loaded: Any, settings: Mapping[str, Any] | None) -> dict[str, list[dict[str, str]]]:
    """Field id -> the documents placed in that category (``[{document_id, file_name}]`` in document order), from the
    Evidence tree's loaded documents: a document counts where one of its places is a line of the category, or (Scope 1)
    the category's General folder. A locked category (not in scope for the engagement) and set-aside documents never
    count. Purchased energy is split by what the line buys (electricity, heating, steam, cooling) and counts for both
    the location-based and the market-based box."""

    locked = category_lock.locked_set(settings)
    found: dict[str, dict[str, str]] = {}

    def add(field_id: str, document_id: str, file_name: str) -> None:
        found.setdefault(field_id, {}).setdefault(document_id, file_name)

    for doc in loaded.docs:
        document_id = str(doc.document_id)
        file_name = str(doc.document.get("file_name") or "")
        for slot in doc.slots:
            category = category_lock.category_of_target(slot.target)
            if category is None or category in locked:
                continue
            if category in _SCOPE1_CATEGORIES:
                add(f"category:scope1:{category}", document_id, file_name)
            elif category == "purchased_energy":
                parts = slot.target.split(":")
                level2 = parts[2] if len(parts) >= 4 else ""
                if level2 in _PURCHASED:
                    add(f"category:location:{level2}", document_id, file_name)
                    add(f"category:market:{level2}", document_id, file_name)
    return {field_id: [{"document_id": d, "file_name": n} for d, n in docs.items()] for field_id, docs in found.items()}


def from_evidence(placed: Mapping[str, list[dict[str, str]]]) -> dict[str, dict[str, Any]]:
    """Field id -> an "Included" (Yes) suggestion for each category that has a document placed in it."""

    out: dict[str, dict[str, Any]] = {}
    for field_id, documents in placed.items():
        if documents:
            out[field_id] = _suggestion(YES, ORIGIN_EVIDENCE, **{"from": EVIDENCE_LABEL},
                                        documents=list(documents[:MAX_DOCUMENTS]), documents_total=len(documents))
    return out


def from_excluded(excluded: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """The facilities the company lists as out of scope, as a suggestion for the boundary exclusions."""

    if not excluded:
        return {}
    documents = list({str(e["source"].get("document_id") or ""):
                      {"document_id": str(e["source"].get("document_id") or ""),
                       "file_name": str(e["source"].get("file_name") or "")} for e in excluded}.values())
    return {EXCLUSION_ID: _suggestion(excluded_text(excluded), ORIGIN_EVIDENCE, **{"from": EVIDENCE_LABEL},
                                      documents=documents[:MAX_DOCUMENTS], documents_total=len(documents))}


def exclusions_of(record: Mapping[str, Any] | None) -> str | None:
    """The text of the boundary exclusions when ``refresh`` leaves it alone (a reviewer decided it, or the AI suggested
    it), so a facility it does not name is not left out unseen; None when ``refresh`` writes the excluded facilities."""

    if not record:
        return None
    status = rules.status_of(record)
    if record.get("removed"):
        return ""
    if status != rules.PENDING:  # a rejected item has no value: it names nobody
        return str((record.get("decision") or {}).get("value") or "")
    current = record.get("suggestion") or {}
    if not current or current.get("origin") in ORIGINS or current.get("value") == "Not detected":
        return None
    return str(current.get("value") or "")


def known(engagement: Mapping[str, Any], placed: Mapping[str, list[dict[str, str]]],
          excluded: Sequence[Mapping[str, Any]] = ()) -> dict[str, dict[str, Any]]:
    return {**from_setup(engagement), **from_evidence(placed), **from_excluded(excluded)}


def _same(a: Mapping[str, Any] | None, b: Mapping[str, Any] | None) -> bool:
    keys = ("value", "origin", "from", "documents", "documents_total")
    return bool(a) and bool(b) and all((a or {}).get(k) == (b or {}).get(k) for k in keys)


async def refresh(db: AsyncSession, engagement: Mapping[str, Any], user_id: Any, wanted: Mapping[str, dict[str, Any]],
                  now: datetime | None = None, evidence: bool = True) -> list[str]:
    """Put ``wanted`` (see ``known``) on the engagement's fields and take back what nothing supports any more. Returns
    the ids of the fields changed. Only a field still pending is written; one with an AI or rules suggestion keeps it.
    ``evidence`` False: the documents could not be read, so a suggestion made from them is left as it is."""

    now = now or datetime.now(UTC)
    items = {row["item_key"]: row["payload"]
             for row in await workpaper_item_service.list_items(db, engagement["id"], rules.KIND)}

    # Bills alone never say a box's category is included when Scopes covered leaves that box's scope out (sheet rows 11
    # to 13): no suggestion is made there, and one made before is taken back. It returns if the scope does.
    wanted = {field_id: s for field_id, s in wanted.items()
              if s.get("origin") != ORIGIN_EVIDENCE or rules.box_shown(rules.box_of_field(field_id) or "", items)}

    def mine(record: Mapping[str, Any] | None) -> bool:
        origin = ((record or {}).get("suggestion") or {}).get("origin")
        return origin == ORIGIN_SETUP or (origin == ORIGIN_EVIDENCE and evidence)

    def stands(current: Mapping[str, Any] | None, field_id: str) -> bool:
        """An AI or rules suggestion that keeps its place. An AI "Not detected" does not stand against a Yes from the
        documents placed in the category (a decided value is never reached here: only pending fields are looked at)."""

        if not current or current.get("origin") in ORIGINS:
            return False
        return not (current.get("value") == "Not detected" and wanted.get(field_id, {}).get("origin") == ORIGIN_EVIDENCE)

    def plan(field_id: str, record: Mapping[str, Any] | None, stamp_text: str) -> dict[str, Any] | None:
        """The record to save for the field, or None when nothing changes."""

        field = rules.catalog_field(field_id)
        assert field is not None
        record = record or rules.new_record(field_id)
        if rules.status_of(record) != rules.PENDING or record.get("removed"):
            return None
        current = record.get("suggestion")
        if stands(current, field_id):
            return None
        if field_id in wanted:
            try:
                updated = rules.with_suggestion(record, field, {**wanted[field_id], "suggested_at": stamp_text})
            except rules.MethodologyInvalid:
                return None
            return None if current and _same(current, updated["suggestion"]) else updated
        if not current:
            return None
        return {**{k: v for k, v in record.items() if k != "suggestion"}, "suggestion": None}

    candidates = sorted({field_id for field_id in wanted if rules.catalog_field(field_id) is not None}
                        | {field_id for field_id, record in items.items()
                           if field_id not in wanted and rules.catalog_field(field_id) is not None and mine(record)})
    # Work out the changes first, from the list read above; only the fields that change are locked.
    todo = [f for f in candidates if plan(f, items.get(f), stamp(now)) is not None]
    if not todo:
        return []
    for field_id in todo:  # a missing row is created (never replaced), in key order
        await workpaper_item_service.insert_item(
            db, org_id=engagement["org_id"], engagement_id=engagement["id"], kind=rules.KIND, item_key=field_id,
            payload=rules.new_record(field_id), user_id=user_id)
    # ONE lock, in key order (the same order the box Accept and the AI store lock in), then look again: a reviewer may
    # have decided a field since the list was read.
    locked = await workpaper_item_service.get_items(db, engagement["id"], rules.KIND, todo, for_update=True)
    changed: list[str] = []
    for row in sorted(locked, key=lambda r: r["item_key"]):
        updated = plan(row["item_key"], row["payload"], stamp(now))
        if updated is None:
            continue
        await workpaper_item_service.update_payload(db, engagement["id"], rules.KIND, row["item_key"], updated, user_id)
        changed.append(row["item_key"])
    return changed
