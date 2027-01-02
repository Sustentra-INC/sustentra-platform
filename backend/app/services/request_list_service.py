"""The flat Requests list (Requests sheet, 29 Dec: B16, B17, B23, A35 rules 6 to 8), as pure functions.

Every request of the engagement is on exactly one of three tabs. Nothing is stored for it: the status, the tab and the
follow-up date are worked out from the request and its replies each time they are read, so there is no timer and
nothing is ever sent.

    state          latest reply   follow-up due   status      tab
    not_yet_sent   any            -               draft       review
    requested      client         -               pending     review
    requested      none / team    yes             pending     review
    requested      none / team    no              sent        awaiting
    resolved       any            -               closed      closed
    withdrawn      any            -               withdrawn   closed

A state this version does not know counts as closed, as in the tree.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import UTC, date, datetime, timedelta, tzinfo
from typing import Any, Final
from zoneinfo import ZoneInfo

from backend.app.services import calculation_lines as cl
from backend.app.services import request_conclusion
from backend.app.services import request_service as rs
from backend.app.services import request_tree_service as rts

REMINDER_DAYS = (1, 3, 7)  # "1 day / 3 days (default) / 1 week", or None for "Off"
DEFAULT_REMINDER_DAYS: Final = 3

TAB_REVIEW = "review"
TAB_AWAITING = "awaiting"
TAB_CLOSED = "closed"
TABS = (TAB_REVIEW, TAB_AWAITING, TAB_CLOSED)

# ``source.origin`` -> the sheet's "From". Anything else (older requests, raised on a document) is Supporting documents.
_FROM = {"inquiry": "inquiry", "methodology_row": "methodology_review", "calculation_line": "verification",
         "requests_tab": "requests"}
FROM_DEFAULT = "supporting_documents"


# --- the reminder -------------------------------------------------------------------------------
def reminder(days: int | None, actor: rs.Actor, at: datetime) -> dict[str, Any]:
    """What is stored: how many days (None: off), and when and by whom it was set."""

    return {"days": days, "setAt": rs.stamp(at), "setBy": actor.name}


def reminder_days(ask: Mapping[str, Any]) -> int | None:
    stored = ask.get("reminder")
    days = stored.get("days") if isinstance(stored, Mapping) else None
    return days if isinstance(days, int) and not isinstance(days, bool) and days in REMINDER_DAYS else None


def zone_of(name: str | None) -> tzinfo:
    """The viewer's IANA time zone (``America/Chicago``). UTC when it is missing or not one this server knows."""

    if not name or len(name) > 64:
        return UTC
    try:
        return ZoneInfo(name)
    except (KeyError, ValueError, OSError):  # unknown, not a zone name, or a folder of zones
        return UTC


def _day(stamp: Any, zone: tzinfo) -> date | None:
    """The day a ``stamp`` string falls on in ``zone``."""

    if not isinstance(stamp, str):
        return None
    try:
        at = datetime.fromisoformat(stamp)
        return (at if at.tzinfo is not None else at.replace(tzinfo=UTC)).astimezone(zone).date()
    except (ValueError, OverflowError):
        return None


def _last_event(ask: Mapping[str, Any], *kinds: str) -> str | None:
    history = ask.get("history")
    found = [e.get("at") for e in history if isinstance(e, Mapping) and e.get("kind") in kinds] \
        if isinstance(history, list) else []
    return max((t for t in found if isinstance(t, str)), default=None)


def follow_up_on(ask: Mapping[str, Any], activity: rs.Activity | None, zone: tzinfo = UTC) -> date | None:
    """The day the auditor is reminded: the later of our last message and the day the reminder was set, plus its days.
    Our messages are the send, a team reply (a chaser too) and a reopen. None when there is no reminder, the request
    is not with the client, or the client wrote last. Days are calendar days in ``zone``, so a clock change does not
    move them."""

    days = reminder_days(ask)
    if days is None or rs.status_of(ask, activity) != rs.AWAITING_CLIENT:
        return None
    act = activity or rs.NO_ACTIVITY
    times = [ask["reminder"].get("setAt"), _last_event(ask, "sent", "reopened"),
             act.last_reply_at if act.last_reply_kind == rs.TEAM else None]
    base = max((d for d in (_day(t, zone) for t in times) if d is not None), default=None)
    return base + timedelta(days=days) if base is not None else None


# --- status and tab -----------------------------------------------------------------------------
def status_and_tab(ask: Mapping[str, Any], activity: rs.Activity | None, today: date,
                   zone: tzinfo = UTC) -> tuple[str, str]:
    status = rs.status_of(ask, activity)
    if status == rs.DRAFT:
        return "draft", TAB_REVIEW
    if status == rs.AWAITING_REVIEW:
        return "pending", TAB_REVIEW
    if status == rs.AWAITING_CLIENT:
        due = follow_up_on(ask, activity, zone)
        return ("pending", TAB_REVIEW) if due is not None and today >= due else ("sent", TAB_AWAITING)
    return ("withdrawn" if ask.get("state") == rs.WITHDRAWN else "closed"), TAB_CLOSED


# --- the category column ------------------------------------------------------------------------
def needs_documents(asks: Iterable[Mapping[str, Any]], settings: Mapping[str, Any] | None) -> bool:
    """Whether any request's category depends on the Evidence data (a fuel, or the line its document is on)."""

    user_tabs = {e["key"]: e["tab"] for e in rts.stored_categories(settings)}
    for ask in asks:
        key = rts.key_of(ask)
        if key in user_tabs or key in rts.STATIC_KEYS:
            continue
        if key and rts.looks_like_verification_fuel_key(key):
            return True
        if rts.home_tab(ask, user_tabs) != "documents":
            continue
        source = rts.source_of(ask)
        if source.get("documentId") or source.get("lineKey") or (key and rts.looks_like_fuel_key(key)):
            return True
    return False


class Categories:
    """The node each request sits on, as the Requests tree places it, with the name the list shows."""

    def __init__(self, settings: Mapping[str, Any] | None, context: rts.DocumentContext | None) -> None:
        stored = rts.stored_categories(settings)
        self._context = context
        self._user_tabs = {e["key"]: e["tab"] for e in stored}
        self._nodes: dict[str, dict[str, str]] = {}
        for tab in rts.TABS:
            found = self._nodes[tab] = {}
            for node in rts.walk(rts.system_nodes(tab, context.lines if context is not None else None)):
                # A category's "Unassigned" folder is the category itself in a flat list.
                category = node["key"].partition(":")[0]
                found[node["key"]] = (cl.CATEGORY_LABEL[category] if node["kind"] == "general" else node["label"])
            found.update({e["key"]: e["label"] for e in stored if e["tab"] == tab})
            found[rts.root_key(tab)] = rts.ROOT_LABEL

    def of(self, ask: Mapping[str, Any]) -> dict[str, str]:
        tab = rts.home_tab(ask, self._user_tabs)
        nodes = self._nodes[tab]
        root = rts.ALIASES.get(rts.root_key(tab), rts.root_key(tab))
        key = rts.place(ask, tab, nodes, self._user_tabs, self._context) or root
        return {"key": key, "label": nodes[key]}


# --- the list -------------------------------------------------------------------------------------
def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def item(ask_id: str, ask: Mapping[str, Any], activity: rs.Activity | None, category: dict[str, str],
         today: date, zone: tzinfo) -> dict[str, Any]:
    source = rts.source_of(ask)
    act = activity or rs.NO_ACTIVITY
    status, tab = status_and_tab(ask, act, today, zone)
    follow_up = follow_up_on(ask, act, zone)
    return {
        "id": ask_id,
        "number": rs.request_number(ask),
        "lineNumber": _int(ask.get("lineNumber")),
        "title": source.get("itemLabel"),
        "text": ask.get("whatIsNeeded"),
        "type": ask.get("type"),
        "category": category,
        "facility": source.get("facilityName"),
        "period": source.get("period"),
        "from": _FROM.get(str(source.get("origin")), FROM_DEFAULT),
        "source": {k: source.get(k) for k in ("documentId", "fieldKey", "lineKey", "inputId")},
        "state": ask.get("state"),
        "status": status,
        "tab": tab,
        "reminderDays": reminder_days(ask),
        "followUpOn": follow_up.isoformat() if follow_up is not None else None,
        "followUpDue": follow_up is not None and today >= follow_up,
        "sentAt": _last_event(ask, "sent"),
        "lastActivityAt": rs.last_activity_at(ask, act),
        "lastReplyKind": act.last_reply_kind,
        "hasNewClientFile": act.has_new_client_file,
        "conclusion": request_conclusion.public(ask),
        "resolution": ask.get("resolution"),
        "withdrawReason": ask.get("withdrawReason"),
    }


def build_list(rows: Iterable[tuple[str, Mapping[str, Any]]], activity: Mapping[str, rs.Activity],
               categories: Categories, today: date, zone: tzinfo = UTC) -> dict[str, Any]:
    """``{items, counts}``. Due follow-ups come first (the longest overdue at the top), then by when they were
    raised. ``today`` is the viewer's day, ``zone`` their time zone."""

    items = [(str(ask.get("raisedAt") or ""), item(ask_id, ask, activity.get(ask_id), categories.of(ask), today, zone))
             for ask_id, ask in rows]
    items.sort(key=lambda pair: (not pair[1]["followUpDue"],
                                 pair[1]["followUpOn"] if pair[1]["followUpDue"] else "",
                                 pair[0], pair[1]["id"]))
    found = [i for _raised, i in items]
    return {"items": found, "counts": {tab: sum(1 for i in found if i["tab"] == tab) for tab in TABS}}
