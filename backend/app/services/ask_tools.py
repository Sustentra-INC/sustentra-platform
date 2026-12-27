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

import logging
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.core.auth import CurrentUser
from backend.app.core.db import set_tenant
from backend.app.services import ask_sustentra as ask
from backend.app.services import consolidation_basis, engagement_setup, methodology_review, workpaper_item_service
from backend.app.services import methodology_assistant as meth
from backend.app.services import request_reply_service as replies
from backend.app.services import request_tree_service as rts
from backend.app.services.ask_sustentra import Evidence, Ref, ToolArgs, ToolCall, doc_ref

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


Collector = list[Ref]
Tool = Callable[[Context, AsyncSession, ToolArgs, Collector], Awaitable[dict[str, Any]]]


def _pick(source: Any, keys: tuple[str, ...]) -> dict[str, Any]:
    if not isinstance(source, dict):
        return {}
    return {k: source[k] for k in keys if source.get(k) not in (None, "", [])}


def _rows(items: list[Any], limit: int = MAX_ROWS) -> tuple[list[Any], dict[str, int] | None]:
    return items[:limit], ({"shown": limit, "total": len(items)} if len(items) > limit else None)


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
    items = [d for d in listed["items"] if isinstance(d, dict)]
    if args.status:
        keep = _STATUS_FILTERS.get(args.status.strip().lower())
        if keep is None:
            return {"error": f"Unknown status '{clip(args.status, 40)}'. Use one of: {', '.join(_STATUS_FILTERS)}."}
        items = [d for d in items if keep(d)]
    words = [w for w in args.query.casefold().split() if w]
    if words:
        items = [d for d in items if all(
            w in f"{d.get('file_name') or ''} {d.get('document_type') or ''}".casefold() for w in words)]
    shown, more = _rows(items)
    out = []
    for d in shown:
        ref = f"doc:{d['document_id']}"
        refs.append(Ref(ref, "document", clip(d.get("file_name"), 120) or "Document", document_id=str(d["document_id"])))
        out.append({"ref": ref, **_pick(d, ("file_name", "document_type", "processing_status", "read_outcome",
                                             "uploaded_by", "uploaded_at")),
                    "halted": bool(d.get("halted")), "partly_read": bool(d.get("partly_read")),
                    "set_aside": d.get("set_aside"), **({"halt_reason": clip(d.get("halt_reason"), 200)}
                                                        if d.get("halted") else {})})
    return {"count": len(items), "documents": out, **({"more": more} if more else {})}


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
    from backend.app.api import evidence_tree as tree_api
    from backend.app.api.engagements import _visible
    from backend.app.services import ai_value_check
    from backend.app.services.reviewed_evidence import REVIEWED

    check_on = ai_value_check.enabled()
    wanted = args.document_id.strip().removeprefix("doc:")
    if not wanted:
        return {"error": "document_id is required (take it from list_documents)."}
    engagement = await _visible(db, ctx.engagement_id, ctx.user)
    service = tree_api._service()
    stamp = await service.cache_stamp(db, engagement)
    loaded, _ = await tree_api.loaded_for(db, engagement, ctx.user, service, stamp)
    doc = next((d for d in [*loaded.docs, *loaded.aside] if d.document_id == wanted), None)
    if doc is None:
        return {"error": "No such document on this engagement.", "document_id": clip(wanted, 100)}
    base = f"doc:{wanted}"
    refs.append(Ref(base, "document", clip(doc.document.get("file_name"), 120) or "Document", document_id=wanted))
    values: list[dict[str, Any]] = []
    for record in doc.records:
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
            values.append({
                "ref": ref, "record": record.record_index, "field": _field_label(name), "value": clip(shown, 200),
                "unit": item.unit, "review_state": item.status,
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
                    refs.append(Ref(ref, "line", clip(line.get("label"), 120) or key, line_key=key))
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

    key = args.line_key.strip().removeprefix("line:")
    if not key or not rts.KEY_SHAPE.match(key):
        return {"error": "line_key is required (take it from get_evidence_tree)."}
    schedule = await tree_api.get_line_schedule(ctx.engagement_id, key, ctx.user, db)
    line_ref = f"line:{safe(key)}"
    line = schedule.get("line") or {}
    refs.append(Ref(line_ref, "line", clip(line.get("label"), 120) or key, line_key=key))
    coverage = []
    for month in schedule.get("coverage") or []:
        coverage.append({**_pick(month, ("month", "status", "quantity", "unit", "document_ids", "flags", "waiting_on"))})
    values = []
    for v in (schedule.get("values") or [])[:MAX_VALUES]:
        did = str(v.get("document_id"))
        ref = doc_ref(did, page=v.get("page"))
        refs.append(Ref(ref, "document", f"{clip(v.get('file_name'), 80) or 'Document'}"
                        + (f", p. {v['page']}" if v.get("page") else ""), document_id=did,
                        page=v.get("page") if isinstance(v.get("page"), int) else None, line_key=key))
        values.append({"ref": ref, **_pick(v, ("service_period_start", "service_period_end", "quantity", "unit",
                                               "file_name", "decided_by", "decided_at", "decision", "waiting_on",
                                               "rejected_fields", "ai_check")),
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
            "calculation_blocked": clip(schedule.get("calculation_blocked"), 300),
            "reporting_period": schedule.get("reporting_period"),
            "coverage": coverage, "values": values,
            "history_total": schedule.get("history_total"),
            **({"ai_disagrees_by_month": disagreed} if disagreed else {})}


def _calc_ref(refs: Collector, ref: str, label: str, **kw: Any) -> str:
    refs.append(Ref(ref, "calculation", label, **kw))
    return ref


async def get_recalculation(ctx: Context, db: AsyncSession, args: ToolArgs, refs: Collector) -> dict[str, Any]:
    from backend.app.api import recalculation as recalculation_api

    r = await recalculation_api.get_recalculation(ctx.engagement_id, user=ctx.user, db=db)
    totals = {}
    for name, label in (("scope1", "Scope 1"), ("scope2_location", "Scope 2 (location-based)"),
                        ("scope2_market", "Scope 2 (market-based)")):
        t = (r.get("scope_totals") or {}).get(name)
        totals[name] = None if not isinstance(t, dict) else {
            "ref": _calc_ref(refs, f"calc:{name}", f"{label} total", ), "total_co2e_t": t.get("total_co2e"),
            "categories": t.get("categories")}
    comparisons = []
    for c in r.get("comparisons") or []:
        if not isinstance(c, dict) or not c.get("key"):
            continue
        ref = _calc_ref(refs, f"calc:{safe(c['key'])}", clip(c.get("data_point"), 100) or str(c["key"]))
        comparisons.append({"ref": ref, **_pick(c, ("data_point", "unit", "reported", "recalculated", "difference",
                                                    "difference_pct", "status", "reason", "message")),
                            **({"inputs_incomplete": True} if c.get("inputs_incomplete") else {})})
    lines = []
    for ln in r.get("calculation_lines") or []:
        if not isinstance(ln, dict) or not ln.get("key"):
            continue
        key = str(ln["key"])
        ref = f"line:{safe(key)}"
        refs.append(Ref(ref, "line", clip(ln.get("label"), 120) or key, line_key=key))
        results = ln.get("results") or {}
        lines.append({"ref": ref, "line_key": key, **_pick(ln, ("label", "scope", "category", "level2", "counts_toward",
                                                                "status", "reported_total_co2e_t", "difference_t")),
                      "activity_total": (ln.get("step1") or {}).get("total"),
                      "total_co2e_t": results.get("total_co2e_t"), "co2e_t_by_gas": results.get("gas_co2e_t"),
                      # the company side: where its figures came from ("workbook" | "typed" | None); the company's
                      # own stated total is reported_total_co2e_t, apart from the CO2e Sustentra computed from the
                      # company's activity with the line's factors
                      "company_source": ln.get("company_source"),
                      "co2e_t_computed_by_sustentra_from_company_activity": results.get("company_total_co2e_t"),
                      "difference_to_computed_from_company_activity_t": results.get("difference_to_company_t"),
                      **({"company_workbook_unusable": ln["company_workbook_unusable"]}
                         if ln.get("company_workbook_unusable") else {}),
                      **({"inputs_incomplete": True} if ln.get("inputs_incomplete") else {}),
                      # Claire's Q2: why the recomputed figures are empty (awaiting Accept on Methodology review)
                      **({"recomputed_awaiting": ln["recomputed_awaiting"]} if ln.get("recomputed_awaiting") else {}),
                      **({"excluded_from_boundary": True} if ln.get("excluded_from_boundary") else {}),
                      **({"flags": ln["flags"]} if ln.get("flags") else {})})
    open_items = []
    for i, n in enumerate(r.get("needs_input") or []):
        if isinstance(n, dict):
            ref = _calc_ref(refs, f"calc:input:{safe(n.get('key') or i)}", "Needs input")
            open_items.append({"ref": ref, **_pick(n, ("kind", "category", "document_id")), "message": clip(n.get("message"))})
    awaiting = []
    for a in r.get("awaiting_review") or []:
        if isinstance(a, dict) and a.get("document_id"):
            ref = _calc_ref(refs, f"calc:review:{safe(a['document_id'])}:{safe(a.get('record'))}", "Waiting for review",
                            document_id=str(a["document_id"]))
            awaiting.append({"ref": ref, **_pick(a, ("document_id", "record", "fields", "category"))})
    excluded = []
    for i, x in enumerate(r.get("excluded") or []):
        if isinstance(x, dict):
            ref = _calc_ref(refs, f"calc:excluded:{i}", "Left out of the totals")
            excluded.append({"ref": ref, **_pick(x, ("document_id", "record", "category", "file_name")),
                             "reason": clip(x.get("reason"))})
    checks = []
    for q in r.get("quality_checks") or []:
        if isinstance(q, dict) and q.get("id"):
            ref = _calc_ref(refs, f"calc:check:{safe(q['id'])}", "Quality check")
            detail = q.get("detail") if isinstance(q.get("detail"), dict) else {}
            checks.append({"ref": ref, **_pick(q, ("trigger", "severity", "category", "facility", "documents")),
                           "message": clip(q.get("message")),
                           **_pick(detail, ("missing_months", "coverage_percent"))})
    partly = [_pick(p, ("document_id", "file_name", "reason")) for p in r.get("partly_read_documents") or []
              if isinstance(p, dict)]
    rows_o, more_o = _rows(open_items)
    rows_a, _ = _rows(awaiting)
    rows_x, _ = _rows(excluded)
    rows_q, _ = _rows(checks)
    gate = (r.get("methodology_gate") or {}).get("messages") or []
    return {"reporting_period": r.get("reporting_period"), "blocked": clip(r.get("gwp_blocked"), 300)
            or clip(r.get("period_blocked"), 300) or clip(" ".join(gate), 600) or None, "scope_totals": totals, "comparisons": comparisons,
            "lines": lines[:MAX_ROWS], "needs_input": rows_o, "awaiting_review": rows_a, "excluded": rows_x,
            "quality_checks": rows_q, "partly_read_documents": partly[:MAX_ROWS],
            "documents_considered": r.get("documents_considered"), "documents_reviewed": r.get("documents_reviewed"),
            "tolerance_pct": r.get("tolerance_pct"), **({"more": more_o} if more_o else {})}


async def list_requests(ctx: Context, db: AsyncSession, args: ToolArgs, refs: Collector) -> dict[str, Any]:
    rows = await workpaper_item_service.list_items(db, ctx.engagement["id"], "ask")
    activity = await replies.activity(db, ctx.engagement["id"])
    summaries = [rts.request_summary(r["payload"], rts.key_of(r["payload"]), None, activity.get(str(r["payload"].get("id"))))
                 for r in rows if isinstance(r.get("payload"), dict) and r["payload"].get("id")]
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
                                            "raisedBy", "raisedAt", "documentId", "replyCount", "fileCount")),
                    "text": clip(s.get("text"))})
    return {"count": len(summaries), "by_status": counts, "requests": out, **({"more": more} if more else {})}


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

    if args.field or args.query:
        found = meth.explain_matches(records, args.query, args.field)
        for match in found.get("matches") or []:
            ref = f"meth:{safe(match['field_key'])}"
            refs.append(Ref(ref, "methodology", clip(match.get("field"), 100) or str(match["field_key"])))
            match["meth_ref"] = ref
            for item in (match.get("explanation") or {}).get("items") or []:
                add_doc(item)
            match["ref"] = ref  # the match's own source; its quotes cite their documents
        return {"matches": found.get("matches") or [], **({"note": found["note"]} if found.get("note") else {})}
    found = meth.summary(records, args.document)
    for row in found.get("suggestions") or []:
        ref = f"meth:{safe(row['field_key'])}"
        refs.append(Ref(ref, "methodology", clip(row.get("field"), 100) or str(row["field_key"])))
        row["ref"] = ref
    return found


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
}
assert set(TOOLS) == set(ask.TOOL_NAMES)

FAILED = "This lookup failed, so its data is not available. Say what could not be read; do not guess."


async def look(ctx: Context, call: ToolCall, evidence: Evidence) -> str:
    """Run one lookup and return its result as the model sees it (JSON, cut to size). The sources it named that are
    still in that text become citable; the figures in it are the ones an answer may state."""

    tool = TOOLS.get(call.tool)
    refs: Collector = []
    if tool is None:
        result: dict[str, Any] = {"error": f"No lookup named '{clip(call.tool, 60)}'. Use one of: {', '.join(TOOLS)}."}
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
    text, _cut = ask.fit(result)
    for ref in refs:
        if ref.ref in text:  # a source the cut dropped cannot be cited
            evidence.add_ref(ref)
    evidence.take(text)
    return text


def category_checker(engagement: dict[str, Any]) -> Callable[[str], bool]:
    """Whether a key is a request category of this engagement (the rule the requests routes use)."""

    settings = engagement.get("settings")
    stored = rts.stored_categories(settings)

    def ok(key: str) -> bool:
        return bool(rts.KEY_SHAPE.match(key)) and rts.node_kind(key, stored, settings) is not None

    return ok
