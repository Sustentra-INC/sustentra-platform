"""The read-only lookups Ask Sustentra may run over one engagement (B-8).

Each lookup answers from the code the screens' own routes run (the same functions, the same caches, the same
access check), so the assistant never sees what the signed-in person could not, and never disagrees with a screen.
Nothing here writes. Every lookup returns a small JSON-able dict and registers the sources it names (``Ref``) so the
answer can cite them; what is returned is cut to ``ask_sustentra.MAX_TOOL_CHARS`` and only the sources still in the
cut text can be cited.

A lookup that fails (a line that does not exist, a store that cannot be read) answers ``{"error": "<sentence>"}``
to the model; it never raises into the request. Text from documents is clipped, never interpreted.
"""

from __future__ import annotations

import asyncio
import logging
import math
import re
import unicodedata
from collections.abc import AsyncIterator, Awaitable, Callable, Collection, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from functools import partial
from typing import Any

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.core.auth import CurrentUser
from backend.app.core.db import set_tenant
from backend.app.domain import fuel_units
from backend.app.services import ask_sustentra as ask
from backend.app.services import calculation_lines as cl
from backend.app.services import ask_claims, ask_fuels, ask_records, ask_words, category_lock, consolidation_basis, data_quality_checks, engagement_setup, methodology_review, workpaper_item_service
from backend.app.services import methodology_assistant as meth
from backend.app.services import request_reply_service as replies
from backend.app.services import request_service
from backend.app.services import request_tree_service as rts
from backend.app.services.ask_claims import (
    BASIS_REFUSAL,
    MEASURE_REFUSAL,
    OVERLAP_REFUSAL,
    PART_REFUSAL,
    SIDE_REFUSAL,
    SUMMARY_REFUSAL,
    UNCOUNTED_REFUSAL,
    ZERO_REFUSAL,
    WHOLE_REFUSAL,
)
from backend.app.services.ask_sustentra import Evidence, Figure, Ref, ToolArgs, ToolCall, Worked, doc_ref
from backend.app.services.ask_words import gas_tonnes, is_number, percent, quantity, quoted, tonnes

logger = logging.getLogger("sustentra.ask")

MAX_ROWS = 60  # list rows one lookup returns before it says "more"
MAX_TEXT = 400  # characters of a free-text field (a request's text, a message)
MAX_VALUES = 150
_UNSAFE = re.compile(r"[\s\[\]]+")


def safe(part: Any) -> str:
    """Part of a ref: no spaces or brackets (so the answer's ``[ref]`` stays one token)."""

    return _UNSAFE.sub("_", str(part))[:200]


def clip(value: Any, limit: int = MAX_TEXT) -> Any:
    if not isinstance(value, str):
        return value
    text = " ".join(value.replace("\x00", "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


@dataclass
class Context:
    engagement: dict[str, Any]
    user: CurrentUser
    sessions: async_sessionmaker[AsyncSession]
    read: dict[str, Any] = field(default_factory=dict)  # what one question has already read (a Context serves one)

    @property
    def engagement_id(self) -> str:
        return str(self.engagement["id"])

    @asynccontextmanager
    async def db(self) -> AsyncIterator[AsyncSession]:
        """A short transaction in the engagement's organization (the person was already checked against the
        engagement; the routes the lookups call check again)."""

        async with self.sessions() as session, session.begin():
            await set_tenant(session, self.engagement["org_id"])
            await session.execute(text("SET TRANSACTION READ ONLY"))  # the lookups never write
            yield session


class Collector(list[Ref]):
    """The sources a lookup names, and the figures of them that ``calculate`` may use (``ref|key``)."""

    def __init__(self) -> None:
        super().__init__()
        self.figures: dict[str, tuple[str, Figure]] = {}
        self.lists: dict[str, ask_records.Listed] = {}
        self.labels: dict[str, int] = {}  # the tags already given, and how often each was asked for

    def append(self, ref: Ref) -> None:
        super().append(ref)
        self.labels.setdefault(ref.label, 1)


def _figure(refs: Collector, ref: str, key: str, value: Any, unit: Any, label: str,
            missing: tuple[str, ...] = (), *, told: str, rounded: Callable[[Any], Any] | None = None, **identity: Any) -> None:
    """``told`` is what the figure is, in the words of a sentence; ``rounded`` how the screens show it."""

    try:
        number = Decimal(str(value).replace(",", "").strip())
    except InvalidOperation:
        return
    if number.is_finite() and unit and isinstance(refs, Collector):
        name = f"{ref}|{key}"
        # two rows under one name (two rows of one page), equal or not: neither may be used
        clash = name in refs.figures
        refs.figures[name] = (ref, Figure(number, "" if clash else str(unit), label, missing, told=told,
                                          shown=_amount(number, str(unit), rounded), **identity))


def _amount(number: Decimal, unit: str, rounded: Callable[[Any], Any] | None = None) -> str:
    show = rounded or (percent if unit == "%" else tonnes if "co2e" in _unit_key(unit) else quantity)
    return ask_words.amount(show(float(number)), unit)


# --- what a figure holds: two of them that share anything are never added -----------------------------------------
# emissions: ("em", scope, source, line, gas); a line's usage: ("use", line, "", ""); a bill: ("use", line, document,
# record). "" stands for all of it.

def emissions(scope: str, source: str = "", line: str = "", gas: str = "") -> frozenset[tuple[str, ...]]:
    return frozenset({("em", scope, source, line, gas)})


def usage(line: str) -> frozenset[tuple[str, ...]]:
    return frozenset({("use", line, "", "")})


def bill(line: str, document_id: str, record: str) -> frozenset[tuple[str, ...]]:
    """One record of a document; ``record`` is "r:<number>" (a document's values) or "s:<period>:<page>" (a schedule)."""

    return frozenset({("use", line, document_id, record)})


def _meet(a: tuple[str, ...], b: tuple[str, ...]) -> bool:
    if a[0] != b[0]:
        return False
    if a[0] == "use" and a[3][:2] != b[3][:2]:  # two ways of naming a record cannot be told apart
        a, b = a[:3], b[:3]
    return all(x == y or not x or not y for x, y in zip(a[1:], b[1:]))


def _inside(part: tuple[str, ...], base: tuple[str, ...]) -> bool:
    return part[0] == base[0] and all(not b or p == b for p, b in zip(part[1:], base[1:]))


@dataclass
class _Totals:
    """What the recalculation says about single records: which are left out of the totals, and which its quality check
    flags as duplicates of each other."""

    lines_left_out: set[str]
    records_left_out: set[tuple[str, str]]  # (document, record label)
    duplicates: dict[str, set[str]]  # record key -> the keys it is flagged against, unless resolved
    rows: dict[str, dict[Any, dict[str, Any]]] | None = None  # document -> value id -> the row the page counts
    awaiting: frozenset[tuple[str, str]] = frozenset()  # (document, record label) the calculation waits on


async def _loaded(ctx: Context, db: AsyncSession) -> Any:
    """The engagement's documents and where they are filed, read once a question."""

    from backend.app.api import evidence_tree as tree_api
    from backend.app.api.engagements import _visible

    if "loaded" not in ctx.read:
        engagement = await _visible(db, ctx.engagement_id, ctx.user)
        service = tree_api._service()
        stamp = await service.cache_stamp(db, engagement)
        ctx.read["loaded"], ctx.read["decisions"] = await tree_api.loaded_for(db, engagement, ctx.user, service, stamp)
    return ctx.read["loaded"]


def _sites(engagement: dict[str, Any]) -> list[dict[str, Any]]:
    settings = engagement.get("settings")
    listed = settings.get("facilities") if isinstance(settings, dict) else None
    return [f for f in listed or [] if isinstance(f, dict) and f.get("name")]


def _site_of(ctx: Context, anchor: Any) -> str:
    """The listed facility a record or a line is anchored to; "" for the company or an unknown one."""

    if not anchor:
        return ""
    if str(anchor).startswith("label:"):
        names = tuple(str(f["name"]) for f in _sites(ctx.engagement))
        called = [name for name, pattern in ask_claims.site_patterns(names) if pattern.search(str(anchor)[6:])]
        return next((n for n in names if n.casefold() == called[0]), "") if len(called) == 1 else ""
    for f in _sites(ctx.engagement):
        ids = {cl.facility_anchor_id(f), cl.slug(cl.facility_anchor_id(f)), cl.slug(cl.planned_facility_anchor(f))}
        if str(anchor) in ids:
            return str(f["name"])
    return ""


async def _recalculation_of(ctx: Context, db: AsyncSession) -> dict[str, Any]:
    """The recalculation, worked out once a question."""

    from backend.app.api import recalculation as recalculation_api

    if "recalculation" not in ctx.read:
        ctx.read["recalculation"] = await recalculation_api.get_recalculation(ctx.engagement_id, user=ctx.user, db=db)
    held: dict[str, Any] = ctx.read["recalculation"]
    return held


async def _totals(ctx: Context, db: AsyncSession) -> _Totals | None:
    """None when the recalculation cannot be read: then no record's value is added to another."""

    if "totals" in ctx.read:
        held: _Totals = ctx.read["totals"]
        return held
    try:
        r = await _recalculation_of(ctx, db)
    except Exception as exc:  # noqa: BLE001
        logger.warning("ask_sustentra: totals not read (%s)", type(exc).__name__)
        return None
    return _keep_totals(ctx, r)


def _keep_totals(ctx: Context, r: dict[str, Any]) -> _Totals:
    duplicates: dict[str, set[str]] = {}
    for key, flags in data_quality_checks.flags_by_record(r.get("quality_checks") or []).items():
        for flag in flags:
            if not flag.get("resolved"):  # a possible duplicate, or an overlap nobody has decided
                duplicates.setdefault(key, set()).add(flag["other_record_key"])
    held = ctx.read["totals"] = _Totals(
        {str(ln.get("key")) for ln in r.get("calculation_lines") or []
         if ln.get("excluded_from_boundary") or ln.get("locked")},
        {(str(x.get("document_id")), str(x.get("record"))) for x in r.get("excluded") or []}, duplicates,
        _page_rows(r),
        frozenset((str(x.get("document_id")), str(x.get("record"))) for x in r.get("awaiting_review") or []
                  if isinstance(x, dict)))
    return held


def _page_rows(r: dict[str, Any]) -> dict[str, dict[Any, dict[str, Any]]] | None:
    """The records each calculation line counts, as the page shows them; None when the lines say nothing of records."""

    lines = [ln for ln in r.get("calculation_lines") or [] if isinstance(ln.get("step1"), dict) and "rows" in ln["step1"]]
    if not lines:
        return None
    out: dict[str, dict[Any, dict[str, Any]]] = {}
    for line in lines:
        for row in line["step1"]["rows"] or []:
            key = row.get("candidate_id") or (row.get("quantity"), row.get("unit"))
            out.setdefault(str(row.get("document_id")), {})[key] = {**row, "line_key": line.get("key")}
    return out


def _page_row(doc: Any, record: Any, rows: dict[Any, dict[str, Any]]) -> dict[str, Any] | None:
    """The page's row for this record, if a line counts it."""

    for item in record.fields.values():
        if item.candidate_id and item.candidate_id in rows:
            return rows[item.candidate_id]
    typed = record.fields.get("activity_quantity")
    if typed is not None and not typed.candidate_id:
        number = _number_of(typed.value)
        return next((row for key, row in rows.items() if isinstance(key, tuple) and number is not None
                     and _number_of(key[0]) == number), None)
    return None


def _record_standing(doc: Any, position: int, record: Any, aside: bool, totals: _Totals) -> str:
    """"summary" (a summary document or company workbook), "counted", or "not_counted"."""

    targets = {slot.target for slot in doc.slots if position in slot.records}
    if doc.canonical_type_id in cl.SUMMARY_TYPES or cl.BLOCK_SUMMARY in targets:
        return "summary"
    lines = targets - cl.FIXED_TARGETS
    if (aside or not lines or lines <= totals.lines_left_out
            or (doc.document_id, record.label) in totals.records_left_out or _held_back(doc, record, totals)):
        return "not_counted"
    return "counted"


def _held_back(doc: Any, record: Any, totals: _Totals) -> bool:
    """A quantity someone accepted that the page still does not count (its fuel type is not accepted, say)."""

    from backend.app.services.reviewed_evidence import REVIEWED

    item = record.fields.get("activity_quantity") or record.fields.get("refrigerant_added")
    return (totals.rows is not None and item is not None and item.status in REVIEWED
            and _page_row(doc, record, totals.rows.get(doc.document_id, {})) is None)


_STANDING = {"summary": "summary document or company workbook: reference only, never added to other values",
             "not_counted": "no: left out of the totals (not filed to a line, excluded, set aside, or another value it needs is not accepted)",
             "waiting": "no: not accepted yet, and only accepted or edited values are in the totals",
             "rejected": "no: rejected",
             "unknown": "not known"}


def _in_totals(standing: str, item: Any) -> dict[str, str]:
    """What a lookup says of a value's place in the totals. ``standing`` is its record's; ``item``: the value, or the
    quantity its record rests on. Only an accepted or edited one counts, whatever line it is filed to."""

    from backend.app.services.reviewed_evidence import REVIEWED

    if standing == "counted" and item is not None and item.status not in REVIEWED:
        standing = "rejected" if item.status == "rejected" else "waiting"
    return {"in_totals": _STANDING[standing]} if standing in _STANDING else {}


def _line_tag(label: Any, level2: Any) -> str:
    """A line's tag: the company-wide lines of two fuels are both "Company-wide", so those say which fuel."""

    name, kind = str(label or ""), str(level2 or "")
    if name.casefold() == "company-wide" and kind:
        return f"{kind}, {name}"
    return name


def _row_in_totals(standing: str, row: dict[str, Any]) -> dict[str, str]:
    """The same of a line schedule's row, which waits while any value it needs does."""

    from backend.app.services.reviewed_evidence import REVIEWED

    decision = row.get("decision")
    if standing == "counted" and (decision not in REVIEWED or row.get("waiting_on")):
        standing = ("rejected" if decision == "rejected" else
                    "not_counted" if decision == "awaiting_other_fields" else "waiting")
    return {"in_totals": _STANDING[standing]} if standing in _STANDING else {}


Tool = Callable[[Context, AsyncSession, ToolArgs, Collector], Awaitable[dict[str, Any]]]


def _pick(source: Any, keys: tuple[str, ...]) -> dict[str, Any]:
    if not isinstance(source, dict):
        return {}
    return {k: source[k] for k in keys if source.get(k) not in (None, "", [])}


def _rows(items: list[Any], limit: int = MAX_ROWS) -> tuple[list[Any], dict[str, int] | None]:
    return items[:limit], ({"shown": limit, "total": len(items)} if len(items) > limit else None)


# --- dates as the screens show them --------------------------------------------------------------------------------

_ISO = re.compile(r"(?<![\w.-])(\d{4})-(\d{2})-(\d{2})(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?(?![\w-]|\.\w)")
_LONG_DECIMAL = re.compile(r"(?<![\w.])(\d+\.\d{5,})(?![\w.])")


def _timed(value: Any) -> bool:
    """A moment, whose day depends on the reader's time zone, which the server does not know."""

    if isinstance(value, str):
        return len(value) > 10 and _ISO.fullmatch(value) is not None
    return isinstance(value, datetime)


def _us_date(match: re.Match[str]) -> str:
    if len(match[0]) > 10:  # a time inside a sentence: left as written, never given a day
        return match[0]
    try:
        return date(int(match[1]), int(match[2]), int(match[3])).strftime("%m/%d/%y")
    except ValueError:
        return match[0]


def said(value: Any, limit: int = MAX_TEXT) -> Any:
    """A sentence the system wrote (a check's or an open item's), with its dates and long decimals as a screen shows."""

    if not isinstance(value, str):
        return value
    value = _LONG_DECIMAL.sub(lambda m: str(quantity(float(m[1]))), _ISO.sub(_us_date, value))
    return clip(value, limit)


def shown_dates(node: Any) -> Any:
    """Every value that is a date and nothing else, as MM/DD/YY. A time is left out: its day is the reader's, not the
    server's. Words around a date are left as written."""

    if isinstance(node, str):
        match = _ISO.fullmatch(node)
        return _us_date(match) if match else node
    if isinstance(node, date):
        return node.strftime("%m/%d/%y")
    if isinstance(node, dict):
        return {k: shown_dates(v) for k, v in node.items() if not _timed(v)}
    if isinstance(node, (list, tuple)):
        return [shown_dates(v) for v in node if not _timed(v)]
    return node


# --- the lookups ---------------------------------------------------------------------------------------------

async def get_engagement(ctx: Context, db: AsyncSession, args: ToolArgs, refs: Collector) -> dict[str, Any]:
    e = ctx.engagement
    settings = engagement_setup.present_settings(e.get("settings"), e["id"])
    refs.append(Ref("eng:setup", "engagement", "Engagement setup"))
    facilities = [
        {"id": f.get("facilityId"), **_pick(f, ("name", "address", "gridRegion"))}
        for f in settings.get("facilities") or [] if isinstance(f, dict)]
    contacts = [{"id": c.get("id"), **_pick(c, ("name", "company", "title"))}
                for c in settings.get("clientContacts") or [] if isinstance(c, dict)]
    assurance = {k: clip(settings.get(k), 200) for k in (
        "regulation", "regulationJurisdiction", "assuranceLevel", "assuranceStandard",
        "conclusionType", "materialityThreshold") if settings.get(k) not in (None, "")}
    # PRO-125: the approach accepted on Methodology review, as on screen; never the old Setup field.
    assurance["boundaryApproach"] = await consolidation_basis.accepted_approach(db, e["id"]) or "not set"
    return {"ref": "eng:setup", "name": clip(e.get("name"), 200), "client": clip(e.get("client_name"), 200),
            "status": e.get("status"),
            "reporting_period": {"start": str(e.get("reporting_period_start") or "") or None,
                                 "end": str(e.get("reporting_period_end") or "") or None},
            "facilities": facilities, "client_contacts": contacts, "assurance": assurance}


_STATUS_FILTERS: dict[str, Callable[[dict[str, Any]], bool]] = {
    "set_aside": lambda d: bool(d.get("set_aside") or d.get("withdrawn")),
    "halted": lambda d: bool(d.get("halted")),
    "partly_read": lambda d: bool(d.get("partly_read")),
    "not_read": lambda d: str(d.get("processing_status") or "").lower() not in {"completed", "complete", "read"},
    "read": lambda d: str(d.get("processing_status") or "").lower() in {"completed", "complete", "read"}
    and not d.get("halted"),
}


async def list_documents(ctx: Context, db: AsyncSession, args: ToolArgs, refs: Collector) -> dict[str, Any]:
    from backend.app.api import documents as documents_api

    listed = await documents_api.list_documents(ctx.engagement_id, user=ctx.user, db=db)
    items = every = [d for d in listed["items"] if isinstance(d, dict)]
    try:
        loaded = await _loaded(ctx, db)
        totals = await _totals(ctx, db)
    except Exception as exc:  # noqa: BLE001 - the list of documents is never lost for want of their values
        logger.warning("ask_sustentra: document values not read (%s)", type(exc).__name__)
        loaded, totals = None, None
    read = {d.document_id: d for d in [*loaded.docs, *loaded.aside]} if loaded else {}
    if args.status.strip().lower() == "not_accepted":
        items = [d for d in items if _review_of(read.get(str(d.get("document_id")))) != "accepted"]
    elif args.status:
        keep = _STATUS_FILTERS.get(args.status.strip().lower())
        if keep is None:
            names = ", ".join([*_STATUS_FILTERS, "not_accepted"])
            return {"error": f"Unknown status '{clip(args.status, 40)}'. Use one of: {names}."}
        items = [d for d in items if keep(d)]
    words = [w for w in args.query.casefold().split() if w]
    if words:
        items = [d for d in items if all(
            w in f"{d.get('file_name') or ''} {d.get('document_type') or ''}".casefold() for w in words)]
    shown, more = _rows(items)
    out = []
    for d in shown:
        doc = read.get(str(d["document_id"]))
        ref = f"doc:{d['document_id']}"
        refs.append(Ref(ref, "document", clip(d.get("file_name"), 120) or "Document", document_id=str(d["document_id"])))
        out.append({"ref": ref, **_pick(d, ("file_name", "document_type", "processing_status", "read_outcome",
                                             "uploaded_by", "uploaded_at")),
                    "uploaded_by_the_client": bool(d.get("uploaded_by_client")),
                    "halted": bool(d.get("halted")), "partly_read": bool(d.get("partly_read")),
                    "set_aside": d.get("set_aside"), **({"halt_reason": clip(d.get("halt_reason"), 200)}
                                                        if d.get("halted") else {}),
                    **({"review": _review_of(doc)} if loaded else {}),
                    **({"quantities": held} if (held := _quantities(ctx, doc, loaded, totals, refs)) else {})})
    result = {**_counted(ctx, refs, "documents", [f"doc:{d['document_id']}" for d in items], len(every)), "documents": out,
              **({"more": more} if more else {})}
    if len(ask.dump(result)) > ask.MAX_RECALCULATION_CHARS:  # very many documents: every name stays, not the figures
        result["documents"] = [{k: v for k, v in d.items() if k != "quantities"} for d in out]
        result["quantities_not_shown"] = "too many documents: narrow with query (a file name or facility)"
    return result


_PAGE = {"documents": ("line", "Supporting documents"), "requests": ("request", "Requests"),
         "missing_months": ("calculation", "Verification"), "facilities": ("engagement", "Engagement setup"),
         "exclusions": ("methodology", "Methodology review")}  # the page a list is of


def _counted(ctx: Context, refs: Collector, what: str, members: list[str], out_of: int,
             listed: ask_records.Listed | None = None) -> dict[str, Any]:
    """A list's own source and count. A lookup's own narrowing is no complete list: only ``list_records`` narrows one."""

    if listed is None and len(members) != out_of:
        return {"count": len(members), "out_of": out_of}
    n = ctx.read["lists"] = ctx.read.get("lists", 0) + 1
    ref = f"calc:list:{n}"
    refs.append(Ref(ref, *_PAGE[what]))
    refs.lists[ref] = listed or ask_records.Listed(what, out_of, out_of, tuple(dict.fromkeys(members)))
    return {"ref": ref, "count": refs.lists[ref].count, "out_of": out_of}


async def list_records(ctx: Context, db: AsyncSession, args: ToolArgs, refs: Collector) -> dict[str, Any]:
    what = args.query.strip().lower()
    found = ask_records.listing(await records(ctx), what, state=args.status.strip().lower(), facility=args.facility.strip(),
                                fuel=args.fuel.strip(), month=args.start.strip())
    if isinstance(found, str):
        return {"error": found}
    result, listed = found
    for row in result["members"]:
        ref = row["ref"]
        refs.append(Ref(ref, "document", row["file_name"], document_id=ref.removeprefix("doc:")) if what == "documents" else
                    Ref(ref, "request", clip(row["title"], 120) or ref, request_id=ref.removeprefix("req:")) if what == "requests" else
                    Ref(ref, *_PAGE[what]))
    shown, more = _rows(result["members"], 150)
    result["quantities"] = [{**q, "quantity": quantity(float(q["quantity"])),
                             **({"site": result["that_are"]["facility"]} if "facility" in result["that_are"] else {}),
                             **({"months": result["that_are"]["months"]} if "months" in result["that_are"] else {})}
                            for q in result.get("quantities", [])]
    if not result["quantities"]:
        del result["quantities"]
    return {**result, **_counted(ctx, refs, what, list(listed.members), listed.out_of, listed),
            "members": shown, **({"more": more} if more else {})}


_QUANTITIES = ("activity_quantity", "refrigerant_added", "refrigerant_recovered")


def _review_of(doc: Any) -> str:
    from backend.app.services.reviewed_evidence import REVIEWED

    states = [f.status for r in (doc.records if doc else []) for f in r.fields.values() if f.status != "rejected"]
    if not states:
        return "no values read"
    done = sum(state in REVIEWED for state in states)
    return "accepted" if done == len(states) else "not accepted" if not done else "partly accepted"


@dataclass(frozen=True)
class _Came:
    activity: dict[str, Any]  # every request's replies, our team's included, as the request list counts them
    replies: dict[str, tuple[int, int]]  # request id -> the client's own replies, and their files


# THE one place that says which replies are the client's answer: what the client wrote, never our own team's messages. A
# client response our team enters for the client is the client's too, once replies can carry that mark: add it here.
_BY_THE_CLIENT = "r.author_kind = :client"


async def _from_the_client(db: AsyncSession, engagement_id: Any) -> _Came:
    rows = await db.execute(
        text("SELECT r.ask_id, count(*) AS replies, coalesce(sum("
             "(SELECT count(*) FROM request_reply_files f WHERE f.reply_id = r.id)), 0) AS files "
             "FROM request_replies r WHERE r.engagement_id = :eid AND r.deleted_at IS NULL AND NOT r.opening "
             f"AND {_BY_THE_CLIENT} GROUP BY r.ask_id"), {"eid": engagement_id, "client": request_service.CLIENT})
    return _Came(await replies.activity(db, engagement_id),
                 {str(row["ask_id"]): (int(row["replies"]), int(row["files"])) for row in rows.mappings()})


def _said_value(item: Any, rejected: bool = False) -> str:
    """A field's reviewed value, or as it was read; of a rejected one only when ``rejected`` asks for it."""

    from backend.app.services.reviewed_evidence import REVIEWED

    if item is None or (item.status == "rejected" and not rejected):
        return ""
    return str((item.value if item.status in REVIEWED else item.extracted) or "")


def _what(record: Any, tags: Collection[tuple[str, str]], rejected: bool = False) -> str:
    """The fuel, energy or refrigerant a record is of, as it was read, in words; "" when nothing says."""

    read = _said_value(record.fields.get("refrigerant_type") or record.fields.get("fuel_type"), rejected)
    if read:
        words = read.replace("_", " ")
        return words if re.search(r"[\d(]", words) else words.lower()
    return next((value for kind, value in sorted(tags) if kind == "category" and value in _ENERGY), "")


def _span(record: Any, rejected: bool = False) -> tuple[str, str]:
    """The period a record gives: its first and last day, "" when it gives none."""

    when = [_said_value(record.fields.get(k), rejected)[:10]
            for k in ("service_period_start", "service_period_end", "service_date", "transaction_date")]
    days = sorted(w for w in when if w)
    return (days[0], days[-1]) if days else ("", "")


_ENERGY = ("electricity", "steam", "heating", "cooling")


def _own_tags(kind: str, record: Any, rejected: bool) -> set[tuple[str, str]]:
    """The fuel or energy type a record gives itself: what a document on no line (set aside, rejected, no facility) is of."""

    from backend.app.services.reviewed_evidence import ELECTRICITY

    out: set[tuple[str, str]] = set()
    energy = _said_value(record.fields.get("energy_type"), rejected)
    thermal = str(cl.THERMAL_LEVEL2.get(cl.thermal_kind(energy) or "") or "").lower()
    if found := "electricity" if kind == ELECTRICITY or energy == "electricity" else next((e for e in _ENERGY if e in thermal), ""):
        out.add(("category", found))
    fuel = ask_fuels.key_of(_said_value(record.fields.get("fuel_type"), rejected))
    if fuel and ask_fuels.known(fuel):
        out.add(("category" if fuel in _ENERGY else "fuel", fuel))
    return out


def _own_site(loaded: Any, decisions: dict[str, Any], doc: Any, kind: str, record: Any, rejected: bool) -> tuple[str, str]:
    """(the facility of a record: the one a reviewer chose for its document, else the one its own name, address or number is
    of, by the rules every bill is placed by; the facility it names itself, when a reviewer chose another)."""

    from backend.app.services.reviewed_evidence import _row_site, place_on_facility

    placed = place_on_facility(loaded.facilities, decisions, doc.document_id, record, loaded.company)
    called = _said_value(record.fields.get("facility_name"), rejected)
    itself = _row_site(loaded.facilities, called, _said_value(record.fields.get("service_address"), rejected), "MOBFUEL" in kind, loaded.company)
    found = placed.facility or (None if placed.ambiguous or placed.conflict else itself)
    other = str(itself["name"]) if itself else called
    site = str(found["name"]) if found else ""
    return site, other if placed.by == "reviewer" and other != site else ""


def _not_in(doc: Any, record: Any, lines: set[str], totals: _Totals) -> str:
    """Why Verification counts a record in no total, when nobody rejected it or set its document aside."""

    return ("not on a calculation line" if not lines else "its calculation line is left out of the totals" if lines <= totals.lines_left_out else
            "left out of the totals" if (doc.document_id, record.label) in totals.records_left_out else "another of its values is not accepted")


def _state_of(doc: Any, loaded: Any, decisions: dict[str, Any], totals: _Totals, site_of: Callable[[Any], str], name_of: Callable[[str], str]) -> ask_records.DocState:
    """One read document as the sentences about it are written from."""

    from backend.app.services.engagement_recalculation_service import record_key_of
    from backend.app.services.reviewed_evidence import REVIEWED

    page = None if totals.rows is None else totals.rows.get(doc.document_id, {})
    kind = str(doc.canonical_type_id or "")
    summary, aside = kind in cl.SUMMARY_TYPES, doc in loaded.aside
    slots = doc.slots or (doc.default_slots if aside else [])  # a document set aside is on no line: where it would be
    lines = [{slot.target for slot in slots if position in slot.records} - cl.FIXED_TARGETS for position in range(len(doc.records))]
    values: list[ask_records.Value] = []
    dropped: list[ask_records.Value] = []
    fields: list[bool] = []
    people: dict[str, None] = {}
    every: set[tuple[str, str]] = set()
    sites: set[str] = set()
    used: list[Any] = []
    flagged, rejected = False, 0
    for position, record in enumerate(doc.records):
        quantities = [record.fields[k] for k in _QUANTITIES if k in record.fields]
        out = bool(quantities) and all(item.status == "rejected" for item in quantities)  # what is known of it is what was rejected
        tags = {t for key in lines[position] for t in ask_claims.tags_of_ref(f"line:{key}")}
        if not any(kind_ != "category" or value in _ENERGY for kind_, value in tags) and not summary:
            tags |= _own_tags(kind, record, out)
        what = _what(record, tags, out)
        if code := ask_claims.REFRIGERANT.search(what):  # as a line's key would say it
            tags.add(("refrigerant", code[1].casefold()))
        every |= tags
        site = site_of(doc.facility_ids[position] if position < len(doc.facility_ids) else None)
        chosen = bool((decisions.get(doc.document_id) or {}).get("facilityId"))
        own, called = _own_site(loaded, decisions, doc, kind, record, out) if not summary and (chosen or not site and (aside or out)) else ("", "")
        if not site and (aside or out):
            site = next((found for key in sorted(lines[position]) if (found := site_of(key.rsplit(":", 1)[-1]))), "") or own
        wide = not site and ("category", "mobile") in tags and any(key.rsplit(":", 1)[-1] == cl.COMPANY_ANCHOR for key in lines[position])
        sites |= {site} if site else set()
        held = (doc.document_id, record.label) in totals.awaiting
        standing = _record_standing(doc, position, record, aside, totals)
        left = _not_in(doc, record, lines[position], totals) if standing == "not_counted" and not aside else ""
        flagged = flagged or any(totals.duplicates.get(record_key_of(x)) for x in (record.parts or [record]))
        unit_field = record.fields.get("activity_unit")
        row = None if page is None or summary else _page_row(doc, record, page)
        if row is not None:
            used.append(row)
        start, end = _span(record, out)
        for key, item in record.fields.items():
            gone = item.status == "rejected"
            rejected += gone
            reviewed = item.status in REVIEWED and not (held and key in _QUANTITIES)
            if not gone:
                fields.append(reviewed)
            if item.status in REVIEWED and item.reviewer:
                people[name_of(str(item.reviewer))] = None
            stated = summary and key.endswith("_total")
            if not (key in _QUANTITIES or stated):
                continue
            number = _number_of(_said_value(item, gone))
            unit = item.unit or _said_value(unit_field, True)
            if row is not None and key == "activity_quantity" and not gone:
                number, unit = _number_of(row.get("quantity")), str(row.get("unit") or unit)
            (dropped if gone else values).append(ask_records.Value(
                number, unit, reviewed, not gone and standing == "counted" and reviewed and (page is None or row is not None), start, end,
                site, what, {"refrigerant_added": "added", "refrigerant_recovered": "recovered"}.get(key, ""), key if stated else "",
                frozenset(tags), gone, wide, "" if gone else left, called if called != site else ""))
    whole = [] if summary else [row for row in (page or {}).values() if row not in used and _number_of(row.get("quantity")) is not None]
    if whole:  # the document's accepted total is what the page counts, in place of its records
        values = [ask_records.Value(_number_of(row["quantity"]), str(row.get("unit") or ""), True, True,
                                    str(row.get("period_start") or "")[:10], str(row.get("period_end") or "")[:10],
                                    next(iter(sites)) if len(sites) == 1 else "", next(iter({v.what for v in values}), ""),
                                    tags=frozenset(every)) for row in whole]
    return ask_records.DocState("", tuple(values), tuple(fields), flagged=flagged, summary=summary, tags=frozenset(every),
                                sites=frozenset(sites), reviewers=tuple(people), kind=kind, rejected=rejected, dropped=tuple(dropped))


async def records(ctx: Context) -> ask_records.Records:
    """Every record an answer's sentences are written from, read from the engagement itself. Raises when it cannot be."""

    from backend.app.api import documents as documents_api
    from backend.app.api.evidence_tree import reviewer_names

    if "records" in ctx.read:  # one question reads the engagement once
        kept: ask_records.Records = ctx.read["records"]
        return kept
    async with ctx.db() as db:
        listed = await documents_api.list_documents(ctx.engagement_id, user=ctx.user, db=db)
        loaded = await _loaded(ctx, db)
        totals = await _totals(ctx, db)
        requests = await workpaper_item_service.list_items(db, ctx.engagement["id"], "ask")
        came = await _from_the_client(db, ctx.engagement["id"])
        decided = await workpaper_item_service.list_items(db, ctx.engagement["id"], methodology_review.KIND)
        approach = await consolidation_basis.accepted_approach(db, ctx.engagement["id"])
        names = await reviewer_names(db, ctx.engagement["org_id"])
    if totals is None:
        raise LookupError("totals not read")
    read = {d.document_id: d for d in [*loaded.docs, *loaded.aside]}
    out = ask_records.Records(sites=tuple(str(f["name"]) for f in _sites(ctx.engagement)),
                              archived=str(ctx.engagement.get("status") or "active") != "active")
    period = [str(ctx.engagement.get(f"reporting_period_{end}") or "") for end in ("start", "end")]
    out.months = ask_records.months_between(*period)
    for item in listed["items"]:
        doc = read.get(str(item.get("document_id")))
        state = ask_records.DocState("") if doc is None else _state_of(
            doc, loaded, ctx.read["decisions"], totals, partial(_site_of, ctx), lambda login: names.get(login.lower(), login))
        status = str(item.get("processing_status") or "").lower()
        halted = ("split" if item.get("halt_code") == "split_into_documents" else "halted" if item.get("halted") or status == "failed" else
                  "partly_read" if item.get("partly_read") else "" if status in {"completed", "complete", "read"} else "not_read")
        if state.fields and halted in ("halted", "not_read"):  # its values are from a read before this one
            halted = "stopped" if halted == "halted" else "again" if status else ""
        aside = bool(item.get("set_aside") or item.get("withdrawn"))
        out.documents[f"doc:{item['document_id']}"] = replace(
            state, values=tuple(replace(v, counted=v.counted and not aside) for v in state.values), name=clip(item.get("file_name"), 120) or "Document", read=halted,
            aside=aside, by_client=bool(item.get("uploaded_by_client")))
    for row in requests:
        ask_ = row.get("payload")
        if isinstance(ask_, dict) and ask_.get("id"):
            s = rts.request_summary(ask_, rts.key_of(ask_), None, came.activity.get(str(ask_.get("id"))))
            digits = re.search(r"\d+", str(s.get("requestNumber") or ""))  # a draft has no number yet
            replied, files = came.replies.get(str(ask_["id"]), (0, 0))
            out.requests[f"req:{safe(s['id'])}"] = ask_records.Asked(
                int(digits[0]) if digits else None, frozenset({str(s.get("state")), str(s.get("status"))}),
                str(s.get("title") or ""), clip(s.get("text")) or "", replied, files)
    out.setup = _setup(ctx, period, approach, {row["item_key"]: row["payload"] for row in decided})
    for entry in _exclusions({row["item_key"]: row["payload"] for row in decided}, Collector()):
        out.exclusions[entry["ref"]] = ("accepted" if entry["review_status"] == "accepted" else "waiting", entry["excluded"])
    gaps = []
    for check in ctx.read["recalculation"].get("quality_checks") or []:
        detail = check.get("detail") or {}
        if absent := detail.get("missing_months") or check.get("missing_months"):
            months = frozenset(m for text_ in absent for m in ask_records.months_between(str(text_), str(text_)))
            gaps.append(ask_records.Gap(f"calc:check:{safe(check.get('id'))}", str(check.get("facility") or ""), ask_claims.check_tags(check),
                                        months, str(said(check.get("message")) or ""), detail.get("coverage_percent") is not None))
    out.gaps = tuple(gaps)
    out.overlaps = _overlaps(ctx.read["recalculation"].get("quality_checks") or [], out, loaded)
    ctx.read["records"] = out
    return out


def _overlaps(checks: list[dict[str, Any]], held: ask_records.Records, loaded: Any) -> tuple[ask_records.Overlap, ...]:
    """The pairs of bills the quality checks still ask about, with what tells the two apart."""

    from backend.app.services.engagement_recalculation_service import record_key_of
    from backend.app.services.facility_identifiers import same_number

    ids = {record_key_of(part): {what: _said_value(record.fields.get(f"{what}_number")) for what in ("account", "meter")}
           for doc in loaded.docs for record in doc.records for part in (record.parts or [record])}
    out = []
    for check in checks:
        if check.get("resolved") or check.get("settled"):
            continue
        keys = {r["record_key"]: f"doc:{r['document_id']}" for r in check.get("record_refs") or []}
        detail = check.get("detail") or {}
        pairs = check.get("record_pairs") or ([list(keys)[:2]] if check.get("trigger") == "revised_bill_replaces_earlier" and len(keys) > 1 else [])
        for a, b in pairs:
            refs = tuple(dict.fromkeys((keys[a], keys[b])))
            if any(r not in held.documents for r in refs):
                continue
            values = [[v for v in held.documents[r].values if v.number is not None] for r in (keys[a], keys[b])]
            months = ask_records.months_between(str(detail.get("overlap_start") or ""), str(detail.get("overlap_end") or "")) or (
                frozenset(m for v in values[0] for m in v.months) & frozenset(m for v in values[1] for m in v.months))
            one, two = ids.get(a, {}), ids.get(b, {})
            what = "" if check.get("trigger") in data_quality_checks.DUPLICATE_TRIGGERS or check.get("trigger") == "revised_bill_replaces_earlier" else next(
                (k for k in ("account", "meter") if one.get(k) and two.get(k) and not same_number(one[k], two[k])), "")
            sites = {v.site for side in values for v in side if not months or v.months & months}
            out.append(ask_records.Overlap(refs, next(iter(sites)) if len(sites) == 1 else "", months, what,
                                           frozenset({one[what].casefold(), two[what].casefold()}) if what else frozenset()))
    return tuple(out)


def _setup(ctx: Context, period: list[str], approach: str | None, decided: dict[str, Any]) -> dict[str, tuple[str, ...]]:
    """The engagement's settings, each as the values it holds; empty for one that is not set."""

    e = ctx.engagement
    settings = engagement_setup.present_settings(e.get("settings"), e["id"])
    gwp = (decided.get("gwp") or {}).get("decision") or {}
    chosen = gwp.get("value") if gwp.get("status") == "accepted" else None
    contacts = [str(c["name"]) for c in settings.get("clientContacts") or [] if isinstance(c, dict) and c.get("name")]
    days = [ask_words.period(day, day) for day in period]
    held: dict[str, list[Any]] = {
            "client": [e.get("client_name")], "contacts": contacts, "period": [" to ".join(days)] if all(days) else [],
            "facilities": [f["name"] for f in _sites(e)],
            "addresses": [f"{f['name']}: {f['address']}" for f in _sites(e) if f.get("address")],
            "approach": [approach], "gwp": [chosen.get("set") if isinstance(chosen, dict) else chosen],
            **{name: [clip(settings.get(key), 200)] for name, key in (
                ("assurance_level", "assuranceLevel"), ("assurance_standard", "assuranceStandard"), ("regulation", "regulation"),
                ("materiality", "materialityThreshold"))}}
    return {name: tuple(str(v) for v in found if v not in (None, "")) for name, found in held.items()}


def _quantities(ctx: Context, doc: Any, loaded: Any, totals: _Totals | None, refs: Collector) -> list[dict[str, Any]]:
    """What one document holds: its quantities per facility and unit, and the totals a company statement or workbook
    states. What is counted is what the page counts (the calculation lines' own rows); records the quality check flags
    against each other are listed one by one, never added up."""

    from backend.app.services.engagement_recalculation_service import record_key_of
    from backend.app.services.reviewed_evidence import REVIEWED

    if doc is None:
        return []
    summary = doc.canonical_type_id in cl.SUMMARY_TYPES
    page = None if totals is None or totals.rows is None else totals.rows.get(doc.document_id, {})
    found: list[_Held] = []
    used: list[Any] = []
    for position, record in enumerate(doc.records):
        standing = "unknown" if totals is None else _record_standing(doc, position, record, doc in loaded.aside, totals)
        site = _site_of(ctx, doc.facility_ids[position] if position < len(doc.facility_ids) else None)
        kind = record.fields.get("refrigerant_type") or record.fields.get("fuel_type")
        unit_field = record.fields.get("activity_unit")
        row = None if page is None or summary else _page_row(doc, record, page)
        if row is not None:
            used.append(row)
        keys = frozenset(record_key_of(x) for x in (record.parts or [record]))
        for key, item in record.fields.items():
            if item.status == "rejected" or not (key in _QUANTITIES or (summary and key.endswith("_total"))):
                continue
            reviewed = item.status in REVIEWED
            number = _number_of(item.value if reviewed else item.extracted)
            unit = item.unit or (str(unit_field.value or unit_field.extracted or "") if unit_field else "")
            if row is not None and key == "activity_quantity":
                number, unit = _number_of(row.get("quantity")), str(row.get("unit") or unit)
            if number is None or not unit:
                continue
            what = str((kind.value or kind.extracted or "") if kind else "")
            says = _what(record, {t for slot in doc.slots if position in slot.records for t in ask_claims.tags_of_ref(f"line:{slot.target}")})
            when = {k: str(v) for k in ("service_period_start", "service_period_end", "service_date",
                                        "transaction_date")
                    if (f := record.fields.get(k)) and (v := f.value if f.status in REVIEWED else f.extracted)}
            counted = reviewed if summary or page is None else row is not None and reviewed
            # as the calculation does: a value filed to a line that nobody has accepted is in no total
            place = standing if counted or summary or not reviewed else "not_counted"
            state = "not_counted" if place == "counted" and not reviewed else place
            if not reviewed and place != "not_counted":
                state += ", not accepted"
            held = totals is not None and (doc.document_id, record.label) in totals.awaiting
            found.append(_Held(key, site, unit, what, state, place, _in_totals(place, item), reviewed and not held,
                               counted, not reviewed, number, record.record_index,
                               position, keys, when, says))
    for row in (page or {}).values():  # a document's accepted total is a row of its own
        if row not in used and (number := _number_of(row.get("quantity"))) is not None and row.get("unit"):
            index = len(found)
            found.append(_Held("activity_quantity", "", str(row["unit"]), "", "counted", "counted", {}, True, True, False, number, None,
                               -1 - index, frozenset(), {"service_period_start": str(row.get("period_start") or ""),
                                                         "service_period_end": str(row.get("period_end") or "")}))
    groups: dict[tuple[str, str, str, str, str], list[_Held]] = {}
    for one in found:
        groups.setdefault((one.key, one.site, one.unit, one.what, one.state), []).append(one)
    out = []
    for rows in groups.values():
        every = frozenset().union(*(r.keys for r in rows))
        duplicates = totals.duplicates if totals else {}
        apart = [r for r in rows if len(rows) > 1
                 and any(duplicates.get(k, set()) & (every - r.keys) for k in r.keys)]
        together = [r for r in rows if r not in apart]
        for n, group in enumerate(([together] if together else []) + [[r] for r in apart]):
            separate = group[0] in apart
            entry = _quantity_entry(doc, group, totals, refs, summary, f"|record {n + 1}" if separate else "")
            if entry is None:
                continue
            if separate:
                entry["not_added"] = ("flagged as a possible duplicate of, or overlapping with, another record of this "
                                      "document: listed on its own, a person decides")
            out.append(entry)
    return out


@dataclass(frozen=True)
class _Held:
    key: str
    site: str
    unit: str
    what: str
    state: str  # what the model reads in the figure's name
    standing: str  # of its record, for ``calculate``: whether it may be added once it is accepted
    in_totals: dict[str, str]
    accepted: bool
    counted: bool
    pending: bool
    number: Decimal
    index: Any
    position: int
    keys: frozenset[str]
    when: dict[str, str]
    says: str = ""  # its fuel, energy or refrigerant in words


def _quantity_entry(doc: Any, group: list[_Held], totals: _Totals | None, refs: Collector, summary: bool,
                    suffix: str) -> dict[str, Any] | None:
    from backend.app.services.engagement_recalculation_service import DATA_POINTS

    first = group[0]
    key, site, unit, what = first.key, first.site, first.unit, first.what
    total = sum((r.number for r in group), Decimal(0))
    if not math.isfinite(float(total)):
        return None
    ref = f"doc:{doc.document_id}"
    name = clip(doc.document.get("file_name"), 120) or "Document"
    starts = [d for r in group for k, d in r.when.items() if k != "service_period_end" and d]
    ends = [d for r in group for k, d in r.when.items() if k != "service_period_start" and d]
    period = {"service_period_start": min(starts), "service_period_end": max(ends)} if starts and ends else {}
    keys = frozenset().union(*(r.keys for r in group))
    flagged = frozenset().union(*((totals.duplicates.get(k, set()) for k in keys) if totals else ()))
    positions = {r.position for r in group}
    lines = sorted({slot.target for slot in doc.slots if positions & set(slot.records)} - cl.FIXED_TARGETS)
    covers = frozenset().union(*(bill("", doc.document_id, f"r:{r.index}") for r in group))
    pending = frozenset(f"{doc.document_id}:{r.index}" for r in group if r.pending)
    identity: dict[str, Any] = {"measure": "activity" if key == "activity_quantity" else f"field:{key}",
                                "covers": covers}
    label_field = _field_label(key)
    if summary and key.endswith("_total"):  # a company's own total: the reported side of that comparison
        identity = {"measure": "co2e", "side": "reported", "covers": _covers_of_total(key),
                    "basis": "market" if "market" in key else "location" if key.startswith("scope2") else ""}
        unit = "t CO2e" if unit.casefold() == "tco2e" else unit
        label_field = next((label for k, label, *_ in DATA_POINTS if k == key), label_field)
    label = name  # what a source label calls a document: its file name, never an internal field or fuel key
    figure = f"quantity|{key}|{site}|{what}|{first.state}{suffix}".replace(";", ",")
    stated = summary and key.endswith("_total")
    flow = {"refrigerant_added": " added", "refrigerant_recovered": " recovered"}.get(key, "")
    told = (f"{ask_records.stated_of(key)} as stated by the company in {quoted(name, 120)}" if stated else
            _told(name, f"{ask_fuels.in_words(first.says)}{flow}", quoted(site) if site else "", ask_words.period(*period.values()) if period else ""))
    _figure(refs, ref, figure, total, unit, label, standing=first.standing, records=keys, duplicates=flagged, pending=pending,
            told=told, short=quoted(name, 120), rounded=quantity, **identity)
    return {"ref": ref, "figure": f"{ref}|{figure}", "field": label_field,
            "reported" if stated else "quantity": quantity(float(total)), "unit": unit,
            **({"total_of": key} if stated else {}), **({"on_line": lines} if lines else {}),
            **({"site": site} if site else {}), **({"of": what} if what else {}),
            **period, "accepted": all(r.accepted for r in group),
            **({"records": len(group)} if len(group) > 1 else {}), **first.in_totals}


def _told(name: str, *about: str) -> str:
    """What a figure is of, in a sentence: the record's own name in quotation marks, and what is known of it."""

    held = ", ".join(" ".join(a.split()) for a in about if a.strip())
    return f"{quoted(name, 120)} ({held})" if held else quoted(name, 120)


def _covers_of_total(key: str) -> frozenset[tuple[str, ...]]:
    return emissions("2" if key.startswith("scope2") else "3" if key.startswith("scope3") else "1")


def _number_of(value: Any) -> Decimal | None:
    try:
        number = Decimal(str(value).replace(",", "").strip())
    except InvalidOperation:
        return None
    return number if number.is_finite() and math.isfinite(float(number)) else None


def _ai_check(item: Any) -> dict[str, Any]:
    """The agreement check on one value: its state and, on a disagreement, what Sustentra's AI read instead."""

    from backend.app.services import ai_value_check

    state = item.ai_check or ai_value_check.NOT_CHECKED
    out: dict[str, Any] = {"ai_check": state}
    if state == ai_value_check.DISAGREE and item.ai_alternative:
        out["ai_read"] = clip(item.ai_alternative.get("value"), 200)
        if item.ai_alternative.get("unit"):
            out["ai_read_unit"] = item.ai_alternative["unit"]
    return out


def _field_label(name: str) -> str:
    from backend.app.services.evidence_tree_service import FIELD_LABELS

    return FIELD_LABELS.get(name, name.replace("_", " ").capitalize())


async def get_document_values(ctx: Context, db: AsyncSession, args: ToolArgs, refs: Collector) -> dict[str, Any]:
    from backend.app.services import ai_value_check
    from backend.app.services.engagement_recalculation_service import record_key_of
    from backend.app.services.reviewed_evidence import REVIEWED

    check_on = ai_value_check.enabled()
    wanted = args.document_id.strip().removeprefix("doc:")
    if not wanted:
        return {"error": "document_id is required (take it from list_documents)."}
    loaded = await _loaded(ctx, db)
    doc = next((d for d in [*loaded.docs, *loaded.aside] if d.document_id == wanted), None)
    if doc is None:
        return {"error": "No such document on this engagement.", "document_id": clip(wanted, 100)}
    totals = await _totals(ctx, db)
    base = f"doc:{wanted}"
    refs.append(Ref(base, "document", clip(doc.document.get("file_name"), 120) or "Document", document_id=wanted))
    values: list[dict[str, Any]] = []
    file = clip(doc.document.get("file_name"), 120) or "Document"
    for position, record in enumerate(doc.records):
        standing = "unknown" if totals is None else _record_standing(doc, position, record, doc in loaded.aside, totals)
        keys = frozenset(record_key_of(x) for x in (record.parts or [record]))
        flagged = frozenset().union(*((totals.duplicates.get(k, set()) for k in keys) if totals else ()))
        on_line = sorted({slot.target for slot in doc.slots if position in slot.records} - cl.FIXED_TARGETS)
        site = _site_of(ctx, doc.facility_ids[position] if position < len(doc.facility_ids) else None)
        where = {**({"on_line": on_line} if on_line else {}), **({"site": site} if site else {})}
        for name in ("service_period_start", "service_period_end"):
            item = record.fields.get(name)
            said = item and (item.value if item.status in REVIEWED else item.extracted)
            if isinstance(said, str):
                where[name] = said
        rests_on = record.fields.get("activity_quantity") or record.fields.get("refrigerant_added")
        for name, item in record.fields.items():
            reviewed = item.status in REVIEWED
            ref_page = (item.source_reference or {}).get("page_number")
            page = ref_page if isinstance(ref_page, int) and not isinstance(ref_page, bool) and ref_page > 0 else None
            sheet = (item.source_reference or {}).get("sheet_name") or None
            cell = (item.source_reference or {}).get("cell_or_range") or None
            ref = doc_ref(wanted, page=page, sheet=sheet, cell=cell)
            refs.append(Ref(ref, "document", f"{clip(doc.document.get('file_name'), 80) or 'Document'}"
                            + (f", p. {page}" if page else f", {sheet}!{cell}" if (sheet or cell) else ""),
                            document_id=wanted, page=page, sheet=sheet, cell=cell))
            shown = item.value if reviewed else item.extracted
            if item.status != "rejected":
                _figure(refs, ref, f"{_field_label(name)}|{record.record_index}", shown, item.unit, _field_label(name),
                        measure="activity" if name == "activity_quantity" else f"field:{name}",
                        covers=bill("", wanted, f"r:{record.record_index}"), standing=standing, records=keys,
                        duplicates=flagged, short=quoted(file, 120), told=_told(file, _field_label(name).lower(), quoted(site) if site else "", ask_words.period(*_span(record))),
                        pending=frozenset() if reviewed else frozenset({f"{wanted}:{record.record_index}"}))
            values.append({
                "ref": ref, "record": record.record_index, "field": _field_label(name), "value": clip(shown, 200),
                "unit": item.unit, "review_state": item.status,
                **_in_totals(standing, item if name in _QUANTITIES else rests_on),
                **({"possible_duplicate_or_overlap": True} if flagged else {}), **where,
                **({"as_read": clip(item.extracted, 200)} if reviewed and item.extracted != item.value else {}),
                **({"flags": list(item.flags)} if item.flags else {}),
                **(_ai_check(item) if check_on else {})})
    rows, more = _rows(values, MAX_VALUES)
    return {"ref": base, "file_name": clip(doc.document.get("file_name"), 200),
            "set_aside": doc in loaded.aside, "values": rows, "count": len(values), **({"more": more} if more else {})}


async def get_evidence_tree(ctx: Context, db: AsyncSession, args: ToolArgs, refs: Collector) -> dict[str, Any]:
    from backend.app.api import evidence_tree as tree_api

    facility = args.facility.strip() or None
    tree = await tree_api.get_evidence_tree(ctx.engagement_id, facility, ctx.user, db)

    def doc_row(d: dict[str, Any]) -> dict[str, Any]:
        ref = f"doc:{d['document_id']}"
        refs.append(Ref(ref, "document", clip(d.get("file_name"), 120) or "Document", document_id=str(d["document_id"])))
        return {"ref": ref, **_pick(d, ("file_name", "period_start", "period_end", "facility_name", "detected_type",
                                        "values", "accepted", "flags", "ai_check",
                                        "ai_disagrees_open")),
                **({"partly_read": True} if d.get("partly_read") else {}), **({"halted": True} if d.get("halted") else {})}

    blocks = tree.get("blocks") or {}
    lines: list[dict[str, Any]] = []
    for scope in (blocks.get("supporting") or {}).get("scopes") or []:
        for category in scope.get("categories") or []:
            for level2 in category.get("level2s") or []:
                for entry in level2.get("lines") or []:
                    line = entry.get("line") or {}
                    key = str(line.get("key"))
                    ref = f"line:{safe(key)}"
                    tag = _line_tag(line.get("label"), line.get("level2_label") or level2.get("label"))
                    refs.append(Ref(ref, "line", clip(tag, 120) or key, line_key=key))
                    lines.append({"ref": ref, "line_key": key, "label": clip(line.get("label"), 120),
                                  "scope": scope.get("label"), "category": category.get("label"),
                                  "counts": _pick(entry.get("counts"), ("documents", "values", "accepted", "to_review",
                                                                        "issues")),
                                  "locked": bool(line.get("locked")),
                                  "documents": [doc_row(d) for d in (entry.get("documents") or [])[:MAX_ROWS]]})
    unassigned = [doc_row(d) for d in ((blocks.get("supporting") or {}).get("unassigned") or [])[:MAX_ROWS]]
    summary = [doc_row(d) for d in (blocks.get("summary") or [])[:MAX_ROWS]]
    aside = [{"ref": f"doc:{d.get('document_id')}", **_pick(d, ("file_name", "reason", "set_aside", "state"))}
             for d in (tree.get("set_aside") or [])[:MAX_ROWS] if isinstance(d, dict) and d.get("document_id")]
    for entry in aside:
        refs.append(Ref(entry["ref"], "document", clip(entry.get("file_name"), 120) or "Document",
                        document_id=str(entry["ref"]).removeprefix("doc:")))
    return {"facilities": [_pick(f, ("facility_id", "name")) for f in tree.get("facilities") or []],
            "lines": lines, "summary_documents": summary, "unassigned_documents": unassigned,
            "set_aside_documents": aside}


async def get_line_schedule(ctx: Context, db: AsyncSession, args: ToolArgs, refs: Collector) -> dict[str, Any]:
    from backend.app.api import evidence_tree as tree_api
    from backend.app.services.reviewed_evidence import REVIEWED

    key = args.line_key.strip().removeprefix("line:")
    if not key or not rts.KEY_SHAPE.match(key):
        return {"error": "line_key is required (take it from get_evidence_tree)."}
    schedule = await tree_api.get_line_schedule(ctx.engagement_id, key, ctx.user, db)
    line_ref = f"line:{safe(key)}"
    line = schedule.get("line") or {}
    tag = _line_tag(line.get("label"), line.get("level2_label"))
    refs.append(Ref(line_ref, "line", clip(tag, 120) or key, line_key=key))
    totals = await _totals(ctx, db)
    if totals is None:
        standing = "unknown"
    elif key in totals.lines_left_out or key.endswith(cl.GENERAL_SUFFIX) or key in cl.FIXED_TARGETS:
        standing = "not_counted"
    else:
        standing = "counted"
    anchor = _site_of(ctx, key.rsplit(":", 1)[-1])
    loaded = None
    if not anchor:
        try:
            loaded = await _loaded(ctx, db)
        except Exception as exc:  # noqa: BLE001 - the schedule stands without sites; a site named is then refused
            logger.warning("ask_sustentra: sites not read (%s)", type(exc).__name__)
    docs = {} if loaded is None else {d.document_id: {_site_of(ctx, f) for f in getattr(d, "facility_ids", [])}
                                      for d in loaded.docs}
    coverage = []
    for month in schedule.get("coverage") or []:
        row = _pick(month, ("month", "status", "quantity", "unit", "document_ids", "flags", "waiting_on"))
        coverage.append({**row, **({"quantity": quantity(row["quantity"])} if "quantity" in row else {})})
    values = []
    for v in (schedule.get("values") or [])[:MAX_VALUES]:
        did = str(v.get("document_id"))
        ref = doc_ref(did, page=v.get("page"))
        refs.append(Ref(ref, "document", f"{clip(v.get('file_name'), 80) or 'Document'}"
                        + (f", p. {v['page']}" if v.get("page") else ""), document_id=did,
                        page=v.get("page") if isinstance(v.get("page"), int) else None, line_key=key))
        here = docs.get(did) or set()
        site = anchor or (next(iter(here)) if len(here) == 1 else "")
        where = {"line_key": key, **({"site": site} if site else {})}
        picked = _pick(v, ("service_period_start", "service_period_end", "quantity", "unit", "file_name",
                           "decided_by", "decided_at", "decision", "waiting_on", "rejected_fields", "ai_check"))
        if "quantity" in picked:
            month = _ISO.sub(_us_date, str(v.get("service_period_start") or ""))
            accepted = v.get("decision") in REVIEWED and not v.get("waiting_on")
            flagged = frozenset(str(f.get("other_record_key")) for f in v.get("quality") or []
                                if isinstance(f, dict) and not f.get("resolved"))
            if v.get("decision") != "rejected":
                _figure(refs, ref, f"quantity|{month}", picked["quantity"], picked.get("unit"),
                        clip(v.get("file_name"), 80) or "Document", measure="activity",
                        covers=bill(key, did, f"s:{month}:{v.get('page')}"), standing=standing,
                        records=frozenset({str(v["record_key"])}) if v.get("record_key") else frozenset(),
                        duplicates=flagged, told=_told(clip(v.get("file_name"), 120) or "Document", quoted(tag) if tag else "", quoted(site) if site else "", ask_words.period(
                            str(v.get("service_period_start") or ""), str(v.get("service_period_end") or ""))),
                        pending=frozenset() if accepted else frozenset({f"{did}:{month}:{v.get('page')}"}))
            picked["quantity"] = quantity(picked["quantity"])
        values.append({"ref": ref, **picked, **where,
                       **_row_in_totals(standing, v),
                       **({"ai_read": clip((v.get("ai_read") or {}).get("value"), 200)}
                          if v.get("ai_check") == "disagree" and v.get("ai_read") else {}),
                       **({"date_missing": True} if v.get("date_missing") else {}),
                       **({"quality": v.get("quality")} if v.get("quality") else {})})
    disagreed: dict[str, int] = {}  # per month, the rows Sustentra's AI read differently (only while the check is on)
    for v in schedule.get("values") or []:
        if v.get("ai_check") == "disagree":
            month = str(v.get("service_period_start") or "")[:7] or "no_date"
            disagreed[month] = disagreed.get(month, 0) + 1
    return {"ref": line_ref, "line_key": key, "label": clip(line.get("label"), 120), "calculated": schedule.get("calculated"),
            "calculation_blocked": said(schedule.get("calculation_blocked"), 300),
            "reporting_period": schedule.get("reporting_period"),
            "coverage": coverage, "values": values,
            "history_total": schedule.get("history_total"),
            **({"ai_disagrees_by_month": disagreed} if disagreed else {})}


def _calc_ref(refs: Collector, ref: str, label: str, **kw: Any) -> str:
    refs.append(Ref(ref, "calculation", label, **kw))
    return ref


SECTIONS = ("lines", "comparisons", "needs_input", "awaiting_review", "excluded", "quality_checks",
            "partly_read_documents")
EXAMPLES = 10  # rows of a side list in the whole picture; the rest is counted and can be read by its name
KIND_EXAMPLES = 3  # open items shown of one kind
_GAS_POINT = re.compile(r"^scope[12](?:_market)?_(?:co2|ch4|n2o|hfcs|pfcs|sf6|nf3)$")


def _labelled(refs: Collector, ref: str, label: str, **kw: Any) -> str:
    """A calculation source whose tag says which item it opens: never two tags with the same words."""

    base = clip(label, 90)
    text, n = base, refs.labels.get(base, 0)
    while text in refs.labels:
        n += 1
        text = f"{clip(label, 85)} ({n})"
    if n:
        refs.labels[base] = n
    return _calc_ref(refs, ref, text, **kw)


def _named(prefix: str, *which: Any) -> str:
    found = next((str(w) for w in which if w not in (None, "")), "")
    return f"{prefix}: {said(found.replace('_', ' ') if ' ' not in found else found, 70)}" if found else prefix


def _totals_of(node: Any) -> Any:
    if isinstance(node, dict):
        return {k: _totals_of(v) for k, v in node.items()}
    if isinstance(node, list):
        return [_totals_of(v) for v in node]
    return tonnes(node) if isinstance(node, float) else node


def _gaps(r: dict[str, Any], node_key: str) -> tuple[str, ...]:
    """What is really still open on this one total, from its own node of the roll-up; empty when nothing can be named.
    A switched-off category is not open, though it leaves its total "partial"."""

    rollup: dict[str, Any] = r.get("rollup") or {}
    nodes: dict[str, Any] = rollup.get("nodes") or {}
    node: dict[str, Any] | None = nodes.get(node_key)
    if node is None:
        outputs: list[dict[str, Any]] = rollup.get("final_outputs") or []
        empty: dict[str, Any] = {}
        node = next((f for f in outputs if f.get("key") == node_key), empty)
    if (node.get("status") or node.get("completeness")) == "complete":
        return ()
    off = set(node.get("excludes_locked") or [])
    return tuple(f"{str(m.get('source') or '').replace('_', ' ')}: {str(m.get('reason') or 'open').replace('_', ' ')}"
                 for m in node.get("missing") or [] if category_lock.SOURCE_CATEGORY.get(str(m.get("source"))) not in off)


_POINT_SOURCES = {"stationary_combustion_total": ("1", "stationary"), "mobile_combustion_total": ("1", "mobile"),
                  "fugitive_total": ("1", "fugitive")}
_PURCHASED = re.compile(r"^purchased_(electricity|steam|heating|cooling)(_market)?_total$")
_GAS_KEY = re.compile(r"^scope([12])(_market)?_(co2|ch4|n2o|hfcs|pfcs|sf6|nf3)$")


def _point_identity(key: str, unit: str) -> dict[str, Any]:
    """What a comparison's figure is; {} when it is not known, so it is never combined."""

    measure, basis, gas = "co2e", "", ""
    if key == "scope1_total":
        scope, source = "1", ""
    elif key in ("scope2_location_total", "scope2_market_total"):
        scope, source, basis = "2", "", "market" if "market" in key else "location"
    elif key in _POINT_SOURCES:
        scope, source = _POINT_SOURCES[key]
    elif found := _PURCHASED.match(key):
        scope, source, basis = "2", found[1], "market" if found[2] else "location"
    elif found := _GAS_KEY.match(key):
        scope, source, gas = found[1], "", found[3]
        basis = ("market" if found[2] else "location") if scope == "2" else ""
        if "co2e" not in _unit_key(unit):
            measure = f"mass:{gas}"
    elif key == "biogenic_co2":
        scope, source, gas, measure = "1", "", "biogenic", "mass:biogenic"
    else:
        return {}
    return {"measure": measure, "basis": basis, "covers": emissions(scope, source, "", gas)}


_LINE_NODES = {"stationary": "stationary_combustion_total", "mobile": "mobile_combustion_total",
               "fugitive": "fugitive_total", "steam": "purchased_steam_total"}


def _line_source(line: dict[str, Any]) -> str:
    towards = str(line.get("counts_toward") or "")
    if towards == "purchased_energy":
        return str(line.get("level2_key") or "").lower()
    return towards if towards in _LINE_NODES else ""


def _recalculation_rows(r: dict[str, Any], refs: Collector,
                        sites: Callable[[str], str] = lambda anchor: "") -> dict[str, Any]:
    """Every list of the recalculation, whole, as the model reads it."""

    comparisons = []
    for c in r.get("comparisons") or []:
        if not isinstance(c, dict) or not c.get("key"):
            continue
        key = str(c["key"])
        ref = _calc_ref(refs, f"calc:{safe(key)}", clip(c.get("data_point"), 100) or key)
        row = _pick(c, ("data_point", "unit", "reported", "recalculated", "difference", "difference_pct", "status",
                        "reason", "message"))
        round_to = gas_tonnes if _GAS_POINT.match(key) else tonnes
        lacking = _gaps(r, key)
        label = clip(c.get("data_point"), 80) or key
        identity = _point_identity(key, str(c.get("unit") or ""))
        for name in ("reported", "recalculated"):
            if is_number(row.get(name)):
                _figure(refs, ref, name, row[name], c.get("unit"), f"{label}, {name}",
                        lacking if name == "recalculated" else (), side=name, rounded=round_to,
                        told=f"{label}, {'recalculated by Sustentra' if name == 'recalculated' else 'reported by the company'}", **identity)
        for name in ("reported", "recalculated", "difference"):
            if name in row:
                row[name] = round_to(row[name])
        if "difference_pct" in row:
            row["difference_pct"] = percent(row["difference_pct"])
        if "message" in row:
            row["message"] = said(row["message"])
        comparisons.append({"ref": ref, **row, **({"inputs_incomplete": True} if lacking else {})})
    lines = []
    for ln in r.get("calculation_lines") or []:
        if not isinstance(ln, dict) or not ln.get("key"):
            continue
        key = str(ln["key"])
        ref = f"line:{safe(key)}"
        tag = _line_tag(ln.get("label"), ln.get("level2"))
        refs.append(Ref(ref, "line", clip(tag, 120) or key, line_key=key))
        results = ln.get("results") or {}
        total = (ln.get("step1") or {}).get("total")
        if isinstance(total, dict):
            total = {**total, **({"quantity": quantity(total["quantity"])} if "quantity" in total else {})}
        by_gas = results.get("gas_co2e_t")
        label = clip(tag, 80) or key
        source = _line_source(ln)
        node_key = _LINE_NODES.get(source) or (f"purchased_{source}_total" if source else "")
        lacking = _gaps(r, node_key) if ln.get("inputs_incomplete") else ()
        raw = (ln.get("step1") or {}).get("total")  # unrounded, for calculate
        step1 = raw if isinstance(raw, dict) else {}
        # the key's anchor, or the line's own label where it is a listed facility's name
        site = sites(key.rsplit(":", 1)[-1]) or sites(f"label:{ln.get('label') or ''}")
        scope = {"s1": "1", "s2": "2", "scope1": "1", "scope2": "2"}.get(str(ln.get("scope") or ""), "")
        told = _told(tag or key, "" if not site or site in tag else quoted(site), f"Scope {scope}" if scope else "")
        where = {"line_key": key, **({"site": site} if site else {})}
        held: dict[str, Any] = {}  # a line left out of the boundary, or of no known source, has no place in a total
        if scope and source and not ln.get("excluded_from_boundary") and ln.get("category") != "biogenic":
            held = {"measure": "co2e", "covers": emissions(scope, source, key)}
        _figure(refs, ref, "total_co2e_t", results.get("total_co2e_t"), "t CO2e", label, lacking,
                side="recalculated", basis="location" if scope == "2" else "", short=quoted(tag or key, 120),
                told=f"{told}{' (location-based)' if scope == '2' else ''}, recalculated by Sustentra", **held)
        _figure(refs, ref, "reported_total_co2e_t", ln.get("reported_total_co2e_t"), "t CO2e", label,
                side="reported", basis="unknown" if scope == "2" else "", short=quoted(tag or key, 120), **held,  # which basis was reported is not said
                told=f"{told}{' (basis not stated)' if scope == '2' else ''}, reported by the company")
        _figure(refs, ref, "activity_total", step1.get("quantity"), step1.get("unit"), label, lacking,
                measure="activity", covers=usage(key), told=f"{told}, quantity used",
                standing="not_counted" if ln.get("excluded_from_boundary") else "counted")
        row = {"ref": ref, **where,
               **_pick(ln, ("label", "scope", "category", "level2", "counts_toward", "status")),
               "reported_total_co2e_t": tonnes(ln.get("reported_total_co2e_t")),
               "difference_t": tonnes(ln.get("difference_t")),
               "activity_total": quantity(total), "total_co2e_t": tonnes(results.get("total_co2e_t")),
               "co2e_t_by_gas": {g: tonnes(v) for g, v in by_gas.items()} if isinstance(by_gas, dict) else by_gas,
               # the company side: where its figures came from ("workbook" | "typed" | None); the company's own stated
               # total is reported_total_co2e_t, apart from the CO2e Sustentra computed from the company's activity
               "company_source": ln.get("company_source"),
               "co2e_t_computed_by_sustentra_from_company_activity": tonnes(results.get("company_total_co2e_t")),
               "difference_to_computed_from_company_activity_t": tonnes(results.get("difference_to_company_t")),
               "company_workbook_unusable": ln.get("company_workbook_unusable"),
               "inputs_incomplete": ln.get("inputs_incomplete") or None,
               # Claire's Q2: why the recomputed figures are empty (awaiting Accept on Methodology review)
               "recomputed_awaiting": ln.get("recomputed_awaiting"),
               "excluded_from_boundary": ln.get("excluded_from_boundary") or None,
               "flags": ln.get("flags")}
        always = ("total_co2e_t", "company_source", "co2e_t_computed_by_sustentra_from_company_activity")
        lines.append({k: v for k, v in row.items() if k in always or v not in (None, "", [], {})})

    def open_row(at: tuple[int, dict[str, Any]]) -> dict[str, Any]:
        i, n = at
        ref = _labelled(refs, f"calc:input:{safe(n.get('key') or i)}",
                        _named("Needs input", n.get("message"), n.get("kind")))
        return {"ref": ref, **_pick(n, ("kind", "category", "document_id")), "message": said(n.get("message"))}

    # one per pair of overlapping bills as well: worded only when read, as the checks are
    open_items = _Worded([(i, n) for i, n in enumerate(r.get("needs_input") or []) if isinstance(n, dict)], open_row,
                         kind=lambda at: str(at[1].get("kind") or "other"))
    awaiting = []
    for a in r.get("awaiting_review") or []:
        if isinstance(a, dict) and a.get("document_id"):
            ref = _labelled(refs, f"calc:review:{safe(a['document_id'])}:{safe(a.get('record'))}",
                            _named("Waiting for review", a.get("record"), a.get("category")),
                            document_id=str(a["document_id"]))
            awaiting.append({"ref": ref, **_pick(a, ("document_id", "record", "fields", "category"))})
    excluded = []
    for i, x in enumerate(r.get("excluded") or []):
        if isinstance(x, dict):
            ref = _labelled(refs, f"calc:excluded:{i}",
                            _named("Left out of the totals", x.get("file_name"), x.get("record"), x.get("category")))
            excluded.append({"ref": ref, **_pick(x, ("document_id", "record", "category", "file_name")),
                             "reason": said(x.get("reason"))})

    def check_row(q: dict[str, Any]) -> dict[str, Any]:
        ref = _labelled(refs, f"calc:check:{safe(q['id'])}",
                        _named("Quality check", q.get("message"), q.get("trigger")))
        detail = q.get("detail") if isinstance(q.get("detail"), dict) else {}
        return {"ref": ref, **_pick(q, ("trigger", "severity", "category", "facility", "documents")),
                "message": said(q.get("message")), **_pick(detail, ("missing_months", "coverage_percent"))}

    # bills of one month make a check per pair, tens of thousands: a row is worded only when it is read
    checks = _Worded([q for q in r.get("quality_checks") or [] if isinstance(q, dict) and q.get("id")], check_row)
    partly = [_pick(p, ("document_id", "file_name", "reason")) for p in r.get("partly_read_documents") or []
              if isinstance(p, dict)]
    return {"lines": lines, "comparisons": comparisons, "needs_input": open_items, "awaiting_review": awaiting,
            "excluded": excluded, "quality_checks": checks, "partly_read_documents": partly}


class _Worded(Sequence[dict[str, Any]]):
    """Rows built as they are read, each once."""

    def __init__(self, items: Sequence[Any], build: Callable[[Any], dict[str, Any]],
                 kind: Callable[[Any], str] = lambda item: "other") -> None:
        self.items, self.build, self.kind = items, build, kind
        self.built = dict[int, dict[str, Any]]()

    def __len__(self) -> int:
        return len(self.items)

    def __getitem__(self, at: Any) -> Any:
        if isinstance(at, slice):
            return _Worded(self.items[at], self.build, self.kind)
        if at not in self.built:
            self.built[at] = self.build(self.items[at])
        return self.built[at]

    def of_kind(self, wanted: str) -> _Worded:
        return _Worded([x for x in self.items if self.kind(x).lower() == wanted], self.build, self.kind)

    def kinds(self) -> dict[str, _Worded]:
        found: dict[str, list[Any]] = {}
        for item in self.items:
            found.setdefault(self.kind(item), []).append(item)
        return {kind: _Worded(items, self.build, self.kind) for kind, items in found.items()}


def _fitting(rows: Sequence[dict[str, Any]], budget: int) -> list[dict[str, Any]]:
    """The first rows that fit in ``budget`` characters (at least one)."""

    size, n = 0, 0
    for row in rows:
        size += len(ask.dump(row)) + 1
        if size > budget and n:
            break
        n += 1
    return list(rows[:n])


def _page(name: str, rows: Sequence[dict[str, Any]], start: str) -> dict[str, Any]:
    first = int(start) if start.isdigit() else 0
    shown = _fitting(rows[first:], ask.MAX_RECALCULATION_CHARS - 2_000)
    after = first + len(shown)
    return {"section": name, "total": len(rows), "start": first, "rows": shown,
            **({"next_start": after} if after < len(rows) else {})}


def _side(name: str, rows: Sequence[dict[str, Any]], examples: int) -> dict[str, Any]:
    more = len(rows) > examples
    return {"total": len(rows), "rows": list(rows[:examples]),
            **({"rest": f'get_recalculation query="{name}" start="{examples}"'} if more else {})}


def _by_kind(rows: _Worded, examples: int) -> list[dict[str, Any]]:
    return [{"kind": kind, "count": len(found), "items": list(found[:examples]),
             **({"rest": f'get_recalculation query="{kind}"'} if len(found) > examples else {})}
            for kind, found in rows.kinds().items()]


async def get_recalculation(ctx: Context, db: AsyncSession, args: ToolArgs, refs: Collector) -> dict[str, Any]:

    r = await _recalculation_of(ctx, db)
    out = await asyncio.to_thread(_recalculation, r, args, refs, partial(_site_of, ctx))  # a large engagement: off the event loop
    if not args.query.strip():  # beside the totals: what the company's own documents state, accepted or not
        try:
            stated = await _stated(ctx, db, r, refs)
        except Exception as exc:  # noqa: BLE001 - the totals are never lost for want of this
            logger.warning("ask_sustentra: stated totals not read (%s)", type(exc).__name__)
            stated = []
        if stated:
            out["company_documents_state"] = stated
    return out


async def _stated(ctx: Context, db: AsyncSession, r: dict[str, Any], refs: Collector) -> list[dict[str, Any]]:
    loaded = await _loaded(ctx, db)
    totals = _keep_totals(ctx, r)
    out = []
    for doc in loaded.docs:
        if doc.canonical_type_id not in cl.SUMMARY_TYPES:
            continue
        found = [q for q in _quantities(ctx, doc, loaded, totals, refs) if "total_of" in q]
        if found:
            name = clip(doc.document.get("file_name"), 120) or "Document"
            refs.append(Ref(f"doc:{doc.document_id}", "document", name, document_id=doc.document_id))
            out.append({"ref": f"doc:{doc.document_id}", "file_name": name, "totals": found})
    return out


def _of_summary(refs: Collector, page: dict[str, Any]) -> dict[str, Any]:
    return {"ref": _calc_ref(refs, "calc:summary", "Verification"), **page}


def _recalculation(r: dict[str, Any], args: ToolArgs, refs: Collector,
                   sites: Callable[[str], str] = lambda anchor: "") -> dict[str, Any]:
    rows = _recalculation_rows(r, refs, sites)
    wanted = args.query.strip().lower()
    if wanted in SECTIONS:
        return _of_summary(refs, _page(wanted, rows[wanted], args.start.strip()))
    of_kind = rows["needs_input"].of_kind(wanted)
    if of_kind:
        return _of_summary(refs, _page(wanted, of_kind, args.start.strip()))
    totals = {}
    for name, label in (("scope1", "Scope 1"), ("scope2_location", "Scope 2 (location-based)"),
                        ("scope2_market", "Scope 2 (market-based)")):
        t = (r.get("scope_totals") or {}).get(name)
        if isinstance(t, dict) and is_number(t.get("total_co2e")):
            _figure(refs, f"calc:{name}", "total_co2e_t", t["total_co2e"], "t CO2e", f"{label} total",
                    _gaps(r, f"{name}_total"), side="recalculated", told=f"{label}, recalculated by Sustentra",
                    **_point_identity(f"{name}_total", "t CO2e"))
        totals[name] = None if not isinstance(t, dict) else {
            "ref": _calc_ref(refs, f"calc:{name}", f"{label} total", ), "total_co2e_t": tonnes(t.get("total_co2e")),
            "categories": _totals_of(t.get("categories"))}
    _calc_ref(refs, "calc:summary", "Verification")
    gate = (r.get("methodology_gate") or {}).get("messages") or []

    def whole(examples: int, kind_examples: int, lines: list[dict[str, Any]]) -> dict[str, Any]:
        held = len(rows["lines"]) - len(lines)
        return {"ref": "calc:summary", "reporting_period": r.get("reporting_period"),
                "blocked": said(r.get("gwp_blocked"), 300) or said(r.get("period_blocked"), 300)
                or said(" ".join(gate), 600) or None,
                "scope_totals": totals, "comparisons": rows["comparisons"], "lines_total": len(rows["lines"]),
                "lines": lines,
                **({"rest_of_lines": f'get_recalculation query="lines" start="{len(lines)}"'} if held else {}),
                "needs_input_total": len(rows["needs_input"]),
                "needs_input": _by_kind(rows["needs_input"], kind_examples),
                **{name: _side(name, rows[name], examples)
                   for name in ("awaiting_review", "excluded", "quality_checks", "partly_read_documents")},
                "documents_considered": r.get("documents_considered"),
                "documents_reviewed": r.get("documents_reviewed"), "tolerance_pct": r.get("tolerance_pct")}

    out = whole(EXAMPLES, KIND_EXAMPLES, rows["lines"])
    if len(ask.dump(out)) > ask.MAX_RECALCULATION_CHARS:  # a very large engagement: shorter rows, every line kept
        kept = ("ref", "label", "status", "total_co2e_t", "difference_t", "excluded_from_boundary", "inputs_incomplete")
        short = [{k: v for k, v in ln.items() if k in kept} for ln in rows["lines"]]
        out = whole(2, 1, short)
        over = len(ask.dump(out)) - ask.MAX_RECALCULATION_CHARS
        if over > 0:  # still too large: as many lines as fit, the count and how to read the rest
            out = whole(2, 1, _fitting(short, len(ask.dump(short)) - over - 200))
    return out


async def list_requests(ctx: Context, db: AsyncSession, args: ToolArgs, refs: Collector) -> dict[str, Any]:
    rows = await workpaper_item_service.list_items(db, ctx.engagement["id"], "ask")
    came = await _from_the_client(db, ctx.engagement["id"])
    summaries = [rts.request_summary(r["payload"], rts.key_of(r["payload"]), None, came.activity.get(str(r["payload"].get("id"))))
                 for r in rows if isinstance(r.get("payload"), dict) and r["payload"].get("id")]
    every = len(summaries)
    status = args.status.strip().lower()
    if status:
        summaries = [s for s in summaries if status in (str(s.get("status")), str(s.get("state")))]
    words = [w for w in args.query.casefold().split() if w]
    if words:
        summaries = [s for s in summaries if all(
            w in f"{s.get('title') or ''} {s.get('text') or ''}".casefold() for w in words)]
    counts: dict[str, int] = {}
    for s in summaries:
        counts[str(s.get("status"))] = counts.get(str(s.get("status")), 0) + 1
    shown, more = _rows(summaries)
    out = []
    for s in shown:
        ref = f"req:{safe(s['id'])}"
        refs.append(Ref(ref, "request", clip(s.get("title"), 120) or str(s["id"]), request_id=str(s["id"])))
        out.append({"ref": ref, **_pick(s, ("requestNumber", "title", "type", "state", "status", "category",
                                            "raisedBy", "raisedAt", "documentId")),
                    "replies_from_the_client": came.replies.get(str(s["id"]), (0, 0))[0],
                    "files_from_the_client": came.replies.get(str(s["id"]), (0, 0))[1],
                    "text": clip(s.get("text"))})
    return {**_counted(ctx, refs, "requests", [f"req:{safe(s['id'])}" for s in summaries], every), "by_status": counts,
            "requests": out, **({"more": more} if more else {})}


def _exclusions(records: dict[str, Any], refs: Collector) -> list[dict[str, Any]]:
    """What Methodology review leaves out of the inventory, as it stands: the reviewer's text where there is one, else
    the suggestion waiting for them. A rejected or removed item leaves nothing out."""

    out = []
    for key, record in records.items():
        field = methodology_review.catalog_field(key) or methodology_review.row_field(key)
        if not field or field.get("group") != "exclusions" or not isinstance(record, dict) or record.get("removed"):
            continue
        status = methodology_review.status_of(record)
        decision, suggestion = record.get("decision") or {}, record.get("suggestion") or {}
        value = meth.value_text((decision or suggestion).get("value"))
        if status == "rejected" or not value or value == "Not detected":
            continue
        ref = f"meth:{safe(key)}"
        label = clip(field.get("label"), 100) or key
        refs.append(Ref(ref, "methodology", label))
        out.append({"ref": ref, "field": label, "excluded": clip(value, 2000),
                    "review_status": "accepted" if status == "accepted" else "waiting for Accept",
                    **({"file_name": clip(suggestion.get("file_name"), 100)} if suggestion.get("file_name") else {})})
    return out


async def get_methodology(ctx: Context, db: AsyncSession, args: ToolArgs, refs: Collector) -> dict[str, Any]:
    items = await workpaper_item_service.list_items(db, ctx.engagement["id"], methodology_review.KIND)
    records = {row["item_key"]: row["payload"] for row in items}

    def add_doc(item: dict[str, Any]) -> None:
        if item.get("document_id"):
            did = str(item["document_id"])
            ref = doc_ref(did, page=item.get("page"))
            item["ref"] = ref
            refs.append(Ref(ref, "document", clip(item.get("file_name"), 100) or "Document", document_id=did,
                            page=item["page"] if isinstance(item.get("page"), int) else None))

    excluded = _exclusions(records, refs)
    if args.field == "exclusions":
        return {"exclusions": excluded}
    if args.field or args.query:
        found = meth.explain_matches(records, args.query, args.field)
        for match in found.get("matches") or []:
            ref = f"meth:{safe(match['field_key'])}"
            refs.append(Ref(ref, "methodology", clip(match.get("field"), 100) or str(match["field_key"])))
            match["meth_ref"] = ref
            for item in (match.get("explanation") or {}).get("items") or []:
                add_doc(item)
            match["ref"] = ref  # the match's own source; its quotes cite their documents
        return {"exclusions": excluded, "matches": found.get("matches") or [],
                **({"note": found["note"]} if found.get("note") else {})}
    found = meth.summary(records, args.document)
    for row in found.get("suggestions") or []:
        ref = f"meth:{safe(row['field_key'])}"
        refs.append(Ref(ref, "methodology", clip(row.get("field"), 100) or str(row["field_key"])))
        row["ref"] = ref
    return {"exclusions": excluded, **found}


def _need_a_person(tree: dict[str, Any]) -> list[dict[str, Any]]:
    """The documents the Dashboard counts as needing a type or facility (``treeDocumentsNeedingYou``)."""

    blocks = tree.get("blocks") or {}
    supporting = blocks.get("supporting") or {}
    found = {d["document_id"]: d for d in blocks.get("unassigned") or []}
    rows = list(supporting.get("unassigned") or [])
    for scope in supporting.get("scopes") or []:
        for category in scope.get("categories") or []:
            for level2 in category.get("level2s") or []:
                for line in level2.get("lines") or []:
                    rows.extend(line.get("documents") or [])
            rows.extend((category.get("general") or {}).get("documents") or [])
    for row in rows:
        if row.get("facility_id") is None and (row.get("facility_suggestion") or row.get("facility_note")):
            found.setdefault(row["document_id"], row)
    return list(found.values())


def _values_to_review(tree: dict[str, Any]) -> int:
    if tree.get("value_totals"):
        return int(tree["value_totals"].get("to_review") or 0)
    blocks = tree.get("blocks") or {}
    supporting = blocks.get("supporting") or {}
    parts = [blocks.get("unassigned_counts"), supporting.get("unassigned_counts")]
    parts += [c.get("counts") for s in supporting.get("scopes") or [] for c in s.get("categories") or []
              if not c.get("locked")]
    return sum(int((p or {}).get("to_review") or 0) for p in parts)


# the Verification rows that can be examined: the row's id, its category, its source and its node in the roll-up
_EXAMINABLE = (
    ("s1-stationary", "stationary_combustion", "stationary_combustion", "stationary_combustion_total"),
    ("s1-mobile", "mobile_combustion", "mobile_combustion", "mobile_combustion_total"),
    ("s1-fugitive", "fugitive_refrigerants", "fugitive_refrigerants", "fugitive_total"),
    *((f"s2{basis[0]}-{word}", f"purchased_{word}_{basis}_based", f"purchased_{word}",
       f"purchased_{word}_total" if basis == "location" else f"purchased_{word}_market_total")
      for word in ("electricity", "steam", "heating") for basis in ("location", "market")),
)


def _slugs(names: list[str]) -> list[str]:
    seen: dict[str, int] = {}
    out = []
    for name in names:
        base = re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFKD", name).lower()).strip("-")[:60] or "item"
        seen[base] = seen.get(base, 0) + 1
        out.append(base if seen[base] == 1 else f"{base}-{seen[base]}")
    return out


def _has_co2e(category: dict[str, Any], line: dict[str, Any], rolled: dict[str, Any]) -> bool:
    """Whether the Verification row of this line shows a recalculated figure (``lineCo2e`` on screen)."""

    if (rolled.get("gas_split") or {}).get(line.get("key")):
        return True
    vehicle = {"ch4_n2o_need_vehicle_data", "ch4_n2o_need_vehicle_groups"} & set(line.get("flags") or [])
    worked = [str(s.get("label") or "") for s in line.get("steps") or []]
    for gas, mass in (line.get("mass_t") or {}).items():
        if mass is None and not (vehicle and gas in ("CH4", "N2O") and not any(w.startswith(f"{gas} (") for w in worked)):
            return False
    return True


def _examinable(r: dict[str, Any]) -> list[str]:
    """The examination key of every Verification row with a recalculated value (``testedExaminationKeys``)."""

    rollup = r.get("rollup") or {}
    keys: list[str] = []
    for row_id, name, source, node_key in _EXAMINABLE:
        category = (r.get("categories") or {}).get(name)
        rolled = (rollup.get("categories") or {}).get(source) or {}
        node = (rollup.get("nodes") or {}).get(node_key) or {}
        final: dict[str, Any] = next((f for f in rollup.get("final_outputs") or [] if f.get("key") == node_key), {})
        locked = any(x.get("locked") is True or x.get("status") == "locked" for x in (node, final))
        if not category or locked or rolled.get("status") == "awaiting_methodology":
            continue
        lines = category.get("lines") or []
        for slug, line in zip(_slugs([str(line.get("key")) for line in lines]), lines, strict=True):
            if _has_co2e(category, line, rolled):
                keys.append(f"vr:{row_id}:{slug}")
    return keys


async def get_attention(ctx: Context, db: AsyncSession, args: ToolArgs, refs: Collector) -> dict[str, Any]:
    """What needs someone's attention, worked out from the reads of the screens. No screen shows it as a list."""

    from backend.app.api import documents as documents_api
    from backend.app.api import evidence_tree as tree_api
    from backend.app.api import processing_runs as runs_api
    from backend.app.api import recalculation as recalculation_api
    from backend.app.api import request_categories as categories_api

    e, eid, unread = ctx.engagement, ctx.engagement_id, []

    async def read(name: str, work: Callable[[], Awaitable[Any]]) -> Any:
        try:
            async with ctx.db() as own:  # each on its own, as the Dashboard: one failing leaves the others
                return await work() if name == "runs" else await work_with(own, name)
        except Exception as exc:  # noqa: BLE001
            logger.warning("ask_sustentra: attention read %s failed (%s)", name, type(exc).__name__)
            unread.append(name)
            return None

    async def work_with(own: AsyncSession, name: str) -> Any:
        if name == "documents":
            return (await documents_api.list_documents(eid, user=ctx.user, db=own))["items"]
        if name == "supporting documents":
            return await tree_api.get_evidence_tree(eid, None, ctx.user, own)
        if name == "totals":
            return await recalculation_api.get_recalculation(eid, user=ctx.user, db=own)
        if name == "examinations":
            return await workpaper_item_service.list_items(own, e["id"], "examination")
        return await categories_api.get_request_tree(eid, "documents", ctx.user, own)

    async def runs_read() -> Any:
        return (await asyncio.to_thread(runs_api.list_processing_runs, eid, ctx.user))["items"]

    async def nothing() -> None:
        return None

    documents = await read("documents", nothing) or []
    runs = await read("runs", runs_read) or []
    tree = await read("supporting documents", nothing)
    recalculation = await read("totals", nothing)
    examinations = await read("examinations", nothing) or []
    requests = await read("requests", nothing)

    failed = {r.get("document_id") for r in runs if r.get("status") == "failed"}
    blocked = [d for d in documents if d.get("processing_status") == "failed" or d.get("document_id") in failed
               or (d.get("halted") is True and d.get("halt_code") != "split_into_documents")]
    needs = _need_a_person(tree) if tree else []
    to_review = _values_to_review(tree) if tree else 0
    counts: dict[str, int] = {}
    for tab in ((requests or {}).get("tabCounts") or {}).values():
        for name, n in (tab.get("statusCounts") or {}).items():
            counts[name] = counts.get(name, 0) + n
    reported = [c for c in (recalculation or {}).get("comparisons") or []
                if c.get("key") in ("scope1_total", "scope2_location_total", "scope2_market_total")
                and c.get("status") != "not_in_scope" and c.get("recalculated") is not None
                and c.get("reported") is None]
    examined = {str(p.get("dataPointId")) for p in (row.get("payload") or {} for row in examinations)
                if p.get("examinationState") != "not_examined"}
    examine = len([k for k in _examinable(recalculation) if k not in examined]) if recalculation else 0

    items: list[dict[str, Any]] = []

    def add(key: str, n: int, one: str, many: str, kind: str, page: str, found: list[dict[str, Any]] | None = None,
            counted: bool = True) -> None:
        if n <= 0:
            return
        prefix = {"engagement": "eng", "line": "line", "calculation": "calc", "request": "req"}[kind]
        ref = f"{prefix}:attention:{key}"
        refs.append(Ref(ref, kind, page))
        named = []
        for d in (found or [])[:MAX_ROWS]:
            doc = f"doc:{d['document_id']}"
            refs.append(Ref(doc, "document", clip(d.get("file_name"), 120) or "Document",
                            document_id=str(d["document_id"])))
            named.append({"ref": doc, "file_name": clip(d.get("file_name"), 120),
                          **({"reason": said(d.get("halt_reason"), 200)} if d.get("halt_reason") else {})})
        items.append({"order": len(items) + 1, "ref": ref, **({"count": n} if counted else {}),
                      "what": one if n == 1 else many, **({"documents": named} if named else {})})

    add("blocked", len(blocked), "document can't be read", "documents can't be read", "line", "Supporting documents",
        blocked)
    if items:
        items[0]["blocking"] = True
    add("setup", 0 if e.get("client_name") else 1, "Engagement setup is not done", "Engagement setup is not done",
        "engagement", "Engagement setup", counted=False)
    period = not (e.get("reporting_period_start") and e.get("reporting_period_end"))
    add("period", int(period), "Reporting period needs a start and an end date",
        "Reporting period needs a start and an end date", "engagement", "Engagement setup", counted=False)
    add("unresolved", len(needs), "document needs a type or facility", "documents need a type or facility", "line",
        "Supporting documents", needs)
    add("review", to_review, "value waiting for review", "values waiting for review", "line", "Supporting documents")
    add("unsent", counts.get("draft", 0), "request not sent yet", "requests not sent yet", "request", "Requests")
    add("reported", len(reported), "Reported total not entered", "Reported totals not entered", "calculation",
        "Verification")
    add("examine", examine, "result not examined yet", "results not examined yet", "calculation", "Verification")
    add("awaiting", counts.get("awaiting_client", 0), "request waiting on the client",
        "requests waiting on the client", "request", "Requests")
    return {"needs_attention": items, **({"could_not_read": unread} if unread else {})}


def _unit_key(unit: str) -> str:
    return re.sub(r"\s+", "", unit).casefold().replace("₂", "2")


def _named_figure(name: str, evidence: Evidence) -> str:
    """The figure's full name: a value of a one-record document may be named without its record number."""

    if name in evidence.figures:
        return name
    found = [k for k in evidence.figures if k.startswith(f"{name}|")]
    return found[0] if len(found) == 1 else name


def refusal(operation: str, figures: list[Figure]) -> str | None:
    """Why these figures may not be combined this way; None when they may."""

    if any(not f.unit for f in figures):
        return "One of these has no single unit, or its name stands for more than one figure."
    if len({_unit_key(f.unit) for f in figures}) > 1:
        return "Different units cannot be combined: " + ask_words.joined(f"{f.short or quoted(f.label)} is in {f.unit}" for f in figures) + "."
    if unknown := [f.short or quoted(f.label) for f in figures if not f.measure or not f.covers]:
        return f"What these figures hold is not known, so they cannot be combined: {ask_words.joined(unknown)}."
    if len({f.measure for f in figures}) > 1:
        return MEASURE_REFUSAL
    if operation == "difference":
        both = len({f.side for f in figures}) > 1 and len({f.basis for f in figures if f.basis}) > 1
        return ask_claims.BOTH_REFUSAL if both else None
    if operation == "sum":
        if any(f.standing == "summary" for f in figures):
            return SUMMARY_REFUSAL
        if out := list(dict.fromkeys(f.short or quoted(f.label) for f in figures if f.standing != "counted")):
            return f"{UNCOUNTED_REFUSAL} {ask_words.joined(out)} {'does' if len(out) == 1 else 'do'} not count toward them."
    if len({f.side for f in figures}) > 1:
        return SIDE_REFUSAL
    if len({f.basis for f in figures if f.basis}) > 1:
        return BASIS_REFUSAL
    if operation == "share":
        part, base = figures
        if base.value <= 0:
            return ZERO_REFUSAL
        if part.covers == base.covers or not all(any(_inside(p, b) for b in base.covers) for p in part.covers):
            return PART_REFUSAL
        # a whole is one looked-up total (a line, a category, a scope) or both scopes, never records or a sum of lines
        looked_up = len(base.covers) == 1 and not any(c[0] == "use" and c[2] for c in base.covers)
        return None if looked_up or base.covers == emissions("1") | emissions("2") else WHOLE_REFUSAL
    held: list[tuple[str, ...]] = []
    for figure in figures:
        if any(_meet(a, b) for a in figure.covers for b in held):
            return OVERLAP_REFUSAL
        held.extend(figure.covers)
    return None


_UNIT_SHOWN = {"short_ton": "short tons", "metric_ton": "metric tons", "ton_hour": "ton-hours"}
_unit_of = ask_words.unit_of


def alike(figures: list[Figure]) -> list[Figure]:
    """The figures in one unit where their units are of one kind (kWh and MWh), one that was converted saying so; as they are
    otherwise, for ``refusal``."""

    goal = next((f.unit for f in figures if f.unit), "")
    out = []
    for f in figures:
        number = ask_words.in_unit(f.value, f.unit, goal) if f.unit and _unit_key(f.unit) != _unit_key(goal) else f.value
        if number is None:
            return figures
        out.append(f if number == f.value else replace(f, value=number, unit=goal, told=f"{f.told or quoted(f.label)}, converted from {ask_words.amount(2, f.unit)[2:]}",
                                                       shown=_amount(number, goal)))
    return out


def _apart(labels: list[str]) -> list[str]:
    """Two parts of the same name are told apart as two sources are: " (2)"."""

    return [label if labels[:i].count(label) == 0 else f"{label} ({labels[:i].count(label) + 1})"
            for i, label in enumerate(labels)]


def _convert(values: str, evidence: Evidence) -> dict[str, Any]:
    """A quantity in another unit of the same kind (therms to MMBtu, pounds to kg): one looked-up figure, or a quantity
    and its unit as they stand together in the question, never any other number."""

    given, _, target = values.partition(";")
    name = _named_figure(given.strip().strip("[]"), evidence)
    held = evidence.figures.get(name)
    if held is not None:
        number, unit = held.value, held.unit
    else:
        parts = given.strip().split(None, 1)
        found = _number_of(parts[0]) if parts else None
        unit = parts[1] if len(parts) == 2 else ""
        source = _unit_of(unit)[0]
        if found is None or not source or not ask_claims.stated_with_unit(evidence.question, found, source):
            return {"error": "Give a figure's name, or a quantity with its unit exactly as the question writes them, "
                             "then ; and the new unit."}
        number = found
    (source, of), (goal, _) = _unit_of(unit), _unit_of(target)
    try:
        if not source or not goal:
            raise fuel_units.UnitError("unknown unit")
        out = fuel_units.convert_exact(number, source, goal)
    except fuel_units.UnitError:
        return {"error": "These two units cannot be converted into one another without a heating value or a density."}
    was, now = _UNIT_SHOWN.get(source, source) + of, _UNIT_SHOWN.get(goal, goal) + of
    ref = f"calc:worked:{sum(1 for r in evidence.refs if r.startswith('calc:worked:')) + 1}"
    evidence.add_ref(Ref(ref, "calculation", f"Conversion: {was} to {now}"))
    shown = quantity(out)
    start = quantity(float(number))
    missing = ("1 value is not accepted yet",) if held is not None and held.pending else ()
    evidence.figures[f"{ref}|result"] = Figure(Decimal(str(out)), now, "Conversion", pending=held.pending if held else frozenset())
    evidence.worked[ref] = Worked("convert", [(held.told if held else "", ask_words.amount(start, was))], ask_words.amount(shown, now),
                                  missing=missing)
    return {"ref": ref, "operation": "convert", "from": {"quantity": start, "unit": was},
            "result": shown, "unit": now, **({"missing": list(missing)} if missing else {})}


def _as_shown(figure: Figure) -> Decimal:
    """The number as the sentence shows it: what is worked out from it agrees with what the reader sees."""

    found = re.findall(r"-?\d[\d,]*(?:\.\d+)?", figure.shown)
    return Decimal(found[0].replace(",", "")) if found else figure.value


def worked(operation: str, figures: list[Figure]) -> Worked:
    """A sum, a difference or a share of figures that may be combined, and what it still lacks."""

    values, unit = [f.value for f in figures], figures[0].unit
    shown = [_as_shown(f) for f in figures]
    note = ""
    if operation == "sum":
        number = float(sum(values, Decimal(0)))
        result = _amount(Decimal(str(number)), unit)
        if _amount(sum(shown, Decimal(0)), unit) != result:
            note = "The figures shown are rounded, so they do not add up exactly."
        if any(a.duplicates & b.records for a in figures for b in figures):
            note = f"{note} A quality check asks whether these bills count the same days twice. Verification counts them all.".strip()
    elif operation == "difference":
        number = float(values[0] - values[1])
        result = ask_words.amount(abs(shown[0] - shown[1]), unit)  # of the two as they are shown, never rounded again
        if number and shown[0] == shown[1]:
            note = "They differ by less than the rounding of the figures shown."
    else:
        number, unit = float(values[0] / values[1] * 100), "%"
        result = _amount(Decimal(str(number)), unit)
    pending = frozenset().union(*(f.pending for f in figures))
    gaps = [gap for f in figures for gap in f.missing]
    if pending:
        gaps.append(f"{len(pending)} {'value is' if len(pending) == 1 else 'values are'} not accepted yet")
    sides = [f.side for f in figures]
    names = [f.short or f.told for f in figures]
    if operation == "difference" and set(sides) == {"reported", "recalculated"}:
        names = [f"The {side} figure" for side in sides]
    return Worked(operation, [(f.told, f.shown) for f in figures], result, tuple(dict.fromkeys(gaps)),
                  (shown[0] > shown[1]) - (shown[0] < shown[1]) if operation == "difference" else 1, number, unit,
                  tuple(names) if len(set(names)) == len(names) else (), note)


def calculate(args: ToolArgs, evidence: Evidence) -> dict[str, Any]:
    """A sum, difference or share of figures the lookups of this question returned, never of typed numbers. What may
    not be combined is refused (``refusal``); incomplete inputs are named, and the answer says so."""

    operation = args.operation.strip().lower()
    if operation == "convert":
        return _convert(args.values, evidence)
    names = [_named_figure(n.strip().strip("[]"), evidence) for n in args.values.split(";") if n.strip()]
    if operation not in ("sum", "difference", "share"):
        return {"error": "operation must be sum, difference, share or convert."}
    if (len(names) < 2 if operation == "sum" else len(names) != 2) or len(set(names)) != len(names):
        return {"error": "Give two different figures (a sum may take more), separated by ;."}
    unknown = [n for n in names if n not in evidence.figures]
    if unknown:
        return {"error": "These are not figures a lookup of this question returned: " + clip("; ".join(unknown), 300)
                         + ". Name each as ref|key; typed numbers are not accepted."}
    figures = alike([evidence.figures[n] for n in names])
    if why := refusal(operation, figures):
        if operation != "sum":
            return {"error": why}
        ref = f"calc:worked:{sum(1 for r in evidence.refs if r.startswith('calc:worked:')) + 1}"  # a sum that is refused can be shown with its reason
        evidence.add_ref(Ref(ref, "calculation", "No sum"))
        evidence.worked[ref] = Worked("refused", [(f.told or quoted(f.label), f.shown) for f in figures], why)
        return {"ref": ref, "error": why}
    done = worked(operation, figures)
    number, unit, missing = done.number, done.unit, done.missing
    shown = percent(number) if unit == "%" else tonnes(number) if "co2e" in _unit_key(unit) else quantity(number)
    pending = frozenset().union(*(f.pending for f in figures))
    ref = f"calc:worked:{sum(1 for r in evidence.refs if r.startswith('calc:worked:')) + 1}"
    words = {"sum": "Sum", "difference": "Difference", "share": "Share"}[operation]
    evidence.add_ref(Ref(ref, "calculation", clip(f"{words}: " + ", ".join(_apart([f.label for f in figures])), 120)))
    # only a sum is still a part of the inventory that can be combined again
    identity: dict[str, Any] = {} if operation != "sum" else {
        "measure": figures[0].measure, "side": figures[0].side,
        "basis": next((f.basis for f in figures if f.basis), ""),
        "covers": frozenset().union(*(f.covers for f in figures)), "standing": figures[0].standing,
        "records": frozenset().union(*(f.records for f in figures)),
        "duplicates": frozenset().union(*(f.duplicates for f in figures))}
    told = "the sum of " + ask_words.joined(f.told for f in figures)
    evidence.figures[f"{ref}|result"] = Figure(Decimal(str(number)), unit, words, missing, pending=pending, told=told,
                                               shown=_amount(Decimal(str(number)), unit), **identity)
    evidence.worked[ref] = done
    return {"ref": ref, "operation": operation, "of": [{"figure": n, "name": f.label, "value": float(f.value), "unit": f.unit,
                                                        **({"side": f.side} if f.side else {})} for n, f in zip(names, figures)],
            "result": shown, "unit": unit,
            **({"missing": list(missing), "note": "Worked out from incomplete inputs: say what is missing."}
               if missing else {})}


async def list_request_categories(ctx: Context, db: AsyncSession, args: ToolArgs, refs: Collector) -> dict[str, Any]:
    from backend.app.api import request_categories as categories_api

    context = await categories_api._context(db, ctx.engagement, ctx.user)
    out = []
    for tab in rts.TABS:
        tree = rts.build_tree(tab, ctx.engagement.get("settings"), [], context if tab == "documents" else None, {})
        for node in [*rts.walk(tree["nodes"]), tree["uncategorised"]]:
            out.append({"key": node["key"], "label": clip(node.get("label"), 120), "tab": tab})
    return {"categories": out[:200]}


TOOLS: dict[str, Tool] = {
    "get_engagement": get_engagement,
    "list_documents": list_documents,
    "get_document_values": get_document_values,
    "get_evidence_tree": get_evidence_tree,
    "get_line_schedule": get_line_schedule,
    "get_recalculation": get_recalculation,
    "list_requests": list_requests,
    "get_methodology": get_methodology,
    "list_request_categories": list_request_categories,
    "get_attention": get_attention,
    "list_records": list_records,
}
assert set(TOOLS) | {"calculate"} == set(ask.TOOL_NAMES)  # calculate reads the question's evidence, not the engagement

_LONG = re.compile(r"-?\d+\.\d{5,}")


def _as_screens_show(node: Any) -> Any:
    """A number nobody rounded on the way here (376.45074111638286), rounded as a quantity is on the screens."""

    if isinstance(node, dict):
        return {k: _as_screens_show(v) for k, v in node.items()}
    if isinstance(node, list):
        return [_as_screens_show(v) for v in node]
    if isinstance(node, float) and _LONG.fullmatch(repr(node)):
        return quantity(node)
    if isinstance(node, str) and _LONG.fullmatch(node):
        return str(quantity(float(node)))
    return node


# read for every question, before the model is asked: what Methodology review leaves out
STANDING = (ToolCall(tool="get_methodology", arguments=ToolArgs.model_validate({"field": "exclusions"})),)
FAILED = "This lookup failed, so its data is not available. Say what could not be read; do not guess."


def _by_ref(node: Any, out: dict[str, list[dict[str, Any]]]) -> Any:
    """Every row of a lookup's result under the source it names. A row inside another is kept under its own source only."""

    if isinstance(node, list):
        return [kept for item in node if (kept := _by_ref(item, out)) is not None]
    if not isinstance(node, dict):
        return node
    ref = node.get("ref")
    row = {k: kept for k, v in node.items() if k != "ref" and (kept := _by_ref(v, out)) not in (None, [], {})}
    if not isinstance(ref, str) or ":" not in ref:
        return row
    out.setdefault(ref, []).append(row)
    return None


async def look(ctx: Context, call: ToolCall, evidence: Evidence) -> str:
    """Run one lookup and return its result as the model sees it (JSON, cut to size). The sources it named that are
    still in that text become citable; the figures in it are the ones an answer may state."""

    tool = TOOLS.get(call.tool)
    refs = Collector()
    result: dict[str, Any]
    if call.tool == "calculate":
        result = calculate(call.arguments, evidence)
    elif tool is None:
        result = {"error": f"No lookup named '{clip(call.tool, 60)}'. Use one of: {', '.join(ask.TOOL_NAMES)}."}
    else:
        try:
            async with ctx.db() as db:
                result = await tool(ctx, db, call.arguments, refs)
        except HTTPException as exc:
            refs.clear()
            result = {"error": clip(exc.detail if isinstance(exc.detail, str) else "That is not available.", 200)}
        except Exception as exc:  # noqa: BLE001 - a lookup never fails the question; the type is logged, never the data
            logger.warning("ask_sustentra: lookup %s failed (%s)", call.tool, type(exc).__name__)
            refs.clear()
            result = {"error": FAILED}
    result = _as_screens_show(result)
    wide = call.tool in ("get_recalculation", "list_documents", "list_records")  # lines and document names are never cut short
    limit = ask.MAX_RECALCULATION_CHARS if wide else ask.MAX_TOOL_CHARS
    text, _cut = ask.fit(shown_dates(result), limit)
    for ref in refs:
        if ref.ref in text:  # a source the cut dropped cannot be cited
            evidence.add_ref(ref)
    for name, (source, figure) in refs.figures.items():
        if source in text:
            evidence.figures.setdefault(name, figure)
    evidence.chars += len(text)
    shown = shown_dates(result)
    _by_ref(shown, evidence.rows)
    evidence.lists |= {ref: listed for ref, listed in refs.lists.items() if ref in evidence.refs}
    for row in result.get("exclusions") or []:
        if row["ref"] in evidence.refs:
            evidence.excluded[row["ref"]] = row["excluded"]
    return text


async def own_names(ctx: Context) -> set[str]:
    """The engagement's own names (client, facilities, contacts, suppliers, whole file names): a question that holds
    one is about this engagement. Raises when they cannot be read: then no question is treated as general."""

    from backend.app.api import evidence_tree as tree_api
    from backend.app.api.engagements import _visible

    e = ctx.engagement
    settings = engagement_setup.present_settings(e.get("settings"), e["id"])
    names = {e.get("client_name"), e.get("name")}
    for facility in settings.get("facilities") or []:
        names.add(facility.get("name") if isinstance(facility, dict) else None)
    for contact in settings.get("clientContacts") or []:
        if isinstance(contact, dict):
            names |= {contact.get("name"), contact.get("company")}
    async with ctx.db() as db:
        engagement = await _visible(db, ctx.engagement_id, ctx.user)
        service = tree_api._service()
        stamp = await service.cache_stamp(db, engagement)
        loaded, _ = await tree_api.loaded_for(db, engagement, ctx.user, service, stamp)
    for doc in [*loaded.docs, *loaded.aside]:
        names.add(str(doc.document.get("file_name") or ""))
        for record in doc.records:
            for name, item in record.fields.items():
                if re.search(r"supplier|vendor|utility|provider|account_holder|customer", name):
                    names.add(str(item.value or item.extracted or ""))
    return {str(n).strip() for n in names if str(n or "").strip()}


def category_checker(engagement: dict[str, Any]) -> Callable[[str], bool]:
    """Whether a key is a request category of this engagement (the rule the requests routes use)."""

    settings = engagement.get("settings")
    stored = rts.stored_categories(settings)

    def ok(key: str) -> bool:
        return bool(rts.KEY_SHAPE.match(key)) and rts.node_kind(key, stored, settings) is not None

    return ok
