"""MVP-86 (DB-010): the rules for evidence requests ("asks"), as pure functions.

An ask is stored in ``workpaper_items`` (kind ``ask``) as the frontend's own object
(``frontend/features/s1/types/requests.ts``). The server writes the parts that record
what happened (state, request and line numbers, resolution, withdrawal reason, who
raised it, and the history), so a browser can neither skip a step nor put someone
else's name on an action.

    from \\ action   edit   send        resolve    withdraw    reopen
    not_yet_sent     ok     requested   409        withdrawn   409
    requested        409    again*      resolved   withdrawn   409
    resolved         409    409         409        409         requested
    withdrawn        409    409         409        409         requested, or not_yet_sent if never sent

* ``send_again``: only when the sender asks for it, so a double-clicked send is still refused.
An unknown (legacy) state refuses every action. A follow-up can only be raised on a
resolved request. Every transition returns a new ask with one event appended to its
history; earlier events are never rewritten, and the request and line numbers stay
after a resolve or withdraw.

Nothing here touches the database: ``backend/app/api/requests.py`` locks, saves and
audits. Refusals are plain sentences that say what is wrong and what to do, because the
frontend shows a string ``detail`` as it is.
"""

from __future__ import annotations

import copy
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from backend.app.core.auth import CurrentUser

NOT_YET_SENT = "not_yet_sent"
REQUESTED = "requested"
RESOLVED = "resolved"
WITHDRAWN = "withdrawn"
STATES = (NOT_YET_SENT, REQUESTED, RESOLVED, WITHDRAWN)

# The states each action starts from.
_ALLOWED = {
    "edit": (NOT_YET_SENT,),
    "send": (NOT_YET_SENT,),
    "resolve": (REQUESTED,),
    "reopen": (RESOLVED, WITHDRAWN),
    "withdraw": (NOT_YET_SENT, REQUESTED),
}

# Why an action is refused, by (action, state). {name} is "Request 3", or "The request
# for '<item>'" before it is sent; {label} is the item; {sent_in} is " in request 3".
_REFUSALS = {
    ("edit", REQUESTED): "{name} was already sent, so its text can't change. "
                         "Withdraw it and add a new request instead.",
    ("edit", RESOLVED): "{name} is closed, so its text can't change. Reopen it if more is needed.",
    ("edit", WITHDRAWN): "{name} is withdrawn, so its text can't change. Add a new request instead.",
    ("send", REQUESTED): "'{label}' was already sent{sent_in}, so nothing was sent.",
    ("send", RESOLVED): "'{label}' was already sent{sent_in}, so nothing was sent.",
    ("send", WITHDRAWN): "'{label}' is withdrawn, so nothing was sent.",
    ("resolve", NOT_YET_SENT): "{name} hasn't been sent yet, so it can't be closed. Send it first, or withdraw it.",
    ("resolve", RESOLVED): "{name} is already closed. Reopen it if the problem came back.",
    ("resolve", WITHDRAWN): "{name} is withdrawn and can't be closed.",
    ("reopen", NOT_YET_SENT): "{name} hasn't been sent yet, so there is nothing to reopen.",
    ("reopen", REQUESTED): "{name} is already open.",
    ("withdraw", RESOLVED): "{name} is closed and can't be withdrawn. Reopen it if the problem came back.",
    ("withdraw", WITHDRAWN): "{name} is already withdrawn.",
}
_UNKNOWN_STATE = "{name} is in a state this version doesn't recognise ('{state}'), so it can't be changed."


class RequestConflict(Exception):
    """The request's state does not allow the action (HTTP 409). The message is for the user."""


class RequestInvalid(ValueError):
    """The action's input does not fit the request (HTTP 422)."""


@dataclass(frozen=True)
class Actor:
    """Who acted, from the session: never from the request body."""

    user_id: str
    name: str
    login: str


def actor_of(user: CurrentUser) -> Actor:
    """The signed-in user as a request's history names them: the full name, else first
    and last name, else the email. The login is the email."""

    full = (user.full_name or "").strip()
    first_last = " ".join(part.strip() for part in (user.first_name, user.last_name) if part and part.strip())
    return Actor(user_id=str(user.id), name=full or first_last or user.email, login=user.email)


def stamp(at: datetime) -> str:
    """JavaScript's ``toISOString`` format (``2026-10-26T14:03:07.123Z``). The frontend
    orders asks by comparing these strings, so server times must sort with browser ones."""

    if at.tzinfo is None:
        at = at.replace(tzinfo=UTC)
    at = at.astimezone(UTC)
    return at.strftime("%Y-%m-%dT%H:%M:%S.") + f"{at.microsecond // 1000:03d}Z"


def request_number(ask: Mapping[str, Any]) -> int | None:
    """The number of the request the ask was sent in, or None if it was never sent."""

    number = ask.get("requestNumber")
    return number if isinstance(number, int) and not isinstance(number, bool) else None


def _label(ask: Mapping[str, Any]) -> str:
    source = ask.get("source")
    label = source.get("itemLabel") if isinstance(source, Mapping) else None
    return str(label or ask.get("id") or "this request")


def _name(ask: Mapping[str, Any]) -> str:
    number = request_number(ask)
    return f"Request {number}" if number is not None else f"The request for '{_label(ask)}'"


def display_name(ask: Mapping[str, Any]) -> str:
    """"Request 3", or "The request for '<item>'" before it is sent: how a refusal names the request."""

    return _name(ask)


def _check(ask: Mapping[str, Any], action: str) -> None:
    state = ask.get("state")
    if state in _ALLOWED[action]:
        return
    number = request_number(ask)
    template = _REFUSALS[(action, state)] if state in STATES else _UNKNOWN_STATE
    raise RequestConflict(
        template.format(
            name=_name(ask),
            label=_label(ask),
            sent_in=f" in request {number}" if number is not None else "",
            state=state,
        )
    )


def _event(kind: str, actor: Actor, at: datetime, detail: str | None = None) -> dict[str, Any]:
    event: dict[str, Any] = {
        "kind": kind,
        "actorName": actor.name,
        "actorLogin": actor.login,
        "actorUserId": actor.user_id,
        "at": stamp(at),
    }
    if detail is not None:
        event["detail"] = detail
    return event


def _appended(ask: Mapping[str, Any], event: dict[str, Any], **changes: Any) -> dict[str, Any]:
    """A copy of the ask with ``changes`` applied and ``event`` added to its history."""

    updated = copy.deepcopy(dict(ask))
    history = updated.get("history")
    updated.update(changes)
    updated["history"] = [*(history if isinstance(history, list) else []), event]
    return updated


def new_ask(ask_id: str, body: Mapping[str, Any], actor: Actor, at: datetime) -> dict[str, Any]:
    """A not-yet-sent ask raised by ``actor``. Only the fields a person writes are taken
    from ``body``: who raised it, when, its state, numbers and history are the server's."""

    source = body.get("source") or {}
    category = body.get("category")
    return {
        **({"category": category} if category else {}),  # the Requests tree node (BE-5); absent: its default at read time
        # BE-10: who the request is assigned to / tagged to; already checked by the route. Absent when none was given.
        **({"assignees": list(body["assignees"])} if body.get("assignees") is not None else {}),
        **({"client_contacts": list(body["client_contacts"])} if body.get("client_contacts") is not None else {}),
        "id": ask_id,
        "type": body["type"],
        "whatIsNeeded": body["whatIsNeeded"],
        "source": {
            "origin": source.get("origin") or "workspace_document",
            "documentId": source.get("documentId"),
            "fieldKey": source.get("fieldKey"),
            "itemLabel": source["itemLabel"],
            "facilityName": source.get("facilityName"),
            "period": source.get("period"),
            "sourcePage": source.get("sourcePage"),
            "arrival": source.get("arrival"),
            # PRO-109: the calculation line (and input) a "calculation_line" request was raised from
            **({"lineKey": source["lineKey"]} if source.get("lineKey") else {}),
            **({"inputId": source["inputId"]} if source.get("inputId") else {}),
        },
        "raisedByName": actor.name,
        "raisedByLogin": actor.login,
        "raisedAt": stamp(at),
        "state": NOT_YET_SENT,
        "requestNumber": None,
        "lineNumber": None,
        "linkedFromAskId": body.get("linkedFromAskId"),
        "resolution": None,
        "withdrawReason": None,
        "history": [_event("raised", actor, at)],
    }


def check_follow_up(original: Mapping[str, Any] | None) -> None:
    """A follow-up must point at a request in the same engagement that is resolved."""

    if original is None:
        raise RequestInvalid("linkedFromAskId: there is no request with this id in this engagement.")
    if original.get("state") != RESOLVED:
        raise RequestConflict(
            f"{_name(original)} isn't resolved, so it can't have a follow-up. "
            "A follow-up is for a resolved request whose problem came back."
        )


def edit(ask: Mapping[str, Any], what_is_needed: str, actor: Actor, at: datetime) -> dict[str, Any] | None:
    """The ask with new text, or None when the text is unchanged (nothing is recorded)."""

    _check(ask, "edit")
    if ask.get("whatIsNeeded") == what_is_needed:
        return None
    return _appended(ask, _event("edited", actor, at), whatIsNeeded=what_is_needed)


def send(
    asks: Mapping[str, Mapping[str, Any]],
    number: int,
    line_numbers: Mapping[str, int] | None,
    actor: Actor,
    at: datetime,
) -> dict[str, dict[str, Any]]:
    """Send ``asks`` (keyed by id, in the order chosen) as request ``number``. All or
    nothing: one ask that can't be sent refuses the whole batch.

    ``line_numbers`` lets asks that one document answers share a line; each ask that has
    none takes its position (1, 2, ...)."""

    lines = dict(line_numbers or {})
    unknown = sorted(set(lines) - set(asks))
    if unknown:
        raise RequestInvalid(f"lineNumbers: '{unknown[0]}' is not one of the requests being sent.")
    for key, line in lines.items():
        if isinstance(line, bool) or not isinstance(line, int) or not 1 <= line <= len(asks):
            raise RequestInvalid(f"lineNumbers: '{key}' must be a whole number from 1 to {len(asks)}.")
    for ask in asks.values():
        _check(ask, "send")
    return {
        key: _appended(
            ask,
            _event("sent", actor, at, f"request {number}"),
            state=REQUESTED,
            requestNumber=number,
            lineNumber=lines.get(key, position),
        )
        for position, (key, ask) in enumerate(asks.items(), start=1)
    }


def resolve(
    ask: Mapping[str, Any], link: str | None, note: str | None, actor: Actor, at: datetime
) -> dict[str, Any]:
    _check(ask, "resolve")
    resolved = _appended(
        ask,
        _event("resolved", actor, at),
        state=RESOLVED,
        resolution={"at": stamp(at), "by": actor.name, "link": link, "note": note},
    )
    resolved.pop("conclusion", None)  # only ``request_conclusion.conclude`` puts one on this closing
    return resolved


def was_sent(ask: Mapping[str, Any]) -> bool:
    """Whether the request was ever sent to the client: it has a request number, or a ``sent`` event."""

    return request_number(ask) is not None or first_event(ask, "sent") is not None


def send_again(ask: Mapping[str, Any], actor: Actor, at: datetime) -> dict[str, Any]:
    """A request that is with the client, sent once more (to the same or other contacts). It keeps its numbers; the new
    ``sent`` event moves it back to Sent."""

    if ask.get("state") != REQUESTED:
        raise RequestConflict(f"{display_name(ask)} is not with the client, so it can't be sent again.")
    number = request_number(ask)
    return _appended(ask, _event("sent", actor, at, f"request {number}" if number is not None else None))


def reopen(ask: Mapping[str, Any], actor: Actor, at: datetime) -> dict[str, Any]:
    """A closed or withdrawn request goes back to what it was: ``requested`` (``not_yet_sent`` for one withdrawn before it
    was ever sent). Its status is not stored: ``status_of`` works out the one it had before from the history and the
    replies. The resolution and the withdrawal reason are cleared; the history keeps the events. A conclusion leaves the
    request and is kept on the ``reopened`` event."""

    _check(ask, "reopen")
    event = _event("reopened", actor, at)
    if ask.get("conclusion") is not None:
        event["conclusion"] = copy.deepcopy(ask["conclusion"])
    state = REQUESTED if ask.get("state") == RESOLVED or was_sent(ask) else NOT_YET_SENT
    reopened = _appended(ask, event, state=state, resolution=None, withdrawReason=None)
    reopened.pop("conclusion", None)
    return reopened


def withdraw(ask: Mapping[str, Any], reason: str, actor: Actor, at: datetime) -> dict[str, Any]:
    _check(ask, "withdraw")
    return _appended(ask, _event("withdrawn", actor, at, reason), state=WITHDRAWN, withdrawReason=reason)


# --- the thread under a request (BE-6) ----------------------------------------------------------
AWAITING_CLIENT = "awaiting_client"  # shown as "Sent"
AWAITING_REVIEW = "awaiting_review"  # shown as "Response received"
CLOSED = "closed"
DRAFT = "draft"
STATUSES = (DRAFT, AWAITING_CLIENT, AWAITING_REVIEW, CLOSED, WITHDRAWN)
# The words every screen and file shows for a status.
STATUS_LABEL = {DRAFT: "Draft", AWAITING_CLIENT: "Sent", AWAITING_REVIEW: "Response received", CLOSED: "Closed",
                WITHDRAWN: "Withdrawn"}
TEAM = "team"
CLIENT = "client"
AUTHOR_KINDS = (TEAM, CLIENT)


def derive_status(state: Any, last_reply_kind: str | None) -> str:
    """What is shown for a request, from its state and who moved it last:

        state           last move             status (shown as)
        not_yet_sent    any                   draft (Draft)
        requested       none / team / sent    awaiting_client (Sent)
        requested       client                awaiting_review (Response received)
        resolved        any                   closed (Closed)
        withdrawn       any                   withdrawn (Withdrawn)

    The ask's own state machine is unchanged: a reply never moves it, so a client reply on a closed request is shown in
    its thread and the request stays closed. A state this version does not know counts as closed: nothing can be done
    with it."""

    if state == NOT_YET_SENT:
        return DRAFT
    if state == REQUESTED:
        return AWAITING_REVIEW if last_reply_kind == CLIENT else AWAITING_CLIENT
    return WITHDRAWN if state == WITHDRAWN else CLOSED


@dataclass(frozen=True)
class Activity:
    """The replies under one request, as the list needs them."""

    reply_count: int = 0  # replies that are not deleted
    file_count: int = 0  # files of those replies
    last_reply_kind: str | None = None  # author_kind of the latest of them (a client response counts as the client's)
    last_reply_at: str | None = None  # its time, in ``stamp`` format
    has_new_client_file: bool = False  # the latest client reply has a file and no team reply came after it
    moves: tuple[tuple[str, str], ...] = ()  # every reply as (stamp, kind), oldest first
    recorded_count: int = 0  # of reply_count, the client responses the team added
    recorded_file_count: int = 0  # their files


NO_ACTIVITY = Activity()


def summarize_replies(replies: Iterable[Mapping[str, Any]]) -> Activity:
    """The activity of one request from its replies that are not deleted, each ``{author_kind, created_at (datetime),
    file_count, client_response?}`` (any order). A client response added by the team counts as the client's."""

    ordered = sorted(replies, key=lambda r: r["created_at"])
    if not ordered:
        return NO_ACTIVITY
    kinds = [CLIENT if r.get("client_response") else r["author_kind"] for r in ordered]
    recorded = [r for r in ordered if r.get("client_response")]
    client = [r for r, kind in zip(ordered, kinds, strict=True) if kind == CLIENT]
    new_file = False
    if client:
        latest_client = client[-1]
        new_file = latest_client["file_count"] > 0 and not any(
            kind == TEAM and r["created_at"] > latest_client["created_at"]
            for r, kind in zip(ordered, kinds, strict=True))
    return Activity(
        reply_count=len(ordered),
        file_count=sum(int(r["file_count"]) for r in ordered),
        last_reply_kind=kinds[-1],
        last_reply_at=stamp(ordered[-1]["created_at"]),
        has_new_client_file=new_file,
        moves=tuple((stamp(r["created_at"]), kind) for r, kind in zip(ordered, kinds, strict=True)),
        recorded_count=len(recorded),
        recorded_file_count=sum(int(r["file_count"]) for r in recorded),
    )


def _events(ask: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    history = ask.get("history")
    return [e for e in history if isinstance(e, Mapping) and isinstance(e.get("at"), str)] \
        if isinstance(history, list) else []


def first_event(ask: Mapping[str, Any], kind: str) -> str | None:
    return next((str(e["at"]) for e in _events(ask) if e.get("kind") == kind), None)


def last_event(ask: Mapping[str, Any], kind: str) -> str | None:
    return next((str(e["at"]) for e in reversed(_events(ask)) if e.get("kind") == kind), None)


def _walk(ask: Mapping[str, Any], activity: Activity) -> tuple[str | None, str | None]:
    """Goes through the history and the replies in time order. Returns who moved the request last (``CLIENT`` or
    ``TEAM``; what ``derive_status`` needs) and when it last became Sent (None when the record does not say). What was
    written while a request was closed or withdrawn does not count, so a reopen gives back what it had before.
    (``stamp`` strings sort as times.)"""

    replies = activity.moves
    if not replies and activity.last_reply_kind is not None:
        replies = ((activity.last_reply_at or "", activity.last_reply_kind),)
    # A reply written at the same moment as a step comes first.
    steps = sorted([*((at, 0, kind) for at, kind in replies),
                    *((str(e["at"]), 1, str(e.get("kind"))) for e in _events(ask))], key=lambda s: (s[0], s[1]))
    mover: str | None = None  # None: not sent, as far as the record shows
    since: str | None = None
    closed = False
    for at, is_step, kind in steps:
        if is_step:
            if kind in ("resolved", "withdrawn"):
                closed = True
            elif kind == "reopened":
                closed = False
                if mover == TEAM:
                    since = at
            elif kind == "sent":
                closed = False
                if mover != TEAM:
                    since = at
                mover = TEAM
        elif not closed:
            if kind == TEAM and mover == CLIENT:
                since = at
            mover = CLIENT if kind == CLIENT else TEAM
    return mover, since if mover == TEAM else None


def status_of(ask: Mapping[str, Any], activity: Activity | None) -> str:
    """``derive_status`` for an ask, from its history and its replies."""

    return derive_status(ask.get("state"), _walk(ask, activity or NO_ACTIVITY)[0])


def dates_of(ask: Mapping[str, Any], activity: Activity | None) -> dict[str, str | None]:
    """The Dates column, as ``stamp`` strings, each None where it does not apply or the record does not hold it:

    * ``sentOn``: the first send.
    * ``pendingSince``: only while the status is Sent, when the request last became Sent.
    * ``closedOn`` / ``withdrawnOn``: only while it is closed / withdrawn."""

    act = activity or NO_ACTIVITY
    state = ask.get("state")
    status = status_of(ask, act)
    resolution = ask.get("resolution")
    closed_at = last_event(ask, "resolved")
    if closed_at is None and isinstance(resolution, Mapping) and isinstance(resolution.get("at"), str):
        closed_at = resolution["at"]
    return {
        "sentOn": first_event(ask, "sent"),
        "pendingSince": _walk(ask, act)[1] if status == AWAITING_CLIENT else None,
        "closedOn": closed_at if state == RESOLVED else None,
        "withdrawnOn": last_event(ask, "withdrawn") if state == WITHDRAWN else None,
    }


def sent_to(ask: Mapping[str, Any], names: Mapping[str, str] | None = None) -> list[str]:
    """The client contacts the request was last sent to, by name (their name in Setup now, else the one kept at the
    time). Nothing for a draft, or where the record does not say who it went to (never guessed)."""

    if ask.get("state") == NOT_YET_SENT:
        return []
    kept = ask.get("sentTo")
    if not isinstance(kept, list):
        message = ask.get("sentMessage")  # requests sent before ``sentTo`` was stored
        kept = message.get("recipients") if isinstance(message, Mapping) else None
    out: list[str] = []
    for entry in kept if isinstance(kept, list) else []:
        if not isinstance(entry, Mapping):
            continue
        name = (names or {}).get(str(entry.get("contactId"))) or entry.get("name") or entry.get("email")
        if name and str(name) not in out:
            out.append(str(name))
    return out


def last_activity_at(ask: Mapping[str, Any], activity: Activity) -> str | None:
    """The latest of the ask's own history (raised, sent, resolved...) and its latest reply, as ``stamp`` strings (they
    sort as times)."""

    history = ask.get("history")
    times = [e.get("at") for e in history if isinstance(e, Mapping)] if isinstance(history, list) else []
    times += [ask.get("raisedAt"), activity.last_reply_at]
    found = [t for t in times if isinstance(t, str) and t]
    return max(found) if found else None
