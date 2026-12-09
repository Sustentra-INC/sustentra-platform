"""Independent AI scoring (``--ai-independent``): how accurate is Sustentra's AI reading whole documents on its own?

Each keyed document is read twice: by the rule-based extractor (AI off), and by the production whole-document AI
read in parts (``AiExtraction.assist(independent=True)``: same parts, overlap, prompts, models and spend guard) with
no extractor value shown to it and every field asked. Both readings are scored by the same ``SetScorer`` against the
same key cells, then compared cell by cell.

What stays the extractor's, because the production AI path needs it: the document's type and target fields, and, on a
file read into several records, the records and their rows (the AI cannot make a record) and the extractor's dates and
ids that tell which record a key cell is about (``ExtractedDoc.locators``; never a scored value).

Spend: the harness ledger keeps the run's total, so the monthly limit (``AI_MONTHLY_CAP_USD``) stops the read as it
does in production; a document that stops there is "Read in part" and listed.

Edge-problem counters. Measurable: ``ai_conflict`` (two parts gave different values for one field), values the checks
dropped by reason, parts with a table-overlap page. Not measurable (production does not expose them): values read
twice and de-duplicated, a record split across a part boundary, a facility or period missing in later parts (the
independent read carries no extractor header, only the type and file name).
"""

from __future__ import annotations

import time
import uuid
from collections import Counter, defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import Any

from backend.app.adapters.llm.base import LlmClient, ModelT, StructuredReply
from backend.app.core.config import AiProvider, Settings, get_settings
from backend.app.services import ai_usage
from backend.app.services import document_parts as dp
from backend.app.services.ai_routing import CAP_REACHED
from backend.app.services.ai_extraction import AI_CONFLICT, AI_SUGGESTED, AiExtraction, part_chars, reading_output
from backend.app.services.ai_locator import row_lines
from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService
from backend.tools.accuracy.ai_replay import HARNESS_ORG_ID, ReplayClaude
from backend.tools.accuracy.keys import KeyCell, read_key
from backend.tools.accuracy.mapping import FAMILIES
from backend.tools.accuracy.ocr import ocr_gap
from backend.tools.accuracy.model import MATCH, MISSED, WRONG, ExtractedDoc, Outcome
from backend.tools.accuracy.normalize import norm_name, numbers_equal, parse_date, parse_number
from decimal import Decimal
from backend.tools.accuracy.report import rates, tally
from backend.tools.accuracy.runner import _env, _items, _texts
from backend.tools.accuracy.scorer import SetScorer

SCORED = (MATCH, WRONG, MISSED)
NOT_SCORED_HERE = frozenset({"document_recognition"})  # the type is the extractor's in both readings
# Extraction fields a key family or the placement score reads (everything else the AI returns is "unmapped").
MAPPED_FIELDS = frozenset({f for spec in FAMILIES.values() for f in spec.fields}
                          | {"facility_name", "service_address", "activity_unit"})
CAN_NOT_MEASURE = ("values_duplicated_across_parts", "records_split_across_a_part_boundary",
                   "facility_or_period_missing_in_later_parts")


class HarnessClock:
    """Wall clock plus the time recorded calls took, so a replay meets the same deadlines the recording did."""

    def __init__(self) -> None:
        self.offset = 0.0

    def __call__(self) -> float:
        return time.monotonic() + self.offset

    def advance(self, seconds: float) -> None:
        self.offset += seconds


class CountingLedger:
    """The run's AI spend: usage per document and a running total the spend guard reads (no database)."""

    def __init__(self) -> None:
        self.total_microusd = 0
        self.calls = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.cost_microusd = 0
        self.unpriced = 0  # calls whose reply had no price (cost_microusd None)

    def begin(self) -> None:
        self.calls = self.input_tokens = self.output_tokens = self.cost_microusd = self.unpriced = 0

    def month_spend_microusd(self, org_id: uuid.UUID) -> int:
        return self.total_microusd

    def record(self, *, org_id: uuid.UUID, engagement_id: uuid.UUID | None, provider: str,
               reply: StructuredReply[Any], document_id: str | None = None) -> None:
        self.calls += 1
        self.input_tokens += reply.usage.prompt_tokens
        self.output_tokens += reply.usage.output_tokens
        if reply.cost_microusd is None:
            self.unpriced += 1
        else:
            self.cost_microusd += int(reply.cost_microusd)
            self.total_microusd += int(reply.cost_microusd)


class TimedClient(LlmClient):
    """Times every call. A replayed call counts for the seconds it took when recorded, and moves the clock by them."""

    def __init__(self, inner: LlmClient, clock: HarnessClock) -> None:
        self._inner = inner
        self._clock = clock
        self.seconds = 0.0

    @property
    def provider(self) -> AiProvider:
        return self._inner.provider

    @property
    def model(self) -> str:
        return self._inner.model

    def structured(self, *, system: str, content: Any, output_type: type[ModelT], max_tokens: int) -> StructuredReply[ModelT]:
        began = time.monotonic()
        try:
            return self._inner.structured(system=system, content=content, output_type=output_type, max_tokens=max_tokens)
        finally:
            if isinstance(self._inner, ReplayClaude):
                recorded = self._inner.last_duration_s
                self.seconds += recorded
                self._clock.advance(recorded)
            else:
                self.seconds += time.monotonic() - began


def reason_per_value() -> str:
    """Whether the production reading schema returns a reason for each value (AI-T2): read from the schema."""

    names = set(reading_output(("probe",)).model_json_schema().get("$defs", {}).get("Reading", {}).get("properties", {}))
    return "returned (presence rate not measured here)" if "reason" in names else "not returned"


# --- one document ------------------------------------------------------------------------------------------------

def _doc_from(out: dict[str, Any], filename: str, result: dict[str, Any] | None = None) -> ExtractedDoc:
    run = out["pipeline_run"]
    targets = frozenset(str(t.get("field_id")) for t in out.get("extraction_targets") or [] if t.get("field_id"))
    line_texts, record_texts = _texts(out)
    shown = out if result is None else {**out, "extraction_result": result}
    return ExtractedDoc(filename=filename, status=run.get("status"), canonical_type_id=run.get("canonical_type_id"),
                        halt_code=(run.get("halt_reason") or {}).get("code"), targets=targets, items=_items(shown),
                        line_texts=line_texts, record_texts=record_texts)


def ai_only_items(result: dict[str, Any]) -> list[dict[str, Any]]:
    """The candidates the AI filled. Nothing else counts, so an extractor value that survived on an early return
    can never be read as the AI's."""

    return [i for i in result.get("items") or [] if AI_SUGGESTED in (i.get("validation_flags") or ())]


def _not_read(outcome: Any) -> str | None:
    """What the read left unread. A read the spend limit stopped before its first call has no part named: the whole
    document was not read."""

    if outcome.not_read:
        return str(outcome.not_read)
    if any(str(w).startswith(CAP_REACHED) for w in outcome.warnings):
        return "the whole document (the spend limit was reached before the first call)"
    return None


def read_document(rules: PipelineOrchestrationService, ai: AiExtraction, ledger: CountingLedger, timer: TimedClient,
                  clock: HarnessClock, path: Path, ocr: bool = False) -> dict[str, Any]:
    """The extractor's reading and the AI's independent one of one document, with what the AI read cost."""

    ledger.begin()
    seconds_before = timer.seconds
    base: dict[str, Any] = {"filename": path.name, "extractor": None, "ai": None, "calls": 0, "parts": 0, "kind": "none",
                            "input_tokens": 0, "output_tokens": 0, "cost_microusd": 0, "wall_s": 0.0,
                            "not_read": None, "dropped": {}, "conflicts": 0, "table_overlap_parts": 0,
                            "parts_planned": 0, "ai_values": Counter(), "unpriced": 0, "multi": False}
    try:
        with _env(TEXTRACT_ENABLED="true" if ocr else "false"):
            out = rules.process_local_document(
                str(path), engagement_id=str(uuid.uuid5(uuid.NAMESPACE_URL, "accuracy-harness")), persist_run=False,
                org_id=None)
    except Exception as exc:  # a document that crashes the reader is a miss for both readings
        crashed = ExtractedDoc(filename=path.name, error=type(exc).__name__)
        return {**base, "extractor": crashed, "ai": crashed}
    extractor = _doc_from(out, path.name)
    base["extractor"] = extractor
    gap = ocr_gap(out.get("parser_output")) if ocr else None  # a scan page OCR could not read: Read in part
    base["not_read"] = gap
    result = out.get("extraction_result") or {}
    base["multi"] = len({i.get("record_index") for i in result.get("items") or []
                         if i.get("record_index") is not None}) > 1
    if not extractor.read or not result.get("items"):
        base["ai"] = extractor  # nothing for the AI to read: no type, no fields (production makes no call either)
        return base
    canonical = str(out["pipeline_run"]["canonical_type_id"])
    target_service = rules._get_target_service()
    began = clock()
    outcome = ai.assist(
        parser_output=out["parser_output"], extraction_result=result, extraction_targets=out["extraction_targets"],
        canonical_type_id=canonical, file_name=path.name, org_id=HARNESS_ORG_ID,
        engagement_id=str(uuid.uuid5(uuid.NAMESPACE_URL, "accuracy-harness")), started=began,
        gap_targets=lambda: target_service.get_targets_for_canonical_type(canonical, include_deprecated=False,
                                                                           include_ai_only=True),
        independent=True)
    filled = ai_only_items(outcome.result)
    ai_doc = _doc_from(out, path.name, {"items": filled})
    ai_doc.locators = extractor.items  # the extractor's record structure and ids find a key cell's record
    records = {i.get("record_index") for i in result.get("items") or [] if i.get("record_index") is not None}
    lines = row_lines(out.get("parser_output") or {})
    planned = overlap = 0
    if len(records) <= 1:
        for part in dp.iter_parts(lines, max_chars=part_chars(ai.settings), max_pages=ai.settings.ai_window_pages):
            planned += 1
            overlap += int(part.overlap > 0)
    base.update(
        ai=ai_doc, calls=ledger.calls, parts=outcome.windows_read, kind="records" if len(records) > 1 else "parts",
        input_tokens=ledger.input_tokens, output_tokens=ledger.output_tokens, cost_microusd=ledger.cost_microusd,
        wall_s=round(timer.seconds - seconds_before, 3), not_read="; ".join(x for x in (_not_read(outcome), gap) if x) or None, dropped=dict(outcome.dropped),
        conflicts=sum(1 for i in filled if AI_CONFLICT in (i.get("validation_flags") or ())),
        parts_planned=planned, table_overlap_parts=overlap,
        ai_values=Counter(str(i.get("field_name")) for i in filled
                          if i.get("normalized_value") is not None or i.get("raw_value") is not None),
        unpriced=ledger.unpriced)
    return base


# --- comparing the two readings ---------------------------------------------------------------------------------

def same_reading(a: str, b: str, *, total: bool = False) -> bool:
    """Two values read for one cell, compared as the scorer compares them: numbers as numbers (0.1% only for a total),
    dates as days, anything else as names."""

    dx, dy = parse_date(a), parse_date(b)
    if dx is not None and dy is not None:
        return dx == dy
    x, y = parse_number(a), parse_number(b)
    if x is not None and y is not None:
        return numbers_equal(x, y, rel_tol=Decimal("0.001") if total else Decimal(0))
    return bool(norm_name(a)) and norm_name(a) == norm_name(b)


def _cells(outcomes: list[Outcome]) -> dict[tuple[str, str, str, str, int], Outcome]:
    seen: Counter[tuple[str, str, str, str]] = Counter()
    keyed: dict[tuple[str, str, str, str, int], Outcome] = {}
    for o in outcomes:
        base = (o.filename, o.family, o.label, o.expected)
        keyed[(*base, seen[base])] = o
        seen[base] += 1
    return keyed


def _blank_pair() -> dict[str, int]:
    return dict.fromkeys(("paired", "agree", "ai_only_correct", "extractor_only_correct", "both_wrong", "both_missed",
                          "disagreements"), 0)


def compare(extractor: list[Outcome], ai: list[Outcome]) -> tuple[dict[str, dict[str, int]], list[dict[str, Any]]]:
    """Per family: how the two readings of the same key cells relate. A cell counts when both scored it
    (match, wrong or missed). ``agree``: both gave a value and the values agree (both right, or both the same wrong
    value); ``disagreements``: both gave a value and they differ; ``both_wrong``: neither matched the key (a wrong
    value or none); ``both_missed``: neither gave a value (part of ``both_wrong``). Returns the counts and the
    disagreements (document, family, label, record) for the JSON only."""

    mine, theirs = _cells(extractor), _cells(ai)
    families: dict[str, dict[str, int]] = defaultdict(_blank_pair)
    detail: list[dict[str, Any]] = []
    for key, e in mine.items():
        a = theirs.get(key)
        if a is None or e.family in NOT_SCORED_HERE or e.status not in SCORED or a.status not in SCORED:
            continue
        c = families[e.family]
        c["paired"] += 1
        if e.status == MATCH and a.status != MATCH:
            c["extractor_only_correct"] += 1
        elif a.status == MATCH and e.status != MATCH:
            c["ai_only_correct"] += 1
        if e.status != MATCH and a.status != MATCH:
            c["both_wrong"] += 1
            c["both_missed"] += int(e.status == MISSED and a.status == MISSED)
        if e.status in (MATCH, WRONG) and a.status in (MATCH, WRONG):
            same = (e.status == MATCH and a.status == MATCH) or (
                e.status == WRONG and a.status == WRONG and same_reading(
                    e.actual, a.actual, total="(sum of" in e.actual + a.actual))
            if same:
                c["agree"] += 1
            else:
                c["disagreements"] += 1
                detail.append({"document": e.filename, "family": e.family, "label": e.label,
                               "record": a.record if a.record is not None else e.record})
    return dict(sorted(families.items())), detail


def _scores(outcomes: list[Outcome]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for family, c in tally([o for o in outcomes if o.family not in NOT_SCORED_HERE]).items():
        out[family] = {"match": c["match"], "wrong": c["wrong"], "missed": c["missed"], "scored": c["scored"],
                       **{k: v for k, v in rates(c).items() if k in ("precision", "recall")}}
    return out


def _sum(rows: list[dict[str, int]]) -> dict[str, int]:
    total: Counter[str] = Counter()
    for row in rows:
        total.update(row)
    return dict(total)


AI_MODE = "independent_values_extractor_structure"
AI_MODE_NOTE = ("AI values given the extractor's document type and records (record splitting and row selection come "
                "from the extractor)")


def _family_block(extractor: list[Outcome], ai: list[Outcome]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    pairs, detail = compare(extractor, ai)
    ext, art = _scores(extractor), _scores(ai)
    return {f: {"extractor": ext.get(f), "ai": art.get(f), **pairs.get(f, _blank_pair())}
            for f in sorted({*ext, *art, *pairs})}, detail


def summarize(label: str, docs: list[dict[str, Any]], extractor_outcomes: list[Outcome], ai_outcomes: list[Outcome],
              ai_unscored_values: int) -> dict[str, Any]:
    families, detail = _family_block(extractor_outcomes, ai_outcomes)
    multi = {d["filename"] for d in docs if d.get("multi")}
    by_structure = {}
    for name, keep in (("single_record", lambda o: o.filename not in multi), ("multi_record", lambda o: o.filename in multi)):
        by_structure[name] = {
            "documents": sum(1 for d in docs if (d["filename"] in multi) == (name == "multi_record")),
            "families": _family_block([o for o in extractor_outcomes if keep(o)], [o for o in ai_outcomes if keep(o)])[0]}
    unmapped: Counter[str] = Counter()
    for d in docs:
        for name, n in d["ai_values"].items():
            if name not in MAPPED_FIELDS:
                unmapped[name] += n
    cost = [{"document": d["filename"], "parts": d["parts"], "calls": d["calls"], "input_tokens": d["input_tokens"],
             "output_tokens": d["output_tokens"], "usd": round(d["cost_microusd"] / ai_usage.MICRO, 6),
             "wall_s": d["wall_s"], "unpriced_calls": d.get("unpriced", 0)}
            for d in docs if d["calls"]]
    unpriced = sum(c["unpriced_calls"] for c in cost)
    dropped: Counter[str] = Counter()
    for d in docs:
        dropped.update(d["dropped"])
    partial = [d["filename"] for d in docs if d["not_read"]]
    return {
        "set": label,
        "documents": len(docs),
        "documents_read_by_ai": len(cost),
        "ai_mode": AI_MODE,
        "ai_mode_note": AI_MODE_NOTE,
        "families": families,
        "families_by_document_structure": by_structure,
        "totals": {"extractor": _total(extractor_outcomes), "ai": _total(ai_outcomes), **_sum([{k: v for k, v in f.items() if k not in ("extractor", "ai")}
                                                                      for f in families.values()])},
        "disagreement_ids": detail,  # document and field ids: this JSON only, never the markdown
        "unmapped_ai_fields": dict(sorted(unmapped.items())),
        "ai_values_with_no_key_cell": ai_unscored_values,
        "cost": {"input_tokens": sum(c["input_tokens"] for c in cost), "output_tokens": sum(c["output_tokens"] for c in cost),
                 "usd": round(sum(c["usd"] for c in cost), 6), "unpriced_calls": unpriced,
                 "usd_is_lower_bound": unpriced > 0, "wall_s": round(sum(c["wall_s"] for c in cost), 3),
                 "parts": sum(c["parts"] for c in cost), "per_document": cost},
        "read_in_part": {"count": len(partial), "documents": partial},
        "edge_problems": {
            "ai_conflict_values": sum(d["conflicts"] for d in docs),
            "parts_planned_single_record_documents": sum(d["parts_planned"] for d in docs),
            "parts_with_table_overlap": sum(d["table_overlap_parts"] for d in docs),
            "dropped_by_reason": dict(sorted(dropped.items())),
            "not_measurable": list(CAN_NOT_MEASURE),
        },
    }


def _total(outcomes: list[Outcome]) -> dict[str, Any]:
    families = _scores(outcomes)
    c = {k: sum(f[k] for f in families.values()) for k in ("match", "wrong", "missed", "scored")}
    given = c["match"] + c["wrong"]
    return {**c, "precision": round(c["match"] / given, 4) if given else None,
            "recall": round(c["match"] / c["scored"], 4) if c["scored"] else None}


# --- the run ----------------------------------------------------------------------------------------------------

def run_set(label: str, docs_dir: Path, key_path: Path, rules: PipelineOrchestrationService, ai: AiExtraction,
            ledger: CountingLedger, timer: TimedClient, clock: HarnessClock) -> dict[str, Any]:
    cells: list[KeyCell] = read_key(key_path, label)
    keyed = {c.filename for c in cells} & {p.name for p in docs_dir.iterdir() if p.is_file()}
    read = [read_document(rules, ai, ledger, timer, clock, p) for p in sorted(docs_dir.iterdir())
            if p.is_file() and p.name in keyed]
    ext_scorer = SetScorer(label, cells, {d["filename"]: d["extractor"] for d in read})
    ai_scorer = SetScorer(label, cells, {d["filename"]: d["ai"] for d in read})
    summary = summarize(label, read, ext_scorer.score(), ai_scorer.score(), sum(ai_scorer.extracted_unscored.values()))
    summary["documents_keyed_not_found"] = len({c.filename for c in cells} - keyed)
    return summary


def build_ai(client: LlmClient, base: Settings | None = None) -> tuple[AiExtraction, CountingLedger, TimedClient, HarnessClock]:
    clock = HarnessClock()
    timer = TimedClient(client, clock)
    ledger = CountingLedger()
    settings = (base or get_settings()).model_copy(update={"ai_suggestions_enabled": True, "s1_ai_routing_shadow": False})
    factory: Callable[[Settings], LlmClient | None] = lambda _s: timer  # noqa: E731
    return AiExtraction(settings=settings, client_factory=factory, ledger=ledger, clock=clock), ledger, timer, clock


def render_markdown(summaries: dict[str, dict[str, Any]], mode: str) -> str:
    """Counts and rates only: no document, field id or value."""

    def pct(x: float | None) -> str:
        return "-" if x is None else f"{x:.0%}"

    lines = [f"# Independent AI read vs extractor ({mode})", "", f"**{AI_MODE_NOTE}.**", "",
             "AI = Sustentra's AI reading the whole document in parts, no extractor values shown. Same key, scorer and tolerances.",
             f"Reason per value: {reason_per_value()}.", ""]
    for name, s in summaries.items():
        t, cost = s["totals"], s["cost"]
        lines += [f"## {name}", "",
                  f"{s['documents']} documents, {s['documents_read_by_ai']} read by the AI, {s['read_in_part']['count']} ended Read in part. "
                  f"Cost {'at least ' if cost['unpriced_calls'] else ''}${cost['usd']:.2f}"
                  + (f" (cost incomplete: {cost['unpriced_calls']} calls unpriced)" if cost["unpriced_calls"] else "") + f" ({cost['input_tokens']:,} in, {cost['output_tokens']:,} out tokens, {cost['parts']} parts, {cost['wall_s']:.0f}s).", "",
                  "| family | ext P | ext R | AI P | AI R | agree | AI only right | ext only right | both wrong | disagree |",
                  "|---|---|---|---|---|---|---|---|---|---|"]
        for family, f in s["families"].items():
            e, a = f["extractor"] or {}, f["ai"] or {}
            lines.append(f"| {family} | {pct(e.get('precision'))} | {pct(e.get('recall'))} | {pct(a.get('precision'))} | "
                         f"{pct(a.get('recall'))} | {f['agree']} | {f['ai_only_correct']} | {f['extractor_only_correct']} | "
                         f"{f['both_wrong']} | {f['disagreements']} |")
        lines.append(f"| **all** | {pct(t['extractor']['precision'])} | {pct(t['extractor']['recall'])} | {pct(t['ai']['precision'])} | "
                     f"{pct(t['ai']['recall'])} | {t.get('agree', 0)} | {t.get('ai_only_correct', 0)} | "
                     f"{t.get('extractor_only_correct', 0)} | {t.get('both_wrong', 0)} | {t.get('disagreements', 0)} |")
        for structure, block in s["families_by_document_structure"].items():
            lines += ["", f"{structure.replace('_', '-')} documents ({block['documents']}):", "",
                      "| family | ext P | ext R | AI P | AI R | agree | AI only right | ext only right | both wrong | disagree |",
                      "|---|---|---|---|---|---|---|---|---|---|"]
            for family, f in block["families"].items():
                e, a = f["extractor"] or {}, f["ai"] or {}
                lines.append(f"| {family} | {pct(e.get('precision'))} | {pct(e.get('recall'))} | {pct(a.get('precision'))} | "
                             f"{pct(a.get('recall'))} | {f['agree']} | {f['ai_only_correct']} | {f['extractor_only_correct']} | "
                             f"{f['both_wrong']} | {f['disagreements']} |")
        edge = s["edge_problems"]
        lines += ["", f"Unmapped AI fields: {s['unmapped_ai_fields'] or 'none'}. AI values with no key cell: {s['ai_values_with_no_key_cell']}.",
                  f"Edge problems: ai_conflict {edge['ai_conflict_values']}, parts with table overlap {edge['parts_with_table_overlap']} "
                  f"of {edge['parts_planned_single_record_documents']} planned, dropped {edge['dropped_by_reason'] or 'none'}. "
                  f"Not measurable: {', '.join(edge['not_measurable'])}.", ""]
    return "\n".join(lines)
