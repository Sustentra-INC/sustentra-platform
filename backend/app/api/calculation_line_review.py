"""Reviewer decisions on calculation lines (Claire's calculation panels, F2).

* POST /v1/engagements/{id}/calculation-lines/{line_key}/choices/{choice_id}
      {action: accept | choose | reject | revert, option_id?, reason?}
* POST /v1/engagements/{id}/calculation-lines/{line_key}/inputs/{input_id}/{side}     side: company | recomputed | operator
      {action: accept | edit | reject | revert, value?, unit?, reason?, document_id?}
      (an input's row is ``input_id = "<input>/<row id>"``)
* GET  /v1/engagements/{id}/calculation-lines/decisions     every current decision, and the orphaned ones (s1_reader)
* GET  /v1/engagements/{id}/calculation-lines/{line_key}/history   one line's whole decision history, newest first

The rules are ``services/review_field`` (the Methodology review's state machine) with ``services/calc_line_review``'s
checks; a move they refuse answers 409 (state, or an option that is not available) or 422 (input) with a sentence
and writes nothing. Each action inserts one add-only ``workpaper_items`` row (kind ``calc_line``, migration 0028) and
writes one ``calc_line_decision`` audit event (line key, target, side, action and status; never a value, unit, quote
or reason) in the same transaction. Who acted and when come from the session, never the body (bodies forbid unknown
fields). Writes are s1_writer on an open engagement: another org's engagement answers 404, a provider_admin 403 and
an archived engagement 409. A malformed line key is 422, a well-formed one the engagement does not have is 404.

A decision is checked against the line's automatic working (``with_line_decisions=False``). Accepted and edited values
on the recomputed side, and chosen options, are then read into the line's working (F3b, ``calc_trace/decisions``); a
pending suggestion never is.

No ``from __future__ import annotations``: FastAPI resolves these at runtime.
"""

from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api import recalculation as recalculation_api
from backend.app.api.engagement_access import body_guard, enforce
from backend.app.api.engagements import _visible, require_open_engagement
from backend.app.api.s1_access import s1_reader, s1_writer
from backend.app.core.auth import CurrentUser
from backend.app.core.db import get_db_session
from backend.app.core.rate_limit import charge_preview
from backend.app.services.calc_trace import parts as calc_parts
from backend.app.services import calc_line_review as rules
from backend.app.services import category_lock, comment_service, ef_source, line_gwp, recalculation_lines
from backend.app.services.audit_log import write_audit_event
from backend.app.services.calculation_lines import LINE_KEY, fuel_of_key
from backend.app.services.request_service import actor_of
from backend.app.services.review_field import ReviewConflict, ReviewInvalid, status_of

router = APIRouter(prefix="/v1", tags=["calculation-line-review"])


async def _visible_engagement(
    engagement_id: str,
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    """The engagement as the caller may see it (another org's is 404), archived or not: a preview saves nothing."""

    return await _visible(db, engagement_id, user)


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ChoiceBody(_Body):
    action: Literal["accept", "choose", "reject", "revert"]
    option_id: str | None = Field(None, max_length=rules.MAX_ID)
    reason: str | None = Field(None, max_length=2000)


class InputBody(_Body):
    action: Literal["accept", "edit", "reject", "revert"]
    value: Any = None  # a number or text; the rules check it against the input
    unit: str | None = Field(None, max_length=rules.MAX_TEXT)
    reason: str | None = Field(None, max_length=2000)
    document_id: str | None = Field(None, max_length=rules.MAX_ID)


# Why the working would not take a decision -> the code a refusal answers with (409).
CODES = {"set_elsewhere": "not_decidable", "line_mixes_runs": "mixed_line", "stale": "stale",
         "line_mixes_shares": "mixed_line",
         "line_has_no_working": "no_working", "unit_mismatch": "unit_mismatch", "invalid_value": "invalid_value",
         "no_route_for_option": "no_route", "option_not_available": "no_route", "total_decided": "total_decided"}
# Anything else the totals refuse (the category does not add up, no single category line, market-based not
# recalculated, could not count) is "not_counted"; a stream changed between the check and the write, "state_changed".


class _Refused(Exception):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code, self.detail = code, detail


@contextmanager
def _rules() -> Iterator[None]:
    """Turn a refused move into 409 and malformed input into 422. A move the working cannot take is a 409 with a
    ``code`` (``rules.Refused``)."""

    try:
        yield
    except rules.Refused as exc:
        raise _Refused(exc.code, str(exc)) from exc
    except ReviewConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ReviewInvalid as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _line_key(value: str) -> str:
    if not LINE_KEY.fullmatch(value):
        raise HTTPException(status_code=422, detail="line_key: letters, digits and : . _ - only (max 200).")
    return value


async def _audit(db: AsyncSession, request: Request, user: CurrentUser, engagement: dict[str, Any], *,
                 line_key: str, target: str, target_id: str, side: str | None, action: str, status: str,
                 restored: str | None, option: str | None = None) -> None:
    await write_audit_event(
        db,
        "calc_line_decision",
        org_id=engagement["org_id"],
        actor_user_id=user.id,
        actor_role=user.role,
        target_type="engagement",
        target_id=str(engagement["id"]),
        request_id=getattr(request.state, "request_id", None),
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
        # never a value, unit, quote or reason; a revert also says what it restored: previous, detected or empty; a pick of
        # the line's emission factor source or GWP set says which (an id of ours)
        metadata={"line_key": line_key, "target": target, "id": target_id, "side": side, "action": action,
                  "status": status, **({"restored": restored} if restored else {}),
                  **({"option": option} if option else {})},
    )


def _mover(*, target: str, target_id: str, side: str | None, action: str, inputs: dict[str, Any],
           record: dict[str, Any], actor: Any, now: datetime, switched: bool,
           line_key: str = "") -> Callable[..., dict[str, Any]]:
    """The move on a stream, as ``make(trace, record)`` for ``rules.Proposal``: the stream's new record, made from
    the line's automatic trace and the stream's current record (``record``, or the one passed in). Shared by the
    decision POSTs and the preview (BE-11n), so both make exactly the same record."""

    def make(trace: dict[str, Any], record: dict[str, Any] = record) -> dict[str, Any]:
        # PRO-128: on a line of several parts the id names its part, and the move is made on that part's own input
        name, tag = calc_parts.plain(target_id)
        part = (trace.get("parts") or {}).get(tag) if tag else None
        if part is not None:
            trace = {**trace, "part": part, "heat_part": part}
        # what counts on this input may be saved under its other name, from before the line's parts changed
        stream = rules.stream_of(target, target_id, side)
        held = (trace.get("held") or {}).get(stream)
        if held is not None and calc_parts.newer(held, record):
            record = {**held, "field_id": stream, **({"from_plain": True} if tag else {})}
        if target == rules.CHOICE:
            choice = rules.find_choice(trace, target_id)
            if choice is None:
                raise HTTPException(status_code=404, detail="That choice is not on this line. Reload the page.")
            if part is not None:
                choice = {**choice, "id": name}
            made = rules.decide_choice(record, choice, action, option_id=inputs.get("option_id"),
                                       reason=inputs.get("reason"), actor=actor, now=now,
                                       basis=rules.basis_of(trace, choice=choice), panel=str(trace.get("panel") or "") or None)
            return made if action == "revert" else rules.named(made, trace)
        found = rules.find_input(trace, target_id)
        if found is None:
            raise HTTPException(status_code=404, detail="That input is not on this line. Reload the page.")
        assert side is not None
        item, row = found
        if part is not None:
            item = {**item, "id": name.split("/", 1)[0]}
        kept = (rules.kept_changes(record, trace.get("saved_changes") or {})
                if name == "hhv" and side == "recomputed" and action in ("accept", "edit") else None)
        value, unit = rules.from_printed(trace, target_id, side, action, inputs.get("value"), inputs.get("unit"),
                                         fuel_of_key(line_key) if line_key else None)
        made = rules.decide_input(record, item, row, side, action, value=value,
                                  unit=unit, reason=inputs.get("reason"),
                                  document_id=inputs.get("document_id"), actor=actor, now=now,
                                  basis=rules.basis_of(trace, row if row is not None else item, kept=kept),
                                  panel=str(trace.get("panel") or "") or None, switched=switched)
        return made if action == "revert" else rules.named(made, trace)

    return make


async def _refused(db: AsyncSession, user: CurrentUser, engagement: dict[str, Any], result: dict[str, Any],
                   others: list[dict[str, Any]], event: dict[str, Any]) -> dict[str, Any] | None:
    """Why the working would not take the decision ``event``, or None. A heat content, entered or the bills', also decides which
    records the category counts, and the run that checks it counted them without it: when the line has other changes
    (PRO-132) and that is why they could not be worked in, it is checked again on a run with it in place, as if stored."""

    def found(run: dict[str, Any]) -> dict[str, Any] | None:
        line = next((ln for ln in run.get("calculation_lines", []) if ln.get("key") == event["line_key"]), None)
        return next((n for n in ((line or {}).get("decisions") or {}).get("not_applied", []) if n.get("target")
                     == event["target"] and n.get("id") == event["target_id"] and n.get("side") == event["side"]), None)

    refused = found(result)
    if refused is not None and calc_parts.is_heat_stream(event["stream"]) and refused.get("reason") in (
            "category_does_not_add_up", "could_not_apply"):
        refused = found(await recalculation_api.run_recalculation(db, engagement, user, line_decisions=[*others, event]))
    return refused


def _switched(events: list[dict[str, Any]], line_key: str, target_id: str) -> bool:
    """``rules.is_switched``, under the record's own name or the one it was saved under before its part had one."""

    return any(rules.is_switched(events, line_key, name) for name in {target_id, calc_parts.plain(target_id)[0]})


async def _act(request: Request, user: CurrentUser, engagement: dict[str, Any], db: AsyncSession, *, line_key: str,
               target: str, target_id: str, side: str | None, action: str, **inputs: Any) -> dict[str, Any]:
    """One engine run per POST, off the event loop and with no lock held: the run offers the line's automatic trace,
    the move is made on it (``rules.Proposal``) and worked in by the rules the totals use; a move the working would
    not take is refused with a code. Only then the line's lock, a cheap check that the stream has not moved since
    (409 ``state_changed``), and the add-only write."""

    line_key = _line_key(line_key)
    # BE-14: a decision would change a number; a locked category's lines take none (409 category_locked)
    category_lock.require_unlocked(engagement.get("settings"), category_lock.category_of_target(line_key))
    with _rules():
        target_id = rules.clean_id(target_id, "choice id" if target == rules.CHOICE else "input id")
    stream = rules.stream_of(target, target_id, side)
    events = await rules.current(db, engagement["id"])
    stored = next((e for e in events if e.get("line_key") == line_key and e.get("stream") == stream), None)
    record = stored["record"] if stored else rules.new_record(stream)
    now, actor = datetime.now(UTC), actor_of(user)
    make = _mover(target=target, target_id=target_id, side=side, action=action, inputs=inputs, record=record,
                  actor=actor, now=now, switched=_switched(events, line_key, target_id), line_key=line_key)

    proposal = rules.Proposal(line_key, stream, make, stored=stored["record"] if stored else None)
    others = [e for e in events if not (e.get("line_key") == line_key and e.get("stream") == stream)]
    result = await recalculation_api.run_recalculation(db, engagement, user, line_decisions=others,
                                                       proposal=proposal)
    if not proposal.seen:
        raise HTTPException(status_code=404, detail="No such calculation line. Reload the page to see the current "
                                                    "lines.")
    if not proposal.trace:
        raise HTTPException(status_code=409, detail="This line has no working to decide on yet.")
    if proposal.error is not None:
        with _rules():
            raise proposal.error
    updated = proposal.record
    assert updated is not None
    if action in ("accept", "edit", "choose") and side != "company":
        refused = await _refused(db, user, engagement, result, others, {
            "line_key": line_key, "stream": stream, "target": target, "target_id": target_id, "side": side,
            "seq": (int(stored["seq"]) if stored else 0) + 1, "record": updated})
        # a component GWP waiting for the refrigerant's other lines is saved: each line is decided on its own
        if refused is not None and refused.get("reason") != "gwp_waits_for_other_lines":
            raise _Refused(CODES.get(str(refused.get("reason")), "not_counted"), str(refused.get("message")))
    await rules.lock(db, engagement["id"], line_key)
    now_stored = next((e for e in await rules.current(db, engagement["id"], line_key) if e["stream"] == stream), None)
    if (now_stored or {}).get("seq") != (stored or {}).get("seq"):
        # Another request wrote this stream while this one was checking (a double click). The move is made again on
        # the stream's new state and the same automatic working: what the engine checked (this move's value, unit
        # and basis, against the line and its category) is unchanged, so only the state machine can refuse it now.
        assert now_stored is not None and proposal.trace is not None
        try:
            updated = make(proposal.trace, now_stored["record"])
        except (ReviewConflict, ReviewInvalid) as exc:
            raise _Refused("state_changed", "This decision was changed by someone else a moment ago, and this "
                                            f"change no longer fits: {exc} Reload to see the current state.") from exc
        stored = now_stored
    with _rules():
        event = await rules.append(
            db, org_id=engagement["org_id"], engagement_id=engagement["id"], line_key=line_key, stream=stream,
            target=target, target_id=target_id, side=side, previous_seq=int(stored["seq"]) if stored else 0,
            record=updated, user_id=user.id)
    restored = (updated.get("history") or [{}])[-1].get("restored") if action == "revert" else None
    await _audit(db, request, user, engagement, line_key=line_key, target=target, target_id=target_id, side=side,
                 action=action, status=status_of(updated), restored=restored,
                 option=(updated.get("decision") or {}).get("value") if action == "choose" and target == rules.CHOICE
                 and target_id in (ef_source.CHOICE_ID, line_gwp.CHOICE_ID) else None)
    return {"line_key": line_key, "target": target, "id": target_id, "side": side, "seq": event["seq"],
            **rules.public_record(updated)}


async def _answer(acting: Awaitable[dict[str, Any]]) -> dict[str, Any] | JSONResponse:
    """The decision, or 409 ``{detail, code}`` when the line's working would not take it (nothing is written)."""

    try:
        return await acting
    except _Refused as exc:
        return JSONResponse(status_code=409, content={"detail": exc.detail, "code": exc.code})


@router.post("/engagements/{engagement_id}/calculation-lines/{line_key}/choices/{choice_id}",
             response_model=dict[str, Any])
async def decide_choice(
    line_key: str,
    choice_id: str,
    body: ChoiceBody,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    engagement: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any] | JSONResponse:
    return await _answer(_act(request, user, engagement, db, line_key=line_key, target=rules.CHOICE,
                              target_id=choice_id, side=None, action=body.action, option_id=body.option_id,
                              reason=body.reason))


@router.post("/engagements/{engagement_id}/calculation-lines/{line_key}/inputs/{input_id:path}/{side}",
             response_model=dict[str, Any],
             dependencies=[Depends(body_guard("document_id", lambda b: b.get("document_id")))])
async def decide_input(
    line_key: str,
    input_id: str,
    side: Literal["company", "recomputed", "operator"],
    body: InputBody,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    engagement: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any] | JSONResponse:
    return await _answer(_act(request, user, engagement, db, line_key=line_key, target=rules.INPUT,
                              target_id=input_id, side=side, action=body.action, value=body.value, unit=body.unit,
                              reason=body.reason, document_id=body.document_id))


@router.get("/engagements/{engagement_id}/calculation-lines/decisions", response_model=dict[str, Any])
async def list_decisions(
    engagement_id: str,
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    """Every current decision, split into those on lines the engagement still has and the orphaned ones (the line
    was deleted or renamed): kept and reported here, never applied to another line."""

    engagement = await _visible(db, engagement_id, user)
    result = await recalculation_api.traced_recalculation(db, engagement, user, with_line_decisions=False)
    keys = [str(ln["key"]) for ln in result.get("calculation_lines", []) if ln.get("key") is not None]
    events = await rules.current(db, engagement["id"])
    locked = category_lock.locked_set(engagement.get("settings"))  # BE-14: a locked line is not built, not orphaned
    keys += [str(e["line_key"]) for e in events if category_lock.category_of_target(str(e["line_key"])) in locked]
    placed, orphaned = rules.split_orphans(events, keys)
    return {"decisions": placed, "orphaned_decisions": orphaned}


@router.get("/engagements/{engagement_id}/calculation-lines/{line_key}/history", response_model=dict[str, Any])
async def line_history(
    line_key: str,
    engagement_id: str,
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    """Claire's History for a calculation line: every accept, edit, reject and revert of its choices, inputs and
    company values (who, when, old and new value, reason), newest first. Read from the stored add-only rows, so a
    line that was renamed or deleted still shows what was decided on it, and a line never decided has an empty
    list. Another org's engagement is 404; nothing is written."""

    engagement = await _visible(db, engagement_id, user)
    _line_key(line_key)
    return {"line_key": line_key, "history": rules.line_history(await rules.all_events(db, engagement["id"], line_key))}


# --- BE-11n: "try it out" ------------------------------------------------------------------------------------------

MAX_PREVIEW_CHANGES = 5  # each change is one more engine run over the whole engagement


class PreviewChange(_Body):
    """One proposed change, in the shape of the decision route it stands for: a choice (``choices/{id}``: action,
    option_id, reason) or one side of an input (``inputs/{id}/{side}``: action, value, unit, reason, document_id)."""

    target: Literal["choice", "input"]
    id: str = Field(max_length=rules.MAX_ID)
    side: Literal["company", "recomputed", "operator"] | None = None
    action: Literal["accept", "choose", "edit", "reject", "revert"]
    option_id: str | None = Field(None, max_length=rules.MAX_ID)
    value: Any = None
    unit: str | None = Field(None, max_length=rules.MAX_TEXT)
    reason: str | None = Field(None, max_length=2000)
    document_id: str | None = Field(None, max_length=rules.MAX_ID)


class PreviewBody(_Body):
    changes: list[PreviewChange] = Field(min_length=1, max_length=MAX_PREVIEW_CHANGES)


def _invalid(detail: str) -> HTTPException:
    return HTTPException(status_code=422, detail=detail)


def _check_change(change: PreviewChange) -> tuple[str, str | None]:
    """The same shape rules the two decision routes impose with their paths and bodies: (target id, side)."""

    if change.target == rules.CHOICE:
        if change.action not in rules.CHOICE_ACTIONS:
            raise _invalid(f"A choice takes one of: {', '.join(rules.CHOICE_ACTIONS)}.")
        if change.side is not None:
            raise _invalid("A choice has no side.")
        if any(v is not None for v in (change.value, change.unit, change.document_id)):
            raise _invalid("A choice takes an option, not a value, unit or document.")
        return change.id, None
    if change.action not in rules.INPUT_ACTIONS:
        raise _invalid(f"An input takes one of: {', '.join(rules.INPUT_ACTIONS)}.")
    if change.side is None:
        raise _invalid("An input change names its side: company or recomputed.")
    if change.option_id is not None:
        raise _invalid("An input takes a value, not an option.")
    return change.id, change.side


def _totals_of(result: dict[str, Any], line_key: str) -> dict[str, Any]:
    """What a later step would count: the line's own total, the totals of the categories it counts toward (an
    electricity line counts toward both bases) and the scope totals."""

    line = next((ln for ln in result.get("calculation_lines", []) if ln.get("key") == line_key), None) or {}
    family = next((f for f, counted in recalculation_lines.COUNTS_TOWARD.items()
                   if counted == line.get("counts_toward")), None)
    source = recalculation_lines.ROLLUP_SOURCE.get(family or "")
    categories = {name: (part["total_co2e"] if part else None) for name, part in (result.get("categories") or {}).items()
                  if source is not None and (name == source or name.startswith(f"{source}_"))}
    return {
        "line_total_co2e_t": (line.get("results") or {}).get("total_co2e_t"),
        "categories": categories,
        "scope_totals": {name: (part["total_co2e"] if part else None)
                         for name, part in (result.get("scope_totals") or {}).items()},
    }


def _difference(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    def delta(a: Any, b: Any) -> float | None:
        return None if a is None or b is None else b - a

    return {"line_total_co2e_t": delta(before["line_total_co2e_t"], after["line_total_co2e_t"]),
            "categories": {name: delta(before["categories"].get(name), part)
                           for name, part in after["categories"].items()},
            "scope_totals": {name: delta(before["scope_totals"].get(name), part)
                             for name, part in after["scope_totals"].items()}}


async def _preview(request: Request, user: CurrentUser, engagement: dict[str, Any], db: AsyncSession, *,
                   line_key: str, body: PreviewBody) -> dict[str, Any]:
    """What a line would be if these changes were accepted, and nothing saved. The changes are made one after the
    other as the decision POSTs would be (each on the line as the ones before it leave it), by the same engine run
    (``rules.Proposal``), and the line is then worked once more with all of them in place as if stored. Nothing is
    written: no decision row, no audit event, no cache entry, no lock."""

    line_key = _line_key(line_key)
    category_lock.require_unlocked(engagement.get("settings"), category_lock.category_of_target(line_key))
    wait = charge_preview(request, len(body.changes))
    if wait is not None:
        raise HTTPException(status_code=429, detail="Too many previews. Try again in a moment.",
                            headers={"Retry-After": str(wait)})
    moves: list[tuple[PreviewChange, str, str | None, str]] = []
    seen: set[str] = set()
    for change in body.changes:
        target_id, side = _check_change(change)
        with _rules():
            target_id = rules.clean_id(target_id, "choice id" if change.target == rules.CHOICE else "input id")
        stream = rules.stream_of(change.target, target_id, side)
        if stream in seen:
            raise _invalid("Each choice or input side may be changed once in a preview.")
        seen.add(stream)
        if change.document_id:  # the same check the input route's body guard makes
            await enforce(db, user, "document_id", change.document_id)
        moves.append((change, target_id, side, stream))

    stored_events = await rules.current(db, engagement["id"])  # read once: the "before" and every step start from it
    before = _totals_of(await recalculation_api.run_recalculation(db, engagement, user, line_decisions=stored_events),
                        line_key)
    now, actor = datetime.now(UTC), actor_of(user)
    current: dict[tuple[str, str], dict[str, Any]] = {(str(e["line_key"]), str(e["stream"])): e for e in stored_events}
    for change, target_id, side, stream in moves:
        stored = current.get((line_key, stream))
        record = stored["record"] if stored else rules.new_record(stream)
        inputs = {"option_id": change.option_id, "value": change.value, "unit": change.unit,
                  "reason": change.reason, "document_id": change.document_id}
        make = _mover(target=change.target, target_id=target_id, side=side, action=change.action, inputs=inputs,
                      record=record, actor=actor, now=now,
                      switched=_switched(list(current.values()), line_key, target_id), line_key=line_key)
        proposal = rules.Proposal(line_key, stream, make, stored=stored["record"] if stored else None)
        others = [e for k, e in current.items() if k != (line_key, stream)]
        result = await recalculation_api.run_recalculation(db, engagement, user, line_decisions=others,
                                                           proposal=proposal)
        if not proposal.seen:
            raise HTTPException(status_code=404, detail="No such calculation line. Reload the page to see the "
                                                        "current lines.")
        if not proposal.trace:
            raise HTTPException(status_code=409, detail="This line has no working to decide on yet.")
        if proposal.error is not None:
            with _rules():
                raise proposal.error
        updated = proposal.record
        assert updated is not None
        if change.action in ("accept", "edit", "choose") and side != "company":
            refused = await _refused(db, user, engagement, result, others, {
                "line_key": line_key, "stream": stream, "target": change.target, "target_id": target_id, "side": side,
                "seq": (int(stored["seq"]) if stored else 0) + 1, "record": updated})
            if refused is not None:
                raise _Refused(CODES.get(str(refused.get("reason")), "not_counted"), str(refused.get("message")))
        event = {"line_key": line_key, "stream": stream, "target": change.target, "target_id": target_id, "side": side,
                 "seq": (int(stored["seq"]) if stored else 0) + 1, "record": updated}
        if rules.payload_size(event) > rules.MAX_PAYLOAD_BYTES:  # refused as Accept would refuse it
            with _rules():
                raise rules.RecordTooLarge("This decision's history is too long to record another change. Contact "
                                           "support if you need more.")
        current[(line_key, stream)] = event

    # the line worked once more with every change in place, as if stored: the numbers Accept would give
    working = [current[k] for k in sorted(current)]  # a fixed order, as the stored events are read
    result = await recalculation_api.traced_recalculation(db, engagement, user, line_decisions=working)
    line = next((ln for ln in result.get("calculation_lines", []) if ln.get("key") == line_key), None)
    if line is None:
        raise HTTPException(status_code=404, detail="No such calculation line. Reload the page to see the current "
                                                    "lines.")
    trace = line.get("trace")
    if trace:
        trace = rules.with_decisions(trace, rules.records_of(e for e in working if e["line_key"] == line_key))
        # as the trace endpoint shows it: how many live notes each box has (a read; counts only, never a note's text)
        trace = comment_service.with_note_counts(
            trace, line_key, await comment_service.box_note_counts(db, engagement["id"], line_key))
    after = _totals_of(result, line_key)
    out: dict[str, Any] = {
        "line_key": line_key, "preview": True, "persisted": False,
        "changes": [{"target": c.target, "id": tid, "side": side, "action": c.action,
                     "status": status_of(current[(line_key, stream)]["record"])}
                    for c, tid, side, stream in moves],
        "trace": trace, "before": before, "after": after, "difference": _difference(before, after),
    }
    if line.get("decisions"):
        out["decisions"] = line["decisions"]
    return out


@router.post("/engagements/{engagement_id}/recalculation/lines/{line_key}/preview", response_model=dict[str, Any])
async def preview_line(
    line_key: str,
    body: PreviewBody,
    request: Request,
    user: CurrentUser = Depends(s1_reader),
    engagement: dict[str, Any] = Depends(_visible_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any] | JSONResponse:
    """BE-11n: what the line (its trace, results, category and scope totals) would be with these changes accepted.
    Read-only: nothing is saved until the changes are accepted through the decision routes. Refusals are the
    decision routes' own (409 ``{detail, code}``, 422)."""

    return await _answer(_preview(request, user, engagement, db, line_key=line_key, body=body))
