"""AI-T1 (Aman's test 1): Sustentra's AI read in parts against the rule extractors, both scored on the answer keys.

Every keyed document of every set is read twice, in process (no server, no database):

* by the rule extractors (the production pipeline with every AI hook off, Textract off);
* by the production whole-document AI read in parts (``AiExtraction.assist(independent=True)``: the same parts,
  overlap, prompts, model, multi-record fill and spend guard as production), asked for every field and shown no
  extractor value. The document type and, on a multi-record file, the records stay the extractor's.

Both readings go through the accuracy harness's scorer (``backend.tools.accuracy``: same key parsing, field mapping,
normalisation and tolerances), and every key cell is then put in one bucket:

    agree       both gave a value and the values are the same (both right, or the same wrong value)
    disagree    both gave a value and they differ
    ai_only     only the AI gave a value          rule_only   only the rules gave a value
    both_missed neither gave a value              not_targeted / unmapped / unscored: not a scored cell

Per set, per document type, per field family and per document: those buckets, each reader's match / wrong / missed,
and the AI cost (tokens and USD from the adapter's own cost accounting). Writes ``summary.md``, ``fields.csv`` (one
row per key cell, short values only) and ``documents.csv`` to ``--out``. No document text is written or printed.

    python backend/scripts/ai_t1_run.py --dry-run --set STG DOCS KEY --set NPL DOCS KEY --set LHF DOCS KEY
    python backend/scripts/ai_t1_run.py --max-usd 15 --set STG DOCS KEY ...  # real AI: asks for the key, hidden

The API key: ``ANTHROPIC_API_KEY`` from the environment, else asked at a hidden prompt (never on a command line; with
no terminal the run stops instead). The key goes to the client through this run's settings only: it is never put in
the environment, written, logged or echoed. ``--max-usd`` stops the AI before the run's cost could pass it: the
production spend guard is set to the budget less one worst-case call, and a wrapper refuses any call that could still
cross it. A worst-case call is a declined attempt plus a full reply at the dearest rate among the model and its
fallbacks, times the retries. A call that times out, drops the connection or comes back unpriced is counted at that
worst case; a call the service refused before any work (400, 401, 403, 404, 413, 422, or another 4xx on the first
attempt) is counted at 0. A cap not above one worst-case call is refused up front. A rejected key stops the run at once
(what was read is still written, the rest is marked not read, exit 2). ``--dry-run`` reads with the rules only: no key, no network, no cost.
"""

from __future__ import annotations

import argparse
import csv
import getpass
import logging
import math
import os
import re
import sys
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from backend.app.adapters.llm.base import LlmClient, ModelT, StructuredReply  # noqa: E402
from backend.app.core.config import AiProvider, Settings, get_settings  # noqa: E402
from backend.tools.accuracy.ocr import DEFAULT_CACHE, DEFAULT_MAX_OCR_USD, OcrSetup  # noqa: E402
from backend.tools.accuracy.model import MATCH, MISSED, NOT_TARGETED, WRONG, ExtractedDoc, Outcome  # noqa: E402

SCORED = (MATCH, WRONG, MISSED)
GIVEN = (MATCH, WRONG)
AGREE, DISAGREE, AI_ONLY, RULE_ONLY, BOTH_MISSED = "agree", "disagree", "ai_only", "rule_only", "both_missed"
UNMAPPED, NOT_TARGETED_CELL, UNSCORED_CELL = "unmapped", "not_targeted", "unscored"
BUCKETS = (AGREE, DISAGREE, AI_ONLY, RULE_ONLY, BOTH_MISSED)
# The document's type (and the non-evidence verdict) is the extractor's in both readings: not an AI comparison.
TYPE_FAMILIES = frozenset({"document_recognition", "non_evidence_rejected"})
VALUE_CHARS = 60  # a value in the CSV is cut to this: short field values only, never text
MICRO = 1_000_000
DEFAULT_MAX_USD = 15.0
PROVIDERS = ("anthropic", "bedrock")
# Internal tool output: the run is labelled with who served it and which model.
PROVIDER_LABELS = {"anthropic": "Anthropic API", "bedrock": "Amazon Bedrock (Claude)",
                   "bedrock_converse": "Amazon Bedrock (Converse API)"}
WORST_CASE_SAFETY = 1.5  # one call's worst case, times this, is held back from the budget


# --- scoring (pure: unit-tested with fictional outcomes) ----------------------------------------------------------

def _same_value(a: str, b: str) -> bool:
    from backend.tools.accuracy.independent import same_reading
    return same_reading(a, b, total="(sum of" in a + b)


def bucket(rules: Outcome, ai: Outcome | None) -> str:
    """The bucket of one key cell. ``ai`` None: no AI reading (a dry run), so only the rules' side is known."""

    statuses = {rules.status} | ({ai.status} if ai is not None else set())
    if not statuses & set(SCORED):
        if rules.reason == "no_mapping":
            return UNMAPPED
        return NOT_TARGETED_CELL if rules.status == NOT_TARGETED else UNSCORED_CELL
    if ai is None:
        return ""
    rule_given, ai_given = rules.status in GIVEN, ai.status in GIVEN
    if rule_given and ai_given:
        if rules.status == MATCH and ai.status == MATCH:
            return AGREE
        if rules.status == WRONG and ai.status == WRONG and _same_value(rules.actual, ai.actual):
            return AGREE
        return DISAGREE
    if ai_given:
        return AI_ONLY
    if rule_given:
        return RULE_ONLY
    return BOTH_MISSED


def pair(rules: list[Outcome], ai: list[Outcome] | None) -> list[tuple[Outcome, Outcome | None]]:
    """Each rules outcome with the AI outcome of the same key cell (same document, family, label, expected value and
    occurrence). Both scorers read the same key cells in the same order, so the n-th repeat pairs with the n-th."""

    if ai is None:
        return [(o, None) for o in rules]

    def keyed(outcomes: list[Outcome]) -> dict[tuple[str, str, str, str, int], Outcome]:
        seen: Counter[tuple[str, str, str, str]] = Counter()
        out: dict[tuple[str, str, str, str, int], Outcome] = {}
        for o in outcomes:
            base = (o.filename, o.family, o.label, o.expected)
            out[(*base, seen[base])] = o
            seen[base] += 1
        return out

    theirs = keyed(ai)
    return [(o, None if o.family in TYPE_FAMILIES else theirs.get(k)) for k, o in keyed(rules).items()]


@dataclass
class Tally:
    """Counts for one group of key cells (a set, a type, a family, a document)."""

    cells: int = 0  # scored by at least one reader (each reader's counts are on the cells it scored)
    rules: Counter[str] = field(default_factory=Counter)  # match / wrong / missed
    ai: Counter[str] = field(default_factory=Counter)
    buckets: Counter[str] = field(default_factory=Counter)
    correct: Counter[str] = field(default_factory=Counter)  # agree / ai_only / rule_only cells that match the key
    not_scored: Counter[str] = field(default_factory=Counter)  # not_targeted / unmapped / unscored

    def add(self, rules: Outcome, ai: Outcome | None) -> None:
        b = bucket(rules, ai)
        if b in (UNMAPPED, NOT_TARGETED_CELL, UNSCORED_CELL):
            self.not_scored[b] += 1
            return
        self.cells += 1
        if rules.status in SCORED:  # each reader is counted on the cells its own scorer scored
            self.rules[rules.status] += 1
        if ai is not None and ai.status in SCORED:
            self.ai[ai.status] += 1
        if b:
            self.buckets[b] += 1
            if (b == AGREE and rules.status == MATCH) or (b == AI_ONLY and ai is not None and ai.status == MATCH) \
                    or (b == RULE_ONLY and rules.status == MATCH):
                self.correct[b] += 1

    def merge(self, other: Tally) -> None:
        self.cells += other.cells
        for mine, theirs in ((self.rules, other.rules), (self.ai, other.ai), (self.buckets, other.buckets),
                             (self.correct, other.correct), (self.not_scored, other.not_scored)):
            mine.update(theirs)

    @property
    def agreement(self) -> float | None:
        """Agree over the cells where both readers gave a value."""

        both = self.buckets[AGREE] + self.buckets[DISAGREE]
        return self.buckets[AGREE] / both if both else None


def precision(c: Counter[str]) -> float | None:
    given = c[MATCH] + c[WRONG]
    return c[MATCH] / given if given else None


def recall(c: Counter[str]) -> float | None:
    scored = c[MATCH] + c[WRONG] + c[MISSED]
    return c[MATCH] / scored if scored else None


def tally_by(rows: Iterable[tuple[Outcome, Outcome | None]], key: Callable[[Outcome], str]) -> dict[str, Tally]:
    groups: dict[str, Tally] = defaultdict(Tally)
    for rules, ai in rows:
        groups[key(rules)].add(rules, ai)
    return dict(sorted(groups.items()))


# --- the AI key and the budget -------------------------------------------------------------------------------------

NO_KEY = "no key given: nothing was run (run without the AI for the rules alone: --dry-run, or no --ai)"
KEY_REJECTED = "the key was rejected by the service (401): the rest of the run was not read. Check the key and run again."


def obtain_key() -> str:
    """The API key for this process only: ANTHROPIC_API_KEY from the environment, else a hidden prompt. It is returned
    to the caller and handed to the client through the run's settings; a prompted key is never put in the environment
    (child processes inherit it), written, logged or echoed."""

    key = (os.environ.get("ANTHROPIC_API_KEY") or "").strip()
    if key:
        return key
    if not sys.stdin.isatty():  # getpass would fall back to reading (and echoing) stdin
        raise SystemExit(NO_KEY)
    try:
        key = getpass.getpass("API key for Sustentra's AI (hidden): ").strip()
    except (EOFError, KeyboardInterrupt):
        raise SystemExit(NO_KEY) from None
    if not key:
        raise SystemExit(NO_KEY)
    return key


def worst_case_call_usd(settings: Settings, out_tokens: int | None = None) -> float:
    """The most one call can cost, retries included. The refusal fallback can bill a declined attempt on the model and
    a reply from a fallback model, so a call is priced as a full part in and the largest reply out at the model's
    rate (the declined attempt) plus the same at the dearest rate among the model and every priced fallback target
    (the reply), times one attempt plus the client's retries, times a safety factor. For Bedrock Converse the second
    term also covers the JSON-in-text repair's second call: keep it."""

    from backend.app.adapters.llm.base import MAX_RETRIES
    from backend.app.adapters.llm.pricing import price_for, prices_for_provider
    from backend.app.services import ai_extraction, ai_record_fill

    if out_tokens is None:
        out_tokens = max(ai_extraction.MAX_OUTPUT_TOKENS, ai_record_fill.MAX_OUTPUT_TOKENS)
    own = price_for(settings.ai_provider, settings.ai_model, prompt_tokens=settings.ai_part_tokens)
    tokens_in, tokens_out = Decimal(settings.ai_part_tokens), Decimal(out_tokens)
    attempt = tokens_in * own.input + tokens_out * own.output
    # Bedrock Converse has no refusal fallback: the reply is at the model's own rate.
    fallbacks = [own] if settings.ai_provider == "bedrock_converse" else prices_for_provider(settings.ai_provider)
    reply = max(tokens_in * p.input + tokens_out * p.output for p in fallbacks)
    return float((attempt + reply) / MICRO) * (1 + MAX_RETRIES) * WORST_CASE_SAFETY


def minimum_cap_usd(worst_case_usd: float) -> float:
    """The smallest ``--max-usd`` that lets a run make a call: one worst-case call rounded up to the cent, plus one
    cent. The production spend limit is the cap less one worst-case call and it refuses at ``spent >= limit``, so the
    cap must be above one worst-case call or the limit is 0 and no call is made."""

    return (math.ceil(round(worst_case_usd * 100, 9)) + 1) / 100


def cap_too_small(max_usd: float, worst_case_usd: float) -> str | None:
    """The refusal when the cap does not leave room for a call (it must be above one worst-case call), else None."""

    if round(max_usd * MICRO) - round(worst_case_usd * MICRO) >= 1:
        return None
    minimum = minimum_cap_usd(worst_case_usd)
    return (f"--max-usd ${max_usd:.2f} is not above the cost of one worst-case call (${worst_case_usd:.4f}), so no call "
            f"could be made. The smallest cap that can make a call is ${minimum:.2f}: run again with "
            f"--max-usd {minimum:.2f} or more.")


# Statuses the SDK never retries: a request refused with one of these did no work, however many attempts came before.
NEVER_RETRIED = frozenset({400, 401, 403, 404, 413, 422})


def _retry_count(exc: BaseException) -> str | None:
    """The ``x-stainless-retry-count`` header of the request that got the final answer, found on the error or its cause
    (the adapter wraps the SDK's error). None when it is not there."""

    seen: BaseException | None = exc
    for _ in range(4):
        if seen is None:
            return None
        try:
            value = seen.request.headers.get("x-stainless-retry-count")  # type: ignore[attr-defined]
        except Exception:  # no request on this error
            value = None
        if value is not None:
            return str(value)
        seen = seen.__cause__
    return None


def refused_before_work(exc: BaseException) -> bool:
    """The service refused the request before doing any work, so nothing was billed. True for a status the SDK never
    retries (400, 401, 403, 404, 413, 422), and for any other 4xx except 408 (429, 409...) only when the final request
    was the first attempt (retry count "0"): after a retry, an earlier attempt may have timed out after billed work.
    A missing header counts as not known."""

    status = getattr(exc, "status_code", None)
    if not isinstance(status, int) or isinstance(status, bool):
        return False
    if status in NEVER_RETRIED:
        return True
    return 400 <= status < 500 and status != 408 and _retry_count(exc) == "0"


def user_wording(text: str) -> str:
    """What this tool shows says "Sustentra's AI": no vendor, no model id."""

    text = re.sub(r"claude-[\w.\-]+", "the model", text)
    return text.replace("Claude", "Sustentra's AI").replace("Anthropic", "the provider").replace("anthropic", "the provider")


class UserWording(logging.Filter):
    """The app's own log lines name the model vendor and model ids; this tool's output does not."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = user_wording(str(record.getMessage()))
        record.args = None
        return True


class KeyRejected(BaseException):
    """The service answered 401. A BaseException so the AI code's ``except Exception`` cannot swallow it: the run stops
    at the first one instead of going through every document."""


class BudgetExceeded(RuntimeError):
    pass


class BudgetGuard(LlmClient):
    """Refuses a call that could take the run past ``max_usd`` (the AI code reads that as a failed call and stops the
    document's read); counts the adapter's own cost of every reply."""

    def __init__(self, inner: LlmClient, max_usd: float, worst_case_usd: float) -> None:
        self._inner = inner
        self.max_micro = round(max_usd * MICRO)
        self.worst_micro = round(worst_case_usd * MICRO)
        self.spent_micro = 0  # counted against the cap: priced replies, plus the worst case of an unknown outcome
        self.priced_micro = 0  # the adapter's own price of the replies received (no worst-case charges)
        self.refused = 0
        self.failed = 0
        self.unpriced = 0

    @property
    def provider(self) -> AiProvider:
        return self._inner.provider

    @property
    def model(self) -> str:
        return self._inner.model

    def structured(self, *, system: str, content: Any, output_type: type[ModelT], max_tokens: int) -> StructuredReply[ModelT]:
        if self.spent_micro + self.worst_micro > self.max_micro:
            self.refused += 1
            raise BudgetExceeded("the --max-usd budget could be exceeded by this call")
        try:
            reply = self._inner.structured(system=system, content=content, output_type=output_type, max_tokens=max_tokens)
        except Exception as exc:
            self.failed += 1  # the AI code reads it as a failed call; the type is all that is ever shown
            if getattr(exc, "status_code", None) == 401:
                raise KeyRejected(KEY_REJECTED) from None
            if not refused_before_work(exc):
                self.spent_micro += self.worst_micro  # timeout, dropped connection, 5xx: unknown what was billed
            raise
        if reply.cost_microusd is None:
            self.unpriced += 1
            self.spent_micro += self.worst_micro  # billed but not priced: count the worst case
        else:
            self.spent_micro += int(reply.cost_microusd)
            self.priced_micro += int(reply.cost_microusd)
        return reply


# --- the run --------------------------------------------------------------------------------------------------------

@dataclass
class SetRun:
    name: str
    docs: list[dict[str, Any]]  # independent.read_document's dict (or the rules-only equivalent)
    pairs: list[tuple[Outcome, Outcome | None]]
    types: dict[str, str]  # filename -> the extractor's document type
    key_types: dict[str, str]  # filename -> the key's document type
    unmapped_labels: dict[str, int]
    rules_values_no_key: int
    ai_values_no_key: int
    unmapped_ai_fields: dict[str, int]
    keyed_not_found: int
    rejected: bool = False  # the service rejected the key while this set was being read


def _type_of(doc: ExtractedDoc | None) -> str:
    if doc is None:
        return "(not read)"
    if doc.error:
        return f"(error {doc.error})"
    return doc.canonical_type_id or (f"(halted {doc.halt_code})" if doc.halt_code else "(untyped)")


NOT_READ_REJECTED = "the whole document (the run stopped: the key was rejected)"


def _read_count(docs: list[dict[str, Any]]) -> str:
    """'3 keyed documents read', or '1 of 3 keyed documents read (2 not read: the key was rejected)'."""
    unread = sum(1 for d in docs if d.get("not_read") == NOT_READ_REJECTED)
    if not unread:
        return f"{len(docs)} keyed documents read"
    return f"{len(docs) - unread} of {len(docs)} keyed documents read ({unread} not read: the key was rejected)"


def unread_document(path: Path, rules_read: Callable[[Path], dict[str, Any]]) -> dict[str, Any]:
    """A document the AI never read because the run stopped: the extractor's reading (free, local), no AI values, and
    the whole document marked not read."""

    doc = rules_read(path)
    return {**doc, "ai": ExtractedDoc(filename=path.name, error="not_read"), "not_read": NOT_READ_REJECTED}


def run_set(name: str, docs_dir: Path, key_path: Path, read: Callable[[Path], dict[str, Any]], with_ai: bool,
            unread: Callable[[Path], dict[str, Any]] | None = None, stopped: bool = False) -> SetRun:
    from backend.tools.accuracy.independent import MAPPED_FIELDS
    from backend.tools.accuracy.keys import read_key
    from backend.tools.accuracy.scorer import SetScorer

    cells = all_cells = read_key(key_path, name)
    present = {p.name for p in docs_dir.iterdir() if p.is_file()}
    keyed = {c.filename for c in cells} & present
    docs = []
    for path in sorted(docs_dir.iterdir()):
        if path.is_file() and path.name in keyed:
            if stopped and unread is not None:
                docs.append(unread(path))
                continue
            print(f"  {name}: {path.name}", file=sys.stderr, flush=True)
            try:
                docs.append(read(path))
            except KeyRejected:
                if unread is None:
                    raise
                stopped = True  # this document and every one after it are marked not read
                docs.append(unread(path))
    # A document the run stopped before reading stays out of every comparison, so both readers cover the same documents.
    unread_names = {d["filename"] for d in docs if d.get("not_read") == NOT_READ_REJECTED}
    cells = [c for c in cells if c.filename not in unread_names]
    docs_scored = [d for d in docs if d["filename"] not in unread_names]
    rules_scorer = SetScorer(name, cells, {d["filename"]: d["extractor"] for d in docs_scored})
    rules_outcomes = rules_scorer.score()
    ai_outcomes: list[Outcome] | None = None
    ai_no_key = 0
    unmapped_ai: Counter[str] = Counter()
    if with_ai:
        ai_scorer = SetScorer(name, cells, {d["filename"]: d["ai"] for d in docs_scored})
        ai_outcomes = ai_scorer.score()
        ai_no_key = sum(ai_scorer.extracted_unscored.values())
        for d in docs_scored:
            for fname, n in (d.get("ai_values") or {}).items():
                if fname not in MAPPED_FIELDS:
                    unmapped_ai[fname] += n
    key_types: dict[str, str] = {}
    for c in cells:
        key_types.setdefault(c.filename, c.document_type)
    keyed_not_found = len({c.filename for c in all_cells} - present)
    return SetRun(name, docs, pair(rules_outcomes, ai_outcomes), {d["filename"]: _type_of(d["extractor"]) for d in docs},
                  key_types, dict(sorted(rules_scorer.unmapped_labels.items())),
                  sum(rules_scorer.extracted_unscored.values()), ai_no_key, dict(sorted(unmapped_ai.items())),
                  keyed_not_found, stopped)


def rules_reader(ocr: OcrSetup | None = None) -> Callable[[Path], dict[str, Any]]:
    from backend.tools.accuracy.runner import _env, build_service, extract_document

    service, _ = build_service(None, ocr.parser_service if ocr else None)

    def read(path: Path) -> dict[str, Any]:
        with _env(TEXTRACT_ENABLED="true" if ocr else "false"):
            doc = extract_document(service, None, path, ocr=ocr is not None)
        gap = doc.ocr_gap
        return {"filename": path.name, "extractor": doc, "ai": None, "calls": 0, "parts": 0, "input_tokens": 0,
                "output_tokens": 0, "cost_microusd": 0, "unpriced": 0, "not_read": gap, "dropped": {}, "multi": False}

    return read


def ai_reader(client: LlmClient, settings: Settings,
              ocr: OcrSetup | None = None) -> Callable[[Path], dict[str, Any]]:
    from backend.tools.accuracy import independent
    from backend.tools.accuracy.runner import build_service

    rules, _ = build_service(None, ocr.parser_service if ocr else None)
    ai, ledger, timer, clock = independent.build_ai(client, base=settings)

    def read(path: Path) -> dict[str, Any]:
        return independent.read_document(rules, ai, ledger, timer, clock, path, ocr=ocr is not None)

    return read


def ai_settings(max_usd: float, key: str = "", *, provider: str = "anthropic", model: str | None = None,
                region: str | None = None, price_input: str | None = None,
                price_output: str | None = None, replay: bool = False) -> tuple[Settings, float]:
    """The run's settings: the chosen provider (Anthropic by default), AI on, whole documents (no short inline
    deadline), and the spend guard at the budget less one worst-case call. Returns (settings, worst case of one call in
    USD). ``provider="bedrock"`` is the Converse API (``ai_provider="bedrock_converse"``): it needs ``model`` and a
    region, signs with the AWS credential chain, and a model with no table price needs ``price_input`` and
    ``price_output`` (USD per million tokens)."""

    from pydantic import SecretStr

    base = get_settings()
    updates: dict[str, Any] = {"ai_suggestions_enabled": True, "s1_ai_routing_shadow": False,
                               "ai_inline_budget_seconds": 600, "s1_reader_max_run_seconds": 7200}
    if provider == "bedrock":
        from backend.app.adapters.llm.pricing import set_explicit_price

        if not model or not model.strip():
            raise ValueError("--provider bedrock needs --model (for example us.xai.grok-4.6 or deepseek.v3.2)")
        chosen_region = (region or base.ai_bedrock_region or os.environ.get("AWS_REGION")
                         or os.environ.get("AWS_DEFAULT_REGION") or "").strip()
        if not chosen_region and not replay:  # a replay makes no call, so it needs no region
            raise ValueError("--provider bedrock needs a region: give --region or set AWS_REGION")
        if (price_input is None) != (price_output is None):
            raise ValueError("give both --price-input and --price-output, or neither")
        if price_input is not None and price_output is not None:
            set_explicit_price("bedrock_converse", model, input_per_m=price_input, output_per_m=price_output)
        updates.update({"ai_provider": "bedrock_converse", "ai_model": model.strip(),
                        "ai_bedrock_region": chosen_region or None})
    else:
        if region is not None or price_input is not None or price_output is not None:
            raise ValueError("--region, --price-input and --price-output apply to --provider bedrock only")
        key = key.strip() or (os.environ.get("ANTHROPIC_API_KEY") or "").strip()
        if key:
            updates["anthropic_api_key"] = SecretStr(key)
        updates["ai_provider"] = "anthropic"
        if model:
            updates["ai_model"] = model.strip()
    settings = base.model_copy(update=updates)
    try:
        worst = worst_case_call_usd(settings)
    except Exception:
        if not replay:
            raise
        worst = 0.0  # a replay makes no call: an unpriced model is not a problem
    return settings.model_copy(update={"ai_monthly_cap_usd": max(0.0, max_usd - worst)}), worst


def plan_text(settings: Settings, worst_call_usd: float, max_usd: float, documents: int,
              first_line: str | None = None) -> str:
    """What the user sees before the key prompt and the first call: the ceiling, the price basis and the worst case of
    one call. The real spend depends on the documents' length (most are one or two short parts); the cap is the only
    hard number."""

    from backend.app.adapters.llm.pricing import price_for, prices_for_provider

    price = price_for(settings.ai_provider, settings.ai_model, prompt_tokens=settings.ai_part_tokens)
    top_in = max(p.input for p in prices_for_provider(settings.ai_provider)) if settings.ai_provider != "bedrock_converse" else price.input
    top_out = max(p.output for p in prices_for_provider(settings.ai_provider)) if settings.ai_provider != "bedrock_converse" else price.output
    first = first_line or (f"Sustentra's AI will read {documents} keyed documents in parts of up to "
                           f"{settings.ai_part_tokens:,} tokens.")
    basis = f"{settings.ai_model} on Amazon Bedrock" if settings.ai_provider == "bedrock_converse" else "the configured model"
    return (f"{first}\n"
            f"  Price basis: ${price.input}/M input, ${price.output}/M output tokens ({basis}); a worst-case "
            f"call is priced as {'a first attempt plus a JSON repair call' if settings.ai_provider == 'bedrock_converse' else 'a declined attempt plus a full reply at the dearest fallback rate'} (${top_in}/M in, "
            f"${top_out}/M out), retries included.\n"
            f"  Hard cap: ${max_usd:.2f}. One call can cost at most ${worst_call_usd:.4f}, so a call that could pass the "
            f"cap is refused before it is made (at least {int(max_usd / worst_call_usd) if worst_call_usd else 0} calls fit).\n"
            "  A call that times out, drops or comes back unpriced is counted at that worst case; a call the service refuses "
            "before any work (a rate limit, a rejected key) is counted at 0. Both the amount counted against the cap and the "
            "priced cost of the replies received are printed at the end; Ctrl-C stops the run (calls already made are paid).")


# --- the report -----------------------------------------------------------------------------------------------------

def pct(x: float | None) -> str:
    return "-" if x is None else f"{x:.1%}"


def short(value: str) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= VALUE_CHARS else text[: VALUE_CHARS - 1] + "…"


def _table(title: str, groups: dict[str, Tally], with_ai: bool) -> list[str]:
    if with_ai:
        head = ("| " + title + " | cells | rules P | rules R | AI P | AI R | agree % | agree | disagree | AI only (right) "
                "| rule only (right) | both missed | rules wrong | AI wrong |")
        sep = "|---|" + "---|" * 13
    else:
        head = f"| {title} | cells | rules P | rules R | match | wrong | missed |"
        sep = "|---|" + "---|" * 6
    lines = [head, sep]
    total = Tally()
    for name, t in [*((n, g) for n, g in groups.items() if g.cells), ("**all**", total)]:
        if name != "**all**":
            total.merge(t)
        if with_ai:
            b, c = t.buckets, t.correct
            lines.append(f"| {name} | {t.cells} | {pct(precision(t.rules))} | {pct(recall(t.rules))} | {pct(precision(t.ai))} "
                         f"| {pct(recall(t.ai))} | {pct(t.agreement)} | {b[AGREE]} | {b[DISAGREE]} | {b[AI_ONLY]} ({c[AI_ONLY]}) "
                         f"| {b[RULE_ONLY]} ({c[RULE_ONLY]}) | {b[BOTH_MISSED]} | {t.rules[WRONG]} | {t.ai[WRONG]} |")
        else:
            lines.append(f"| {name} | {t.cells} | {pct(precision(t.rules))} | {pct(recall(t.rules))} | {t.rules[MATCH]} "
                         f"| {t.rules[WRONG]} | {t.rules[MISSED]} |")
    return lines


def _cost(docs: list[dict[str, Any]]) -> dict[str, Any]:
    return {"calls": sum(d["calls"] for d in docs), "parts": sum(d["parts"] for d in docs),
            "input_tokens": sum(d["input_tokens"] for d in docs), "output_tokens": sum(d["output_tokens"] for d in docs),
            "usd": sum(d["cost_microusd"] for d in docs) / MICRO, "unpriced": sum(d.get("unpriced", 0) for d in docs),
            "read_in_part": [d["filename"] for d in docs if d.get("not_read")]}


def _cost_line(c: dict[str, Any]) -> str:
    lower = " (lower bound: " + str(c["unpriced"]) + " calls unpriced)" if c["unpriced"] else ""
    return (f"AI cost ${c['usd']:.4f}{lower}: {c['calls']} calls, {c['parts']} parts, {c['input_tokens']:,} input and "
            f"{c['output_tokens']:,} output tokens. Read in part: {len(c['read_in_part'])}"
            + (f" ({', '.join(c['read_in_part'])})" if c["read_in_part"] else "") + ".")


def render_summary(runs: list[SetRun], mode: str, meta: dict[str, str]) -> str:
    with_ai = mode != "dry-run"
    unread = sum(1 for r in runs for d in r.docs if d.get("not_read") == NOT_READ_REJECTED)
    lines = ["# AI-T1: Sustentra's AI (read in parts) vs the rule extractors", ""]
    if unread:
        total = sum(len(r.docs) for r in runs)
        lines += [f"**The run stopped early because the service rejected the key: {unread} of {total} keyed documents "
                  "were not read by Sustentra's AI. They are left out of every comparison below (cells, agreement, "
                  "rules and AI precision and recall), so both readers cover the same documents.**", ""]
    lines += [
             f"Mode: **{mode}**. " + " ".join(f"{k}: {v}." for k, v in meta.items()), "",
             ("Textract (OCR) is on for this run: scans and photos are read as in the app, and both readers see the same "
              "OCR text; a page OCR could not read leaves its document under Read in part."
              if "OCR" in meta else
              "Textract (OCR) is off, as in the accuracy harness: a scan or photo halts `ocr_required` and neither "
              "reader sees its text (those cells count as misses for both)."), ""]
    if with_ai:
        lines += ["AI values are given the extractor's document type and records (record splitting and row selection "
                  "come from the extractor). Same key, scorer and tolerances for both readers. Document recognition and "
                  "non-evidence rejection are the extractor's in both readings: counted for the rules, not compared.", "",
                  "Buckets per key cell: **agree** both gave a value and it is the same; **disagree** both gave values "
                  "that differ; **AI only** / **rule only** only that reader gave a value (in brackets: how many were "
                  "right); **both missed** neither gave one. agree % = agree / (agree + disagree). P = precision "
                  "(match / given), R = recall (match / scored).", ""]
    else:
        lines += ["Dry run: the rule extractors only (no AI, no key, no cost). AI columns appear on a real run.", ""]
    every = [p for r in runs for p in r.pairs]
    lines += ["## Overall", ""] + _table("set", {r.name: tally_by(r.pairs, lambda o: "all")["all"] for r in runs if r.pairs},
                                          with_ai)
    if with_ai:
        lines += ["", _cost_line(_cost([d for r in runs for d in r.docs]))]
    type_of = {(r.name, f): t for r in runs for f, t in r.types.items()}
    lines += ["", "## By document type (all sets)", ""]
    lines += _table("document type", tally_by(every, lambda o: type_of.get((o.set_name, o.filename), "(not read)")), with_ai)
    lines += ["", "## By field family (all sets)", ""] + _table("family", tally_by(every, lambda o: o.family), with_ai)
    for r in runs:
        t = tally_by(r.pairs, lambda o: "all").get("all", Tally())
        lines += ["", f"## {r.name}", "",
                  f"{_read_count(r.docs)}; {r.keyed_not_found} keyed documents not in the folder. "
                  f"Key cells not scored: {dict(t.not_scored) or 'none'}."]
        if with_ai:
            lines += ["", _cost_line(_cost(r.docs))]
        types = r.types
        lines += ["", "By document type:", ""] + _table("document type", tally_by(r.pairs, lambda o: types.get(o.filename, "(not read)")), with_ai)
        lines += ["", "By document:", ""] + _table("document", tally_by(r.pairs, lambda o: o.filename), with_ai)
        lines += ["", f"Unmapped key labels (no field family): {r.unmapped_labels or 'none'}.",
                  f"Rule values with no key cell: {r.rules_values_no_key}."]
        if with_ai:
            lines += [f"AI values with no key cell: {r.ai_values_no_key}. AI fields no key family reads: "
                      f"{r.unmapped_ai_fields or 'none'}."]
    return "\n".join(lines) + "\n"


FIELD_COLUMNS = ("set", "document", "document_type", "key_document_type", "family", "field_label", "record", "expected",
                 "rules_value", "rules_status", "rules_silent", "ai_value", "ai_status", "bucket", "reason")


def field_rows(runs: list[SetRun]) -> Iterable[dict[str, Any]]:
    for r in runs:
        for rules, ai in r.pairs:
            yield {"set": r.name, "document": rules.filename, "document_type": r.types.get(rules.filename, ""),
                   "key_document_type": r.key_types.get(rules.filename, ""), "family": rules.family,
                   "field_label": short(rules.label), "record": "" if rules.record is None else rules.record,
                   "expected": short(rules.expected), "rules_value": short(rules.actual), "rules_status": rules.status,
                   "rules_silent": "yes" if rules.silent else "", "ai_value": short(ai.actual) if ai else "",
                   "ai_status": ai.status if ai else "", "bucket": bucket(rules, ai), "reason": rules.reason}


DOC_COLUMNS = ("set", "document", "document_type", "cells", "rules_match", "rules_wrong", "rules_missed", "ai_match",
               "ai_wrong", "ai_missed", *BUCKETS, "calls", "parts", "input_tokens", "output_tokens", "usd", "read_in_part")


def document_rows(runs: list[SetRun]) -> Iterable[dict[str, Any]]:
    for r in runs:
        groups = tally_by(r.pairs, lambda o: o.filename)
        for d in r.docs:
            t = groups.get(d["filename"], Tally())
            yield {"set": r.name, "document": d["filename"], "document_type": r.types.get(d["filename"], ""),
                   "cells": t.cells, "rules_match": t.rules[MATCH], "rules_wrong": t.rules[WRONG],
                   "rules_missed": t.rules[MISSED], "ai_match": t.ai[MATCH], "ai_wrong": t.ai[WRONG],
                   "ai_missed": t.ai[MISSED], **{b: t.buckets[b] for b in BUCKETS}, "calls": d["calls"],
                   "parts": d["parts"], "input_tokens": d["input_tokens"], "output_tokens": d["output_tokens"],
                   "usd": f"{d['cost_microusd'] / MICRO:.6f}", "read_in_part": "yes" if d.get("not_read") else ""}


def write_csv(path: Path, columns: tuple[str, ...], rows: Iterable[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


# --- main -----------------------------------------------------------------------------------------------------------

def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="ai_t1_run.py", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--set", dest="sets", nargs=3, action="append", required=True,
                        metavar=("NAME", "DOCS_DIR", "KEY_CSV"), help="a test set (repeatable); read in place, never copied")
    parser.add_argument("--out", type=Path, default=None,
                        help="results folder (default ~/.cache/sustentra-ai-t1/<timestamp>; never inside the repo)")
    parser.add_argument("--dry-run", action="store_true", help="rule extractors only: no AI, no key, no cost")
    parser.add_argument("--max-usd", type=float, default=DEFAULT_MAX_USD,
                        help=f"stop the AI before the run's cost could pass this (default {DEFAULT_MAX_USD:g})")
    parser.add_argument("--provider", choices=PROVIDERS, default="anthropic",
                        help="who serves the AI: anthropic (default, the app's configured model) or bedrock (the Converse "
                             "API, for comparing other models: needs --model; AWS credential chain, never a key)")
    parser.add_argument("--model", metavar="ID", default=None,
                        help="the model id (bedrock: for example us.xai.grok-4.6 or deepseek.v3.2; anthropic: default "
                             "is the app's AI_MODEL)")
    parser.add_argument("--region", default=None,
                        help="AWS region for --provider bedrock (default: AI_BEDROCK_REGION, else AWS_REGION)")
    parser.add_argument("--price-input", metavar="USD_PER_M", default=None,
                        help="--provider bedrock: input price per million tokens, for a model with no table price")
    parser.add_argument("--price-output", metavar="USD_PER_M", default=None,
                        help="--provider bedrock: output price per million tokens, for a model with no table price")
    parser.add_argument("--ocr", action="store_true",
                        help="read scans and photos through Textract as the app does (default off: they halt ocr_required). "
                             "AWS credential chain; --region sets the Textract region too")
    parser.add_argument("--max-ocr-usd", type=float, default=DEFAULT_MAX_OCR_USD, metavar="USD",
                        help=f"Textract budget; a page that could pass it is not read (default {DEFAULT_MAX_OCR_USD:g})")
    parser.add_argument("--ocr-cache", type=Path, default=DEFAULT_CACHE, metavar="DIR",
                        help="OCR output per file hash, reused on a rerun (private; never inside the repo; default "
                             "~/.cache/sustentra-ai-t1-ocr)")
    replies = parser.add_mutually_exclusive_group()
    replies.add_argument("--save-replies", type=Path, metavar="DIR",
                         help="also save the AI's replies to DIR (they quote document text: keep DIR private)")
    replies.add_argument("--replay", type=Path, metavar="DIR",
                         help="answer from replies saved with --save-replies: no key, no network, no cost")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    from backend.tools.accuracy.ai_replay import RecordingClaude, ReplayClaude
    from backend.tools.accuracy.cli import refuse_inside_repo

    sets = [(name, Path(d).expanduser(), Path(k).expanduser()) for name, d, k in args.sets]
    for name, docs, key in sets:
        if not docs.is_dir() or not key.is_file():
            print(f"{name}: {docs} is not a folder or {key} is not a file", file=sys.stderr)
            return 2
        refuse_inside_repo(docs, f"the {name} documents folder")
        refuse_inside_repo(key, f"the {name} answer key")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    slug = re.sub(r"[^A-Za-z0-9.\-]+", "-", f"{args.provider}-{args.model or ''}").strip("-") if args.provider != "anthropic" else ""
    out: Path = (args.out or Path.home() / ".cache" / "sustentra-ai-t1" / (f"{stamp}-{slug}" if slug else stamp)).expanduser()
    refuse_inside_repo(out, "the output folder")
    for directory in (args.save_replies, args.replay):
        if directory is not None:
            refuse_inside_repo(directory, "the AI reply folder")
    if args.max_usd <= 0:
        print("--max-usd must be above 0", file=sys.stderr)
        return 2
    if not (math.isfinite(args.max_ocr_usd) and args.max_ocr_usd > 0):
        print("--max-ocr-usd must be a number above 0", file=sys.stderr)
        return 2
    if args.region is not None and args.provider == "anthropic" and not args.ocr:
        print("note: --region applies to --provider bedrock or --ocr only; ignored", file=sys.stderr)
    ocr: OcrSetup | None = None
    if args.ocr:
        cache_dir = args.ocr_cache.expanduser()
        refuse_inside_repo(cache_dir, "the OCR cache folder")
        region = (args.region or os.environ.get("TEXTRACT_REGION") or os.environ.get("AWS_REGION")
                  or os.environ.get("AWS_DEFAULT_REGION") or "").strip() or None
        ocr = OcrSetup(cache_dir, args.max_ocr_usd, region)
    logging.basicConfig(level=logging.WARNING)
    for handler in logging.getLogger().handlers:
        handler.addFilter(UserWording())

    meta: dict[str, str] = {"run": stamp}
    guard: BudgetGuard | None = None
    replay: ReplayClaude | None = None
    real_client: LlmClient | None = None
    if args.dry_run:
        mode = "dry-run"
        read = rules_reader(ocr) if ocr else rules_reader()
    else:
        try:
            ai_args: dict[str, Any] = {"provider": args.provider, "model": args.model, "region": args.region if args.provider == "bedrock" else None,
                                       "price_input": args.price_input, "price_output": args.price_output,
                                       "replay": args.replay is not None}
            settings, worst = ai_settings(args.max_usd, **ai_args)
        except Exception as exc:  # e.g. UnknownModelError: a model with no price is refused
            print(user_wording(str(exc)), file=sys.stderr)
            return 2
        if args.replay is None:
            too_small = cap_too_small(args.max_usd, worst)
            if too_small:
                print(too_small, file=sys.stderr)
                return 2
            from backend.tools.accuracy.keys import read_key
            keyed = sum(len({c.filename for c in read_key(k, n)} & {p.name for p in d.iterdir() if p.is_file()})
                        for n, d, k in sets)
            print(plan_text(settings, worst, args.max_usd, keyed), file=sys.stderr, flush=True)
            if args.provider == "anthropic":
                settings, worst = ai_settings(args.max_usd, obtain_key(), **ai_args)
        client: LlmClient
        if args.replay is not None:
            if not args.replay.is_dir():
                print(f"{args.replay} is not a folder of saved replies", file=sys.stderr)
                return 2
            replay = ReplayClaude(args.replay, model=settings.ai_model, provider=settings.ai_provider)
            client, mode = replay, "ai-replay"
        else:
            from backend.app.adapters.llm.factory import get_llm
            try:
                real = get_llm(settings)
            except Exception as exc:  # no AWS credentials or region, a model with no price
                print(user_wording(str(exc)), file=sys.stderr)
                return 2
            if real is None:
                print("no client for Sustentra's AI could be built (no key in this process)", file=sys.stderr)
                return 2
            real_client = real
            guard = BudgetGuard(real, args.max_usd, worst)
            client = RecordingClaude(guard, args.save_replies) if args.save_replies is not None else guard
            mode = "ai"
        meta.update({"provider": PROVIDER_LABELS[settings.ai_provider], "model": settings.ai_model})
        if settings.ai_provider == "bedrock_converse":
            meta["region"] = str(settings.ai_bedrock_region)
        if settings.ai_provider != "bedrock_converse":  # Converse ignores the effort setting
            meta["effort"] = settings.ai_effort
        meta.update({"part tokens": str(settings.ai_part_tokens), "budget": f"${args.max_usd:.2f}",
                     "worst case per call": f"${worst:.4f}"})
        read = ai_reader(client, settings, ocr=ocr) if ocr else ai_reader(client, settings)

    rules_read: Callable[[Path], dict[str, Any]] | None = None

    def unread(path: Path) -> dict[str, Any]:
        nonlocal rules_read
        if rules_read is None:
            rules_read = rules_reader(ocr) if ocr else rules_reader()
        return unread_document(path, rules_read)

    runs: list[SetRun] = []
    rejected = False
    for name, docs, key in sets:
        one = run_set(name, docs, key, read, with_ai=not args.dry_run, unread=None if args.dry_run else unread,
                      stopped=rejected)
        rejected = rejected or one.rejected
        runs.append(one)
    if rejected:
        not_read = sum(1 for r in runs for d in r.docs if d.get("not_read") == NOT_READ_REJECTED)
        meta["stopped"] = f"the key was rejected (401); {not_read} documents were not read"
    if ocr:  # a run without --ocr writes the same summary as before
        meta["OCR"] = ocr.summary()
    modes = getattr(real_client, "modes", None) if real_client is not None else None
    if modes:
        meta["structured output mode (calls)"] = ", ".join(f"{k} {v}" for k, v in sorted(modes.items()))
    if guard is not None:
        meta["counted against the cap"] = f"${guard.spent_micro / MICRO:.4f}"
        meta["priced cost of replies received"] = f"${guard.priced_micro / MICRO:.4f}"
        if guard.refused:
            meta["calls refused by the budget"] = str(guard.refused)
        if guard.failed:
            meta["calls that failed (network, auth, rate limit)"] = str(guard.failed)

    out.mkdir(parents=True, exist_ok=True)
    summary = render_summary(runs, mode, meta)
    (out / "summary.md").write_text(summary, encoding="utf-8")
    write_csv(out / "fields.csv", FIELD_COLUMNS, field_rows(runs))
    write_csv(out / "documents.csv", DOC_COLUMNS, document_rows(runs))
    overall = tally_by([p for r in runs for p in r.pairs], lambda o: "all").get("all", Tally())
    print(f"\nAI-T1 {mode}: {overall.cells} scored cells; rules P {pct(precision(overall.rules))} "
          f"R {pct(recall(overall.rules))}" + ("" if args.dry_run else
          f"; AI P {pct(precision(overall.ai))} R {pct(recall(overall.ai))}; agree {pct(overall.agreement)}"))
    for r in runs:
        t = tally_by(r.pairs, lambda o: "all").get("all", Tally())
        print(f"  {r.name}: {len(r.docs)} docs, {t.cells} cells, rules match {t.rules[MATCH]} wrong {t.rules[WRONG]} "
              f"missed {t.rules[MISSED]}" + ("" if args.dry_run else
              f"; AI match {t.ai[MATCH]} wrong {t.ai[WRONG]} missed {t.ai[MISSED]}; agree {t.buckets[AGREE]} "
              f"disagree {t.buckets[DISAGREE]} ai_only {t.buckets[AI_ONLY]} rule_only {t.buckets[RULE_ONLY]} "
              f"both_missed {t.buckets[BOTH_MISSED]}"))
    if guard is not None:
        print(f"  counted against the cap: ${guard.spent_micro / MICRO:.4f} of ${args.max_usd:.2f}")
        print(f"  priced cost of replies received: ${guard.priced_micro / MICRO:.4f}")
        print(f"  calls refused by the budget {guard.refused}, calls failed {guard.failed}")
    if ocr:
        print(f"  OCR (Textract, apart from the AI cost): {ocr.summary()}")
    if modes:
        print(f"  structured output mode (calls): {meta['structured output mode (calls)']}")
    print(f"Results: {out}")
    if rejected:
        print(f"\n{KEY_REJECTED}", file=sys.stderr)
        return 2
    if replay is not None and replay.misses:
        print(f"{len(replay.misses)} AI request(s) had no saved reply: those reads are incomplete", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
