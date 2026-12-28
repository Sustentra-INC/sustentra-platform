"""One PDF that holds several document types is split into child documents (DB-10).

A client often scans an electricity bill, a gas bill and a refrigerant invoice into one PDF. Today the file gets one
type and the other documents are lost or misread. With ``S1_SPLIT_MIXED_PDFS`` on, each part becomes its own document
(``parent_document_id``, ``parent_pages``), classified and read like any upload, and the parent's read stops with the
halt ``split_into_documents`` so it counts nothing: the children count, never the parent and the children both.

This module is the pure part: finding the segments from page text, wording the parent's message and naming the child
files. Nothing here reads a file or a store. How segments are found:

1. each page of text is classified on its own by the rules; a page counts when the rules are confident of one type
   (status ``classified``) and that type has extraction targets;
2. neighbouring pages of the same type are merged into one segment; a page with no confident type joins the segment
   before it (a page before the first confident one joins the first segment);
3. where the rules are unsure of a page, the AI's part verdicts (high confidence, quote verified, type with targets)
   name it, only on the page the quote is on and one page either side, when the AI read was asked for;
4. a page the rules are confident of but whose type has no extraction targets (a letter, a contract) is "not
   evidence": it is named in the parent's message and is not made a child;
5. the file is split only when its segments name two or more different types. A bundle of one type (twelve gas
   statements) is never split: it is one document with several records.

At most ``MAX_CHILDREN`` children are made per file; the message says which pages were left. A file over
``MAX_SPLIT_PAGES`` pages is not split.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from backend.app.services.local_storage_service import name_characters

HALT_SPLIT = "split_into_documents"
MAX_CHILDREN = 50
MAX_SPLIT_PAGES = 400
MIN_PAGES = 2
EVIDENCE, NOT_EVIDENCE = "evidence", "not_evidence"

_PAGES_SUFFIX = re.compile(r"[ _]*\(?pages?[ _][0-9]+(?:-[0-9]+)?\)?[_ ]*$", re.IGNORECASE)


@dataclass(frozen=True)
class Segment:
    """Pages ``first`` to ``last`` (1-based, inclusive) of the file, read as ``type_id``."""

    type_id: str
    first: int
    last: int
    kind: str = EVIDENCE

    @property
    def pages(self) -> dict[str, int]:
        return {"from": self.first, "to": self.last}


@dataclass(frozen=True)
class SplitPlan:
    """The children to make (``children``), the parts that are not evidence (``other``) and the evidence segments
    left out by the limit (``left_out``)."""

    page_count: int
    children: tuple[Segment, ...]
    other: tuple[Segment, ...] = ()
    left_out: tuple[Segment, ...] = ()


def page_numbers(parser_output: Mapping[str, Any]) -> list[int]:
    """The pages that have text, ascending."""

    found: set[int] = set()
    for page in parser_output.get("pages") or []:
        if isinstance(page, Mapping) and isinstance(page.get("page_number"), int) and str(page.get("text") or "").strip():
            found.add(int(page["page_number"]))
    return sorted(found)


def slice_pages(parser_output: Mapping[str, Any], first: int, last: int) -> dict[str, Any]:
    """The parser output of pages ``first``..``last`` only (what the classifier reads of them)."""

    def inside(item: Any) -> bool:
        number = item.get("page_number") if isinstance(item, Mapping) else None
        return isinstance(number, int) and first <= number <= last

    out = {k: v for k, v in parser_output.items()
           if k not in ("pages", "text_blocks", "tables", "key_value_pairs", "source_references")}
    for key in ("pages", "text_blocks", "tables", "key_value_pairs", "source_references"):
        out[key] = [i for i in parser_output.get(key) or [] if inside(i)]
    return out


@dataclass(frozen=True)
class PageType:
    """The type of a page and whether its placing is clear (the classifier's confidence is high and well ahead of the
    runner-up, or Sustentra's AI named the type with a verified quote on this very page)."""

    type_id: str
    kind: str
    clear: bool = True


CLEAR_CONFIDENCE = 0.8
CLEAR_MARGIN = 0.2


def _clear(result: Mapping[str, Any], type_id: str) -> bool:
    confidence = result.get("confidence")
    if not isinstance(confidence, (int, float)):
        return False
    rivals = [float(c["confidence"]) for c in result.get("candidate_matches") or []
              if isinstance(c, Mapping) and c.get("canonical_type_id") != type_id
              and isinstance(c.get("confidence"), (int, float))]
    return confidence >= CLEAR_CONFIDENCE and confidence - max(rivals, default=0.0) >= CLEAR_MARGIN


def page_types(parser_output: Mapping[str, Any], classify: Callable[[dict[str, Any]], Mapping[str, Any]],
               has_targets: Callable[[str], bool], pages: Sequence[int]) -> dict[int, PageType]:
    """Each page the rules are confident of. A page the rules cannot place, or a classification that fails, is left
    out (unsure)."""

    found: dict[int, PageType] = {}
    for page in pages:
        try:
            result = classify(slice_pages(parser_output, page, page))
        except Exception:  # an unreadable page is an unsure page, never a failed read
            continue
        type_id = result.get("primary_canonical_type_id")
        if result.get("status") == "classified" and isinstance(type_id, str) and type_id.strip():
            type_id = type_id.strip()
            found[page] = PageType(type_id, EVIDENCE if has_targets(type_id) else NOT_EVIDENCE, _clear(result, type_id))
    return found


def fill_from_ai(found: dict[int, PageType], pages: Sequence[int],
                 ai_parts: Sequence[Sequence[Any]]) -> dict[int, PageType]:
    """``found`` with the pages the rules were unsure of named by the AI's part verdicts: high confidence only, a type
    with fields, and only the page the verified quote is on and the page either side of it (a part covers several
    pages and may hold more than one document). A page the rules placed is never changed. The first verdict naming a
    page wins; only the quote's own page counts as clear."""

    filled = dict(found)
    for verdict in ai_parts:
        type_id, first, last, confidence, quote_page = verdict[0], verdict[1], verdict[2], verdict[3], verdict[4]
        if confidence != "high" or not isinstance(quote_page, int):
            continue
        for page in pages:
            if first <= page <= last and abs(page - quote_page) <= 1 and page not in filled:
                filled[page] = PageType(str(type_id), EVIDENCE, clear=page == quote_page)
    return filled


class _Run:
    """Pages ``first``..``last`` of one type: evidence or not evidence."""

    def __init__(self, type_id: str, kind: str, first: int, last: int, clear: bool) -> None:
        self.type_id, self.kind, self.first, self.last, self.clear = type_id, kind, first, last, clear

    @property
    def length(self) -> int:
        return self.last - self.first + 1


def _evidence(runs: list[_Run]) -> list[_Run]:
    return sorted((r for r in runs if r.kind == EVIDENCE), key=lambda r: r.first)


def _absorb(runs: list[_Run], keep: _Run, gone: _Run) -> None:
    """``gone`` is read as part of ``keep``: its pages, and the pages between, join ``keep``."""

    keep.first, keep.last = min(keep.first, gone.first), max(keep.last, gone.last)
    runs.remove(gone)
    runs[:] = [r for r in runs if r.kind == EVIDENCE or not (keep.first <= r.first and r.last <= keep.last)]


def segments_of(found: Mapping[int, PageType], pages: Sequence[int], page_count: int,
                confirmed: Sequence[tuple[int, str]] = ()) -> list[Segment]:
    """The pages cut into segments, guarded against noise.

    1. Neighbouring pages of one type make a run.
    2. A page with no confident type joins the evidence run before it; right after a not-evidence page it joins the next
       evidence run (or the last one before it): it is never left in a not-evidence run, so it is always read.
    3. Runs of one type with only not-evidence pages between them are one segment (a bill and its terms page).
    4. A run of under two confident pages (unsure pages it took in do not count) with the same other type on both sides is absorbed into them (one misread page).
    5. A single page at either end is its own document only when its placing is clear (``PageType.clear``) or the AI
       named that type with a verified quote on it (``confirmed``: (page, type)); otherwise it joins its neighbour.
    The result is every evidence run and the not-evidence runs left."""

    runs: list[_Run] = []
    for page in range(1, page_count + 1):
        known = found.get(page)
        if known is None:
            continue
        if runs and (runs[-1].type_id, runs[-1].kind, runs[-1].last) == (known.type_id, known.kind, page - 1):
            runs[-1].last = page
        else:
            runs.append(_Run(known.type_id, known.kind, page, page, known.clear))
    for page in range(1, page_count + 1):  # step 2
        if page in found or any(r.kind == EVIDENCE and r.first <= page <= r.last for r in runs):
            continue
        evidence = _evidence(runs)
        before = next((r for r in evidence if r.last == page - 1), None)
        after = next((r for r in evidence if r.first > page), None)
        before_any = next((r for r in evidence if r.last < page), None)
        target = before or after or (evidence[-1] if evidence and evidence[-1].last < page else before_any)
        if target is None:
            continue
        target.first, target.last = min(target.first, page), max(target.last, page)
        runs[:] = [r for r in runs if r.kind == EVIDENCE or not (target.first <= r.first and r.last <= target.last)]
    def confident(run: _Run) -> int:
        """The pages of the run the rules (or the AI) placed as its type: the unsure pages it took in do not count."""

        return sum(1 for p in range(run.first, run.last + 1)
                   if p in found and found[p].type_id == run.type_id and found[p].kind == EVIDENCE)

    changed = True
    while changed:
        changed = False
        evidence = _evidence(runs)
        for left, right in zip(evidence, evidence[1:]):  # step 3
            if left.type_id == right.type_id:
                _absorb(runs, left, right)
                changed = True
                break
        if changed:
            continue
        for i in range(1, len(evidence) - 1):  # step 4
            run = evidence[i]
            if confident(run) < 2 and evidence[i - 1].type_id == evidence[i + 1].type_id != run.type_id:
                _absorb(runs, evidence[i - 1], run)
                changed = True
                break
        if changed or len(evidence) < 2:
            continue
        for run, neighbour in ((evidence[0], evidence[1]), (evidence[-1], evidence[-2])):  # step 5
            if confident(run) < 2 and not run.clear and (run.first, run.type_id) not in confirmed:
                _absorb(runs, neighbour, run)
                changed = True
                break
    return [Segment(r.type_id, r.first, r.last, r.kind) for r in sorted(runs, key=lambda r: r.first)]


def plan(segments: Sequence[Segment], page_count: int) -> SplitPlan | None:
    """The split, or ``None`` when the file is not split: fewer than two different types among its evidence segments."""

    evidence = [s for s in segments if s.kind == EVIDENCE]
    if len({s.type_id for s in evidence}) < 2:
        return None
    return SplitPlan(page_count=page_count, children=tuple(evidence[:MAX_CHILDREN]),
                     other=tuple(s for s in segments if s.kind == NOT_EVIDENCE),
                     left_out=tuple(evidence[MAX_CHILDREN:]))


def pages_text(first: int, last: int) -> str:
    return f"page {first}" if first == last else f"pages {first}-{last}"


def child_file_name(parent_name: str, first: int, last: int) -> str:
    """``<original name>_pages_3-5.pdf`` (``_page_6.pdf`` for one page): the parent's own name without its extension and
    any earlier suffix, in the characters the file store keeps as they are (it turns spaces and brackets into ``_``)."""

    stem = re.sub(r"\.pdf$", "", str(parent_name or "document"), flags=re.IGNORECASE)
    stem = name_characters(stem).strip("._ ")
    stem = _PAGES_SUFFIX.sub("", stem).strip("._ ") or "document"
    label = f"{first}" if first == last else f"{first}-{last}"
    return f"{stem}_{'page' if first == last else 'pages'}_{label}.pdf"


def message(split: SplitPlan, names: Callable[[str], str]) -> str:
    """The parent's plain sentence: what the file held and where each part went. Type names, never type ids."""

    parts = ", ".join(f"{pages_text(s.first, s.last)} ({names(s.type_id)})" for s in split.children)
    count = len(split.children)
    text = f"This file holds {count} documents, each added on its own: {parts}."
    if split.other:
        text += " Not evidence, so not added: " + ", ".join(
            f"{pages_text(s.first, s.last)} ({names(s.type_id)})" for s in split.other) + "."
    if split.left_out:
        text += (f" Only the first {MAX_CHILDREN} documents were added; not added: "
                 + ", ".join(pages_text(s.first, s.last) for s in split.left_out) + ".")
    return text


def pdf_part_bytes(path: Any, first: int, last: int) -> bytes:
    """Pages ``first``..``last`` (1-based, inclusive) of a PDF as a PDF of their own."""

    import fitz

    with fitz.open(path) as source:
        part = fitz.open()
        try:
            part.insert_pdf(source, from_page=first - 1, to_page=last - 1)
            return bytes(part.tobytes(garbage=3, deflate=True))
        finally:
            part.close()


def children_message(children: Sequence[Mapping[str, Any]]) -> str:
    """The parent's sentence from the children that already exist (their types are not asked again)."""

    ranges = sorted((int(c["parent_pages"]["from"]), int(c["parent_pages"]["to"])) for c in children
                    if isinstance(c.get("parent_pages"), Mapping))
    parts = ", ".join(pages_text(a, b) for a, b in ranges)
    return f"This file holds {len(ranges)} documents, each added on its own: {parts}."


# --- one spreadsheet, CSV or Word table that holds two kinds of evidence ----------------------------------------------
TABLE_KEY_PREFIX = "table:"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_TABLE_PARTS = 6


@dataclass(frozen=True)
class TablePart:
    """One kind of evidence taken out of a table file: the type it is read as, the file of its own (a workbook holding
    only its columns and rows) and how many readings it holds."""

    type_id: str
    file_name: str
    content: bytes
    records: int

    @property
    def key(self) -> str:
        return table_part_key(self.type_id)


def table_part_key(type_id: str) -> str:
    """What makes a part this file's part for this type: the store refuses a second part with the same key, so a re-read
    or two reads at once never make one twice."""

    return f"{TABLE_KEY_PREFIX}{type_id}"


_TABLE_FILE = re.compile(r"\.(?:xlsx|xlsm|xls|csv|tsv|tab|txt|docx|doc)$", re.IGNORECASE)


def is_table_file(file_name: Any) -> bool:
    """Whether a file name is that of a spreadsheet, delimited text or Word file (the files a table can be cut from)."""

    return bool(_TABLE_FILE.search(str(file_name or "")))


def is_table_part(document: Mapping[str, Any]) -> bool:
    return str(document.get("parent_attachment_key") or "").startswith(TABLE_KEY_PREFIX)


def table_part_bytes(sheets: Sequence[Any]) -> bytes:
    """The workbook of a part: one sheet per table (``name``, ``rows`` of text, numbers and ``None``). Every text cell is written
    as text, never as a formula; numbers stay numbers."""

    import io

    from openpyxl import Workbook

    book = Workbook()
    book.remove(book.active)
    for sheet in sheets:
        target = book.create_sheet(sheet.name)
        for row in sheet.rows:
            target.append(list(row))
        for line in target.iter_rows():
            for cell in line:
                if isinstance(cell.value, str):
                    cell.data_type = "s"  # text stays text: a client's "=1+1" or "@x" is never a live formula
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def table_part_file_name(parent_name: str, label: str) -> str:
    """``<original name>_<what it holds>.xlsx``: the parent's own name without its extension, in the characters the file
    store keeps as they are."""

    stem = re.sub(r"\.(?:xlsx|xlsm|xls|csv|tsv|tab|txt|docx|doc)$", "", str(parent_name or "document"), flags=re.IGNORECASE)
    stem = name_characters(stem).strip("._ ") or "document"
    word = re.sub(r"[^A-Za-z0-9]+", "_", label).strip("_").lower() or "part"
    return f"{stem}_{word}.xlsx"


def table_message(parts: Sequence[TablePart], names: Callable[[str], str]) -> str:
    """The parent's plain sentence: what the file held and what each part is. Type names, never type ids."""

    listed = ", ".join(f"{names(p.type_id)} ({p.records} readings)" if p.records != 1 else f"{names(p.type_id)} (1 reading)"
                       for p in parts)
    return (f"This file holds {len(parts)} kinds of evidence, each added as a document of its own and read on its own: "
            f"{listed}.")


def table_children_message(children: Sequence[Mapping[str, Any]]) -> str:
    """The same sentence from the parts that already exist (their readings are not counted again)."""

    count = len(children)
    return f"This file holds {count} kinds of evidence, each added as a document of its own and read on its own."
