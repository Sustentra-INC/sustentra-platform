"""The due-date hand-over (sheet "Requests", B14, B15 and C14): from the Due date, what is still missing of a sent
Inquiry line becomes ONE draft request that a person reviews and sends. Nothing here sends or emails anything.

* Only after the Due date has ended for everyone (below).
* Exactly once per line: the line is locked, the request's id is made from the line's (``ASK-INQ-<line>``) and stored on
  the line. Two syncs at once, or a restart, meet the same row.
* Documents first: a line that is Done gets no draft. A draft nobody has sent or edited is taken back when the documents
  arrive (kept, in no list), brought back if they stop covering the line, and follows what is still missing.
* Mark complete takes back an unsent draft the same way: one a person edited is their work and stays in Requests.
* A sent request is never changed here. It moves to Review when the client uploads on the line (``api/portal.py``).

A line is overdue once its Due date has ended in ``DUE_ZONE``, the westernmost US time zone (American Samoa, UTC-11, no
summer time): a line due 5 January is not "still missing" on the evening of 4 January anywhere in the US. An engagement
has no time zone of its own to use instead.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.services import inquiry_coverage as coverage
from backend.app.services import inquiry_service as inquiry
from backend.app.services import request_service as rs
from backend.app.services import request_tree_service as rts
from backend.app.services import workpaper_item_service as items
from backend.app.services.audit_log import write_audit_event

DUE_ZONE = timezone(timedelta(hours=-11))  # a fixed offset: needs no time zone database
ASK = "ask"
PREFIX = "ASK-INQ-"


def today(at: datetime | None = None) -> date:
    """The date still running somewhere in the US: a Due date before it has ended."""

    return (at or datetime.now(UTC)).astimezone(DUE_ZONE).date()


def request_id_of(line_id: str) -> str:
    return PREFIX + line_id


async def removed_drafts(db: AsyncSession, engagement_id: Any) -> set[str]:
    found = await db.execute(text(
        f"SELECT item_key FROM workpaper_items WHERE engagement_id = :e AND kind = :k AND payload ? '{rs.REMOVED_DRAFT}'"),
        {"e": engagement_id, "k": ASK})
    return {str(key) for key in found.scalars()}


def _words(row: Mapping[str, Any], missing: str) -> tuple[str, str]:
    """(title, what is needed), in the sheet's words."""

    title = f"{row['document']}, {missing}" if missing else row["document"]
    need = f"Please send the {row['document']}"
    if row["facility"]:
        need += f" for {row['facility']}"
    if missing:
        need += f", {missing}"
    return title[:300], (need + ".")[:2000]


async def _untouched(db: AsyncSession, engagement_id: Any, stored: Mapping[str, Any]) -> bool:
    """No person has saved the draft or added to its thread since it was made."""

    if stored["updated_by"] is not None:
        return False
    found = await db.execute(text("SELECT 1 FROM request_replies WHERE engagement_id = :e AND ask_id = :a LIMIT 1"),
                             {"e": engagement_id, "a": stored["item_key"]})
    return found.first() is None


async def _draft_of(db: AsyncSession, engagement_id: Any, key: str) -> dict[str, Any] | None:
    rows = await items.get_items(db, engagement_id, ASK, [key], for_update=True)
    return rows[0] if rows else None


async def _write(db: AsyncSession, engagement_id: Any, key: str, ask: dict[str, Any]) -> None:
    await items.update_payload(db, engagement_id, ASK, key, ask, None)  # no user: a system write is not an edit


async def take_back(db: AsyncSession, engagement_id: Any, row: Mapping[str, Any]) -> bool:
    """The line's unsent draft leaves the lists, unless a person edited it. The record stays."""

    stored = await _draft_of(db, engagement_id, row["request_id"]) if row["request_id"] else None
    if stored is None:
        return False
    ask = stored["payload"]
    if ask.get("state") != rs.NOT_YET_SENT or not await _untouched(db, engagement_id, stored):
        return False
    await _write(db, engagement_id, stored["item_key"],
                 {**ask, "state": rs.WITHDRAWN, rs.REMOVED_DRAFT: True})
    return True


async def _actor(db: AsyncSession, line_id: str) -> tuple[rs.Actor, str, Any]:
    """Who sent the line: the draft is raised in their name, so the client's answer reaches them."""

    found = (await db.execute(text(
        "SELECT u.id, u.email, u.role, u.first_name, u.last_name FROM inquiry_lines l JOIN users u ON u.id = l.sent_by "
        "WHERE l.id::text = :id"), {"id": line_id})).mappings().one()
    name = " ".join(p for p in (found["first_name"], found["last_name"]) if p) or found["email"]
    return rs.Actor(user_id=str(found["id"]), name=name, login=found["email"]), found["role"], found["id"]


async def _make(db: AsyncSession, engagement: Mapping[str, Any], row: Mapping[str, Any], missing: str) -> None:
    key = request_id_of(row["id"])
    actor, role, user_id = await _actor(db, row["id"])
    title, need = _words(row, missing)
    category = str(row["category_key"] or "")
    contact = row["contact_id"] if row["contact_id"] in inquiry.contacts(engagement) else None
    ask = rs.new_ask(key, {
        "type": "missing_document", "whatIsNeeded": need,
        **({"category": category} if _is_node(engagement, category) else {}),
        **({"client_contacts": [contact]} if contact else {}),
        "source": {"origin": "inquiry", "itemLabel": title, "facilityName": row["facility"] or None,
                   "period": missing or None},
    }, actor, datetime.now(UTC))
    ask["source"]["inquiryLineId"] = row["id"]
    made = await items.insert_item(db, org_id=engagement["org_id"], engagement_id=engagement["id"], kind=ASK,
                                   item_key=key, payload=ask, user_id=None)
    await inquiry.update(db, engagement["id"], row["id"], {"request_id": key})
    if made is not None:
        await write_audit_event(
            db, "request_created", org_id=engagement["org_id"], actor_user_id=user_id, actor_role=role,
            target_type="engagement", target_id=str(engagement["id"]),
            metadata={"ask_id": key, "type": "missing_document", "origin": "inquiry", "follow_up_of": None})


def _is_node(engagement: Mapping[str, Any], key: str) -> bool:
    """Whether the Requests tree has this folder (else the draft takes the tree's default)."""

    settings = engagement.get("settings")
    return bool(rts.KEY_SHAPE.match(key)) and rts.node_kind(key, rts.stored_categories(settings), settings) is not None


async def _follow(db: AsyncSession, engagement_id: Any, row: Mapping[str, Any], missing: str) -> None:
    """The line's draft, if nobody has touched it: back if it was taken back, and asking for what is missing now."""

    stored = await _draft_of(db, engagement_id, row["request_id"])
    if stored is None:
        return
    ask = stored["payload"]
    back = rs.removed_draft(ask)
    if not (back or ask.get("state") == rs.NOT_YET_SENT) or not await _untouched(db, engagement_id, stored):
        return
    title, need = _words(row, missing)
    wanted = {**ask, "state": rs.NOT_YET_SENT, "whatIsNeeded": need,
              "source": {**ask.get("source", {}), "itemLabel": title, "period": missing or None}}
    wanted.pop(rs.REMOVED_DRAFT, None)
    if wanted != ask:
        await _write(db, engagement_id, stored["item_key"], wanted)


async def sync(db: AsyncSession, engagement: Mapping[str, Any], found: Sequence[coverage.Arrival], sites: int,
               day: date | None = None) -> dict[str, int]:
    """Brings every sent line's draft up to date. ``found`` is what has arrived (``inquiry_coverage.arrivals``).
    Returns how many drafts were made and taken back. The caller commits."""

    day = day or today()
    made = removed = 0
    sent = [r for r in await inquiry.rows(db, engagement["id"]) if r["state"] == inquiry.SENT]
    for line_id in sorted(r["id"] for r in sent):  # one order, so two syncs never wait on each other in a circle
        try:
            row = await inquiry.locked(db, engagement["id"], line_id)
        except inquiry.InquiryError:
            continue
        seen = inquiry.view(row, {}, found, sites)
        gap = seen["status"] != inquiry.DONE and bool(seen["missing"] or not seen["received"])
        if seen["status"] == inquiry.DONE:
            removed += await take_back(db, engagement["id"], row)
        elif gap and row["due"] is not None and row["due"] < day:
            if row["request_id"]:
                await _follow(db, engagement["id"], row, seen["missing"] or "")
            else:
                await _make(db, engagement, row, seen["missing"] or "")
                made += 1
    return {"made": made, "removed": removed}
