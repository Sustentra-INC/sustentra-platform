"""PRO-185: one utility statement that bills both natural gas and electricity.

The document keeps the type it was classified as, and gets one record (or one per meter or period) for each service, as a
document of several fuels already does: every item carries ``record_type`` and each record is placed, accepted, moved and
counted as that type. Nothing is read by a reader of its own: each service is read by its usual reader (the rules, and
Sustentra's AI where it is switched on) from a copy of the parsed file that holds that service's lines and the lines
the two share. So the other service's meter, period and figures are not there to be taken.

A document is split only when both copies give, by the rules, a billed quantity of their own in their own units, on a line
that reads as usage of that service. Anything less (an advert, a glossary, a comparison) leaves the read as it was.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from backend.app.domain import fuel_units
from backend.app.services.extraction_service import AI_MAY_READ
from backend.app.services.reviewed_evidence import ELECTRICITY, RECORD_TYPE, STATIONARY
from backend.app.services.stationary_combustion_extractor import ELECTRIC_UNITS, Row, StationaryCombustionExtractor, _norm

GAS, ELECTRIC = "gas", "electric"
SERVICE_OF = {STATIONARY: GAS, ELECTRICITY: ELECTRIC}
TYPE_OF = {service: type_id for type_id, service in SERVICE_OF.items()}

_GAS_FIGURE = re.compile(r"\d\s*(?:therms?|dekatherms?|dth|mmbtu|ccf|mcf|hcf|cubic (?:feet|foot|met\w+))\b")
_POWER_FIGURE = re.compile(r"\d\s*(?:[km]wh|kw|kilowatt[- ]hours?)\b")
_GAS_WORD = re.compile(r"\b(?:natural gas|gas|therms?|ccf|dekatherms?)\b")
_ELECTRIC_WORD = re.compile(r"\b(?:electric|electricity|electrical|[km]wh|kw|kilowatt)\b")
# A heading of one service's part of the statement: "Natural Gas Service", "Your electric use", "ELECTRIC - Meter E-10".
_HEADING = re.compile(r"^(?:your\s+|current\s+)?(?:(natural gas|gas)|(electric(?:ity|al)?))\b")
HEADING_WORDS = 9
# What ends a part: the lines the whole statement shares.
_SHARED = re.compile(r"^(?:total amount|amount due|total due|total current|total charges|account summary|payment|"
                     r"important|messages?\b|notices?\b)")
# A line that talks about energy, or about another time, and states no bill of its own.
_NOT_USAGE = re.compile(
    r"\b(?:save[ds]?|saving|could|typical|typically|average|avg|equals?|equivalent|about|approximately|budget|tips?|rebate|"
    r"switch|example|means?|measures?|a therm|one therm|a kwh|one kwh|a kilowatt|"
    r"(?:last|previous|prior) (?:month|year|bill|period)|year ago|compared?|comparison|history|"
    r"per (?:day|month|year|hour))\b")
_USAGE = re.compile(r"\b(?:used|usage|use|consumption|consumed|billed|quantity|delivered|energy|"
                    r"total (?:kwh|mwh|therms|ccf))\b")
PROSE_WORDS = 18
HEADER_REACH = 12  # how far above a table's line its header is looked for


def _squash(text: Any) -> str:
    return re.sub(r"[\s|]+", "", str(text or "")).casefold()


def _mark(text: str) -> str | None:
    """The one service a line speaks of, else None (neither, or both)."""

    gas = bool(_GAS_FIGURE.search(text) or _GAS_WORD.search(text))
    electric = bool(_POWER_FIGURE.search(text) or _ELECTRIC_WORD.search(text))
    return GAS if gas and not electric else ELECTRIC if electric and not gas else None


def _heading(text: str) -> str | None:
    found = _HEADING.match(text)
    if (found is None or len(text.split()) > HEADING_WORDS or _GAS_FIGURE.search(text) or _POWER_FIGURE.search(text)
            or (_GAS_WORD.search(text) and _ELECTRIC_WORD.search(text))):
        return None
    return GAS if found.group(1) else ELECTRIC


def services_of(rows: list[Row]) -> tuple[list[str | None], set[str]]:
    """(the service of each row, None where both share it; the services a heading opens a part for)."""

    out: list[str | None] = []
    headed: set[str] = set()
    part: str | None = None
    page: tuple[Any, Any] | None = None
    for row in rows:
        text = " ".join(_norm(row.text).split())
        if page != (row.page, row.sheet):
            page, part = (row.page, row.sheet), None
        if _SHARED.match(text):
            part = None
            out.append(None)
            continue
        opened = _heading(text)
        if opened is not None:
            part = opened
            headed.add(opened)
            out.append(opened)
            continue
        gas = bool(_GAS_FIGURE.search(text) or _GAS_WORD.search(text))
        electric = bool(_POWER_FIGURE.search(text) or _ELECTRIC_WORD.search(text))
        # a line that speaks of both is read by both; one that speaks of neither belongs to the part it is in
        out.append(None if gas and electric else GAS if gas else ELECTRIC if electric else part)
    return out, headed


def view(parser_output: dict, rows: list[Row], services: list[str | None], service: str) -> dict:
    """The parsed file without the lines of the other service."""

    # (block or page, the line's characters) -> whether each such line is dropped, in file order
    by_block: dict[tuple[Any, str], list[bool]] = {}
    by_page: dict[tuple[Any, str], list[bool]] = {}
    dropped: set[str] = set()
    kept: set[str] = set()
    entries: list[tuple[int, Any, Any, str, bool]] = []
    for row, mine in zip(rows, services):
        drop = mine is not None and mine != service
        whole = _squash("".join(c.text for c in row.cells))
        (dropped if drop else kept).add(whole)
        if row.cells and row.cells[0].box:
            entries += [(c.order, c.block_id, c.page, _squash(c.text), drop) for c in row.cells]
        elif row.cells:
            entries.append((row.cells[0].order, row.cells[0].block_id, row.page, whole, drop))
    for _order, block, page, text, drop in sorted(entries, key=lambda e: e[0]):
        by_block.setdefault((block, text), []).append(drop)
        by_page.setdefault((page, text), []).append(drop)

    def lines(text: Any, found: dict[tuple[Any, str], list[bool]], where: Any) -> str:
        keep = []
        for line in str(text or "").splitlines():
            marks = found.get((where, _squash(line)))
            if not (marks and marks.pop(0)):
                keep.append(line)
        return "\n".join(keep)

    out = dict(parser_output)
    blocks = []
    for block in parser_output.get("text_blocks") or []:
        if isinstance(block, dict):
            text = lines(block.get("text"), by_block, block.get("block_id"))
            if text.strip():
                blocks.append({**block, "text": text})
    out["text_blocks"] = blocks
    out["pages"] = [{**p, "text": lines(p.get("text"), by_page, p.get("page_number"))} if isinstance(p, dict) else p
                    for p in parser_output.get("pages") or []]
    gone = dropped - kept
    out["tables"] = [
        {**t, "rows": [r for r in t.get("rows") or []
                       if not isinstance(r, list) or _squash("".join(str(c) for c in r if c is not None)) not in gone]}
        if isinstance(t, dict) else t for t in parser_output.get("tables") or []]
    out["key_value_pairs"] = [
        p for p in parser_output.get("key_value_pairs") or []
        if not isinstance(p, dict) or _squash(f"{p.get('key') or ''}{p.get('value') or ''}") not in gone]
    return out


def _fits(service: str, unit: Any) -> bool:
    canonical = fuel_units.canonical_unit(str(unit)) if unit else None
    return canonical is not None and (canonical in ELECTRIC_UNITS) == (service == ELECTRIC)


def _records(items: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    groups: dict[Any, list[dict[str, Any]]] = {}
    for item in items:
        groups.setdefault(item.get("record_index"), []).append(item)
    return [groups[k] for k in sorted(groups, key=lambda k: -1 if k is None else k)]


def _quantity(record: list[dict[str, Any]]) -> dict[str, Any] | None:
    return next((i for i in record if i.get("field_name") == "activity_quantity"
                 and i.get("normalized_value") is not None), None)


def _reads_as_usage(service: str, item: dict[str, Any], rows: list[Row], headed: set[str]) -> bool:
    """Whether the line the quantity was read on states this service's usage on this statement."""

    snippet = _squash((item.get("source_reference") or {}).get("text_snippet"))
    whole = [_squash("".join(c.text for c in row.cells)) for row in rows]
    at = next((n for n, text in enumerate(whole) if snippet and snippet in text), None)
    if at is None:  # a table's line is quoted with its header in front
        at = next((n for n, text in enumerate(whole) if len(text) > 3 and snippet.endswith(text)), None)
    if at is None:
        return False
    text = " ".join(_norm(rows[at].text).split())
    if _NOT_USAGE.search(text) or len(text.split()) > PROSE_WORDS:
        return False
    header = next((" ".join(_norm(r.text).split()) for r in reversed(rows[max(at - HEADER_REACH, 0):at])
                   if len(r.cells) > 1 and not re.search(r"\d", r.text)), "")
    if not (_USAGE.search(text) or _USAGE.search(header)):
        return False
    return service in headed or _mark(text) == service


@dataclass
class Combined:
    primary: str  # the canonical type the document was classified as
    other: str
    views: dict[str, dict]  # canonical type -> the parsed file as that service's reader sees it


def find(parser_output: dict, canonical_type_id: str | None,
         extract: Callable[[dict, str], dict]) -> Combined | None:
    """The two copies of a statement that bills both services, or None when the document is read as it is.
    ``extract``: (parsed file, canonical type) -> the rules' extraction result."""

    if canonical_type_id not in SERVICE_OF:
        return None
    rows = StationaryCombustionExtractor()._rows(parser_output)
    services, headed = services_of(rows)
    if not (GAS in services and ELECTRIC in services):
        return None
    views: dict[str, dict] = {}
    for service, type_id in TYPE_OF.items():
        seen = view(parser_output, rows, services, service)
        result = extract(seen, type_id)
        if result.get("halt_reason"):
            return None
        records = _records(result.get("items") or [])
        quantities = [q for r in records if (q := _quantity(r)) is not None]
        mine = StationaryCombustionExtractor()._rows(seen)
        if not quantities or not all(_fits(service, q.get("unit")) and _reads_as_usage(service, q, mine, headed)
                                     for q in quantities):
            return None
        if service == GAS and any(i.get("field_name") == "fuel_type" and i.get("normalized_value") not in
                                  (None, "natural_gas") for i in result.get("items") or []):
            return None
        views[type_id] = seen
    other = ELECTRICITY if canonical_type_id == STATIONARY else STATIONARY
    return Combined(canonical_type_id, other, views)


def _numbered(items: list[dict[str, Any]], type_id: str, first: int) -> tuple[list[dict[str, Any]], int]:
    """``items`` with their records numbered from ``first`` and marked with their type, and the next free number. A
    record of the other service than the file's type is keyed by its service, so no decision on one service's record is
    ever taken for the other's."""

    out: list[dict[str, Any]] = []
    number = first
    for record in _records(items):
        index = record[0].get("record_index")
        values = {i.get("field_name"): i.get("normalized_value") for i in record}
        key = next((str(i["record_key"]) for i in record if i.get("record_key")), None)
        if key:
            rest = re.sub(r"^r\d+:?", "", key)
        else:
            start, end = values.get("service_period_start"), values.get("service_period_end")
            parts = [str(values.get("meter_number") or "").replace(" ", "_"),
                     f"{start or ''}..{end or ''}" if start or end else ""]
            rest = ":".join(p for p in parts if p)
        if type_id != STATIONARY:
            rest = ":".join(p for p in (SERVICE_OF[type_id], rest) if p)
        new_key = f"r{number}:{rest}" if rest else f"r{number}"
        for item in record:
            candidate = re.sub(r"(::r\d+)?((?:::ai\d+)?)$", lambda m: f"::r{number}{m.group(2)}",
                               str(item.get("candidate_id")), count=1)
            changed = {**item, "record_index": number, "record_key": new_key, "candidate_id": candidate,
                       RECORD_TYPE: type_id}
            if isinstance(item.get("source_reference"), dict):
                changed["source_reference"] = {**item["source_reference"], "record_key": new_key}
            display = str(item.get("display_label") or "")
            changed["display_label"] = re.sub(rf"\brecord {index}\b", f"record {number}", display) if index else display
            out.append(changed)
        number += 1
    return out, number


def _placed(item: dict[str, Any]) -> dict[str, Any]:
    """A quantity Sustentra's AI cannot point to on its service's lines (it may be the other service's) does not
    replace the rules' figure: the rules' value and place stand, still flagged."""

    other = item.get("ai_alternative")
    if (item.get("field_name") != "activity_quantity" or not other or other.get("read_by") != "rules"
            or "ai_quote_not_found" not in (item.get("validation_flags") or [])):
        return item
    kept = {k: v for k, v in item.items() if k != "ai_alternative"}
    kept.update(normalized_value=other.get("value"), unit=other.get("unit"), raw_value=str(other.get("value")),
                source_reference={**other["source_reference"], "record_key": item.get("record_key")},
                validation_flags=[f for f in item["validation_flags"] if f != "ai_quote_not_found"])
    return kept


def merge(combined: Combined, primary: dict, other: dict) -> dict:
    """The two services' results as one document's. An item of one service in the other's units is not kept: a kWh is
    never on a gas record, nor a therm on an electricity one."""

    items: list[dict[str, Any]] = []
    first = 1
    for type_id, result in ((combined.primary, primary), (combined.other, other)):
        own = [_placed(i) for i in result.get("items") or []]
        wrong = {i.get("record_index") for i in own
                 if i.get("field_name") == "activity_quantity" and i.get("unit")
                 and fuel_units.canonical_unit(str(i["unit"])) is not None
                 and not _fits(SERVICE_OF[type_id], i.get("unit"))}
        numbered, first = _numbered([i for i in own if i.get("record_index") not in wrong], type_id, first)
        items += numbered
    notes = list(dict.fromkeys([*(primary.get("notes") or []), *(other.get("notes") or [])]))
    out = {k: v for k, v in primary.items() if k != AI_MAY_READ}
    out.update(items=items, candidate_count=len(items), record_count=first - 1)
    if notes:
        out["notes"] = notes
    return out
