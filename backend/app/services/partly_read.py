"""Documents Sustentra's AI read only in part block bulk accept, export and sign-off until a person resolves them (C-1).

A document is *partly read* when its latest pipeline run carries a "read in part" warning: pages or parts of it were
not read (a page cap, the monthly spend limit, a rejected key, the 200-line cut, the time budget, a workbook past its
size limit, scans OCR did not read). That is the one definition: ``READ_IN_PART`` (``document_parts.read_in_part``, which
every AI read and the workbook cut word their ending with) plus the parser's own ``pages_unread`` and
``scan_cap_reached``. A read that is still going (``ai_reading``) is not an ending and is not partly read.

Resolved, for the read that stopped (its pipeline run id), by any of:

* the document is read again in full (the new latest run has no such warning, so it is no longer partly read);
* a person marks it "reviewed as is" (``partialAccepted`` on the document's decision, bound to that run: a later
  re-read that stops again needs its own decision);
* the document is set aside (withdrawn, a duplicate, replaced): it feeds nothing.

Values accepted one by one count as they always did. Only the bulk path, the totals' ``incomplete`` mark, the export and
the sign-off look at this. Pure: nothing is read or written here.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

from backend.app.services import category_lock
from backend.app.services.document_parts import READ_IN_PART, read_in_part
from backend.app.services.halt_text import plain_note
from backend.app.services.pdf_scan_pages import SCAN_CAP_REACHED, SCAN_UNCHECKED

CODE = "partly_read_documents"  # the 409 ``detail``
EVENT = "document_partial_accepted"
DECISION_KEY = "partialAccepted"  # on the document's saved decision (kind ``document``)
MAX_NOTE = 1000

# A run's warnings that say part of the document was not read. ``ai_pages_skipped`` and ``ai_time_budget`` are the
# words runs saved before the "Read in part" sentence used.
# ``scan_limit_unchecked``: a scan the OCR was not called for because the monthly limit could not be checked ("Not read ...
# It will be retried"). Its pages were not read, so it is partly read until the retry reads them (a PDF also gets
# ``pages_unread`` for the same pages).
# ``ai_first_held:`` (services/ai_first_extraction.HELD): the AI-first read and the rule reader contradict on facility,
# fuel or kind; the document is held the same way until a person resolves it.
PREFIXES = (f"{READ_IN_PART}:", "pages_unread:", f"{SCAN_CAP_REACHED}:", f"{SCAN_UNCHECKED}:", "ai_pages_skipped:",
            "ai_time_budget:", "ai_first_held:")
# Runs saved before C-1 word two endings without the "Read in part" code: the 200-line cut ("ai_extraction: Some lines of
# a long record were not shown ...") and the AI value reads' limit-before-the-first-call ("ai_cap_reached: ... so the values
# were not read by Sustentra's AI"). Matched on their text; the bare ``ai_cap_reached:`` prefix is type routing's, never matched.
_OLD_WORDS = re.compile(r"^ai_extraction: Some lines of a long record were not shown|^ai_cap_reached: .*so the values were not read")
NOT_ADDED_KEY = "split_pages_not_added"  # on a document split off a file: the pages of that file not added as documents
NOT_ADDED_REASON = "the file held more documents than are added as parts"


def reasons_of(run: Mapping[str, Any] | None, document: Mapping[str, Any] | None = None) -> list[str]:
    """The plain sentences (code removed) for what the document's latest run did not read; empty when it was read
    whole. ``document``: a part split off a file whose pages past the part limit were not added as documents says so on
    its own record (``split_pages_not_added``). A stored run that does not look as expected is not partly read; this
    never raises."""

    if not isinstance(run, Mapping):
        return []
    warnings = run.get("warnings")
    warnings = list(warnings) if isinstance(warnings, list) else []
    if isinstance(document, Mapping) and document.get(NOT_ADDED_KEY):
        warnings.append(read_in_part(str(document[NOT_ADDED_KEY]), NOT_ADDED_REASON))
    out: list[str] = []
    for warning in warnings:
        text = str(warning)
        if not (text.startswith(PREFIXES) or _OLD_WORDS.search(text)):
            continue
        plain = plain_note(text)
        sentence = plain.split(": ", 1)[1] if ": " in plain else plain
        if sentence not in out:
            out.append(sentence)
    return out


def is_partly_read(run: Mapping[str, Any] | None, document: Mapping[str, Any] | None = None) -> bool:
    return bool(reasons_of(run, document))


def resolution_of(run: Mapping[str, Any] | None, decision: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """The "reviewed as is" a person recorded for THIS read (the run's id), else None."""

    if not isinstance(run, Mapping) or not isinstance(decision, Mapping):
        return None
    found = decision.get(DECISION_KEY)
    if not isinstance(found, dict) or not found.get("pipeline_run_id"):
        return None
    if str(found["pipeline_run_id"]) != str(run.get("pipeline_run_id") or ""):
        return None
    return {k: found.get(k) for k in ("by", "at", "note")}


def fields_of(run: Mapping[str, Any] | None, decision: Mapping[str, Any] | None = None,
              document: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """The fields a document row carries: ``partly_read`` (its latest read stopped in it), ``partly_read_reason``
    (what was not read), ``partly_read_resolved`` (null, or who/when/note of the "reviewed as is")."""

    reasons = reasons_of(run, document)
    return {"partly_read": bool(reasons), "partly_read_reason": reasons,
            "partly_read_resolved": resolution_of(run, decision) if reasons else None}


def blocks(run: Mapping[str, Any] | None, decision: Mapping[str, Any] | None,
           document: Mapping[str, Any] | None = None) -> bool:
    """Whether the document is partly read and nobody has resolved it (set aside is judged by the caller)."""

    return is_partly_read(run, document) and resolution_of(run, decision) is None


def unresolved(documents: Iterable[Mapping[str, Any]], runs: Mapping[str, Mapping[str, Any]],
               decisions: Mapping[str, Mapping[str, Any]], set_aside: Mapping[str, str] | None = None
               ) -> list[dict[str, Any]]:
    """Every document of the engagement that is partly read and not resolved, for the 409: ``{document_id, file_name,
    reason}``, sorted by file name. ``set_aside``: document id -> why a decision leaves it out (never listed). A file
    split into parts (a document another one names as its parent) is not listed: its parts are read, not it."""

    docs = [d for d in documents if isinstance(d, Mapping)]
    parents = {str(d["parent_document_id"]) for d in docs if d.get("parent_document_id")}
    out: list[dict[str, Any]] = []
    for document in docs:
        document_id = str(document.get("document_id"))
        if document_id in parents or document_id in (set_aside or {}):
            continue
        run = runs.get(document_id)
        if blocks(run, decisions.get(document_id), document):
            out.append({"document_id": document_id, "file_name": document.get("file_name"),
                        "reason": "; ".join(reasons_of(run, document))})
    return sorted(out, key=lambda d: (str(d["file_name"] or "").lower(), d["document_id"]))


def read_fields(run: Mapping[str, Any] | None, document: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """``partly_read`` and ``partly_read_reason`` for a list that has no decisions at hand (the documents list and a
    document's own answer); the Evidence tree rows add who resolved it."""

    reasons = reasons_of(run, document)
    return {"partly_read": bool(reasons), "partly_read_reason": reasons}


# --- the totals: which figures hold accepted values of a partly read document ---------------------------------------
INCOMPLETE = "incomplete"
NAMES = "incomplete_documents"


def _mark(target: dict[str, Any], names: Iterable[str]) -> None:
    found = sorted({n for n in names if n}, key=str.lower)
    if found:
        target[INCOMPLETE] = True
        target[NAMES] = found


def _names_for(categories: Iterable[str], by_category: Mapping[str, list[str]]) -> list[str]:
    return [n for c in categories for n in by_category.get(c, ())]


def _total_categories(key: str) -> list[str]:
    """The emission categories a comparison or total adds up (a data point's own, else by the key's prefix)."""

    own = category_lock.POINT_CATEGORY.get(key)
    if own is not None:
        return [own]
    for prefix, parts in category_lock._TOTAL_PARTS:
        if key.startswith(prefix):
            return list(parts)
    return []


def annotate(response: dict[str, Any], documents: list[dict[str, Any]], by_category: Mapping[str, list[str]],
             by_line: Mapping[str, list[str]], by_reported: Mapping[str, list[str]] | None = None) -> None:
    """Mark a recalculation (in place), additively: ``partly_read_documents`` (every unresolved partly read document,
    always present) and, on each calculation line, category source, rollup node, scope total, comparison and final output
    that holds accepted values of such a document, ``incomplete: true`` with ``incomplete_documents`` (their file names).
    ``by_category`` / ``by_line``: the file names of those documents by emission category and by calculation line key
    (only records that are in a total). ``by_reported``: by comparison key, the partly read summary documents whose
    reported figure the comparison uses.
    No number, status or order changes."""

    response["partly_read_documents"] = documents
    reported = by_reported or {}
    if not by_category and not reported:
        return
    for name in ("calculation_lines", "calculation_unplaced"):
        for line in response.get(name) or []:
            if isinstance(line, dict) and by_line.get(str(line.get("key"))):
                _mark(line, by_line[str(line.get("key"))])
    rollup = response.get("rollup") or {}
    for key, source in (rollup.get("categories") or {}).items():
        category = category_lock.SOURCE_CATEGORY.get(key)
        if isinstance(source, dict) and category is not None and category in by_category:
            _mark(source, by_category[category])
    nodes = rollup.get("nodes") or {}
    memo: dict[str, tuple[frozenset[str], frozenset[str]]] = {}
    for key, node in nodes.items():
        primary, extra = category_lock._node_deps(nodes, key, memo)
        if isinstance(node, dict):
            _mark(node, _names_for(sorted(primary | extra), by_category))
    for key, part in (response.get("scope_totals") or {}).items():
        if isinstance(part, dict):
            _mark(part, _names_for(_total_categories(
                "scope2_market" if key == "scope2_market" else key.replace("_location", "")), by_category))
    for item in response.get("comparisons") or []:
        if isinstance(item, dict):
            _mark(item, [*_names_for(_total_categories(str(item.get("key"))), by_category),
                         *reported.get(str(item.get("key")), ())])
    for item in rollup.get("final_outputs") or []:
        if not isinstance(item, dict):
            continue
        node = nodes.get(str(item.get("node")))
        names = list(reported.get(str(item.get("key")), ()))
        if isinstance(node, dict) and node.get(INCOMPLETE):
            _mark(item, [*node[NAMES], *names])
        else:
            _mark(item, [*_names_for(_total_categories(str(item.get("key"))), by_category), *names])
