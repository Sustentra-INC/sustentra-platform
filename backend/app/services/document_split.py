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
   name it, when the AI read was asked for;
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


def page_types(parser_output: Mapping[str, Any], classify: Callable[[dict[str, Any]], Mapping[str, Any]],
               has_targets: Callable[[str], bool], pages: Sequence[int]) -> dict[int, tuple[str, str]]:
    """Each page the rules are confident of: ``page -> (type id, EVIDENCE or NOT_EVIDENCE)``. A page the rules cannot
    place, or a classification that fails, is left out (unsure)."""

    found: dict[int, tuple[str, str]] = {}
    for page in pages:
        try:
            result = classify(slice_pages(parser_output, page, page))
        except Exception:  # an unreadable page is an unsure page, never a failed read
            continue
        type_id = result.get("primary_canonical_type_id")
        if result.get("status") == "classified" and isinstance(type_id, str) and type_id.strip():
            type_id = type_id.strip()
            found[page] = (type_id, EVIDENCE if has_targets(type_id) else NOT_EVIDENCE)
    return found


def fill_from_ai(found: dict[int, tuple[str, str]], pages: Sequence[int],
                 ai_parts: Sequence[tuple[str, int, int, str]]) -> dict[int, tuple[str, str]]:
    """``found`` with the pages the rules were unsure of named by the AI's part verdicts (high confidence only; a part
    already verified to a type with targets). A page the rules placed is never changed. The first part naming a page
    wins."""

    filled = dict(found)
    for type_id, first, last, confidence in ai_parts:
        if confidence != "high":
            continue
        for page in pages:
            if first <= page <= last and page not in filled:
                filled[page] = (type_id, EVIDENCE)
    return filled


def segments_of(found: Mapping[int, tuple[str, str]], pages: Sequence[int], page_count: int) -> list[Segment]:
    """The pages cut into segments: neighbours of one type merged, an unsure page (and a blank one) joined to the
    segment before it, a leading unsure page joined to the first segment. Every page 1..``page_count`` is in one."""

    runs: list[list[Any]] = []  # [type, kind, first, last]
    for page in range(1, page_count + 1):
        known = found.get(page)
        if known is None:
            if runs:
                runs[-1][3] = page
            continue
        if runs and runs[-1][0] == known[0] and runs[-1][1] == known[1] and runs[-1][3] == page - 1:
            runs[-1][3] = page
        else:
            runs.append([known[0], known[1], page, page])
    if runs:
        runs[0][2] = 1  # pages before the first confident one belong to it
    return [Segment(str(t), int(a), int(b), str(k)) for t, k, a, b in runs]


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
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._ ")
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
