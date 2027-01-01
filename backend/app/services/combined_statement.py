"""PRO-185: one utility statement that bills both natural gas and electricity.

The document keeps the type it was classified as, and gets one record (or one per meter or period) for each service, as a
document of several fuels already does: every item carries ``record_type`` and each record is placed, accepted, moved and
counted as that type. Nothing is read by a reader of its own: each service is read by its usual reader (the rules, and
Sustentra's AI where it is switched on) from a copy of the parsed file that holds that service's lines and the lines
the two share. So the other service's meter, period and figures are not there to be taken.

A document is split only on proof that both services are billed on it: for each, by the rules, a billed quantity of its
own in its own units on a line that reads as its usage, and its own meter number or service period, printed in its own
part (or on a line naming it) or on its row of a table. A usage line and a charge are not enough, and a kWh figure alone
never makes a record; energy in kWh inside a gas part is the gas's, unless its line says electric. A meter or period
whose service cannot be told is left off both records: neither is given the other's. When in doubt nothing is split and
the document is read as it is.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from backend.app.domain import fuel_units
from backend.app.services.extraction_service import AI_MAY_READ
from backend.app.services.reviewed_evidence import ELECTRICITY, RECORD_TYPE, STATIONARY, to_number
from backend.app.services.statement_segments import SPLIT_NOTE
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
# The word for the service itself: a kWh is not one, a gas bill states its energy in it too.
_NAMED = {GAS: re.compile(r"\b(?:natural gas|gas)\b"), ELECTRIC: re.compile(r"\belectric(?:ity|al)?\b")}
# A specimen of a bill carries a meter and dates of its own, and is not one.
_SAMPLE = re.compile(r"\b(?:samples?|examples?|specimen)\b")
SAMPLE_HEADING_REACH = 3  # a service's heading this soon after a sample's is the sample's own
# What ends a part: the lines the whole statement shares.
_SHARED = re.compile(r"^(?:total amount|amount due|total due|total current|total charges|account summary|payment|"
                     r"important|messages?\b|notices?\b)")
# A line of emissions: its energy figure is no usage.
_EMISSIONS = re.compile(r"\b(?:carbon|co2e?|tonnes?)\b")
# A part of another utility: its lines are neither service's.
_OTHER = re.compile(r"^(?:your\s+)?(?:water|sewer|wastewater|storm ?water|steam|chilled water|irrigation|trash|refuse)\b")
# A heading whose part states no bill: a history, an explanation, a comparison.
_NOT_BILLED = re.compile(r"\b(?:prior|previous|last|history|compar\w+|footprint|glossary|terms|rates?|tips?|about)\b")
_GAS_NAMED = re.compile(r"\b(?:natural gas|gas|therms?|dekatherms?|dth)\b")
_METER = re.compile(r"\bmeter\b\W*(?:(?:number|no|id)\b)?\W*(?=[a-z-]*\d)[a-z0-9-]{3,}")
_METER_ID = re.compile(r"\b(?:[a-z]{1,5}-?\d{2,}|\d{4,})\b")
_METER_COLUMN = re.compile(r"^meter(?:\s*(?:#|no\.?|number|id))?$")
_PERIOD = re.compile(r"\b(?:(?:billing|service|bill) (?:period|dates?)|service from)\b|^(?:period|from)\b")
_DATE = re.compile(r"\b(?:\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}|\d{4}-\d{2}-\d{2}|"
                   r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.? \d{1,2})\b")
_DATE_COLUMN = re.compile(r"\b(?:from|start|period|service dates?)\b")
# The lines that say where and when a service was, and on which meter: what can stand above a heading.
_PLACED_BY_LINE = {
    "address": re.compile(r"^(?:service |site |premises? )?(?:address|location)\b|^(?:site|premises?)\b"),
    "period": re.compile(r"^(?:billing|service|bill) (?:period|dates?)\b|^period\b|^service from\b|^from\b"),
    "meter": re.compile(r"^meter\b"),
}
# Lines a later page repeats from the first: the statement's, not a part's.
_PAGE_HEADER = re.compile(r"^(?:account\b|statement\b|bill date\b|invoice\b|customer\b|page \d)")
# A line that talks about energy, or about another time, and states no bill of its own.
_NOT_USAGE = re.compile(
    r"\b(?:save[ds]?|saving|could|typical|typically|average|avg|equals?|equivalent|about|approximately|budget|tips?|rebate|"
    r"switch|example|means?|measures?|equiv\w*|a therm|one therm|a kwh|one kwh|a kilowatt|"
    r"(?:last|previous|prior) (?:month|year|bill|period)|year ago|compared?|comparison|history|"
    r"per (?:day|month|year|hour))\b")
_USAGE = re.compile(r"\b(?:used|usage|use|consumption|consumed|billed|quantity|delivered|energy|"
                    r"total (?:kwh|mwh|therms|ccf))\b")
PROSE_WORDS = 18
HEADER_REACH = 12  # how far above a table's line its header is looked for


def _squash(text: Any) -> str:
    return re.sub(r"[\s|,\"]+", "", str(text or "")).casefold()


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


OTHER = "neither"  # dropped from both copies: another utility's line, or one that cannot be placed for certain


def _text(row: Row) -> str:
    return " ".join(_norm(row.text).split())


def _kind(text: str) -> str | None:
    return next((kind for kind, pattern in _PLACED_BY_LINE.items() if pattern.search(text)), None)


def _says(text: str) -> tuple[bool, bool]:
    return (bool(_GAS_FIGURE.search(text) or _GAS_WORD.search(text)),
            bool(_POWER_FIGURE.search(text) or _ELECTRIC_WORD.search(text)))


def services_of(rows: list[Row]) -> tuple[list[str | None], set[int], list[str | None]]:
    """(the service of each row: gas, electric, None where both share it or ``OTHER``; the rows of a part that states no
    bill; the part each row stands in). A part opens at a service's heading and runs, over page breaks, to the next heading
    or the statement's totals."""

    texts = [_text(row) for row in rows]
    out: list[str | None] = []
    unbilled: set[int] = set()
    stands_in: list[str | None] = []
    sample: int | None = None  # the row a sample opened at
    parts: list[tuple[int, str]] = []  # (the heading's row, its service)
    segment: list[int] = []  # the rows of a part carried onto a later page
    part: str | None = None
    billed = True
    page: tuple[Any, Any] | None = None
    first_page: set[str] = set()
    footer = False

    def close() -> None:
        # a later page that speaks only of the other service is that service's; one that speaks of both is nobody's
        if segment:
            carried = out[segment[0] - 1] if segment[0] else None
            spoken = {s for i in segment for s, said in zip((GAS, ELECTRIC), _says(texts[i])) if said}
            if carried in (GAS, ELECTRIC) and spoken and spoken != {carried}:
                for i in segment:
                    gas, electric = _says(texts[i])
                    if not gas and not electric and out[i] == carried:
                        out[i] = OTHER if carried in spoken else next(iter(spoken))
        segment.clear()

    for i, (row, text) in enumerate(zip(rows, texts)):
        carried_over = False
        if page != (row.page, row.sheet):
            if page is not None:
                close()
                carried_over = part is not None
            page = (row.page, row.sheet)
        if page == (rows[0].page, rows[0].sheet) and not parts:
            first_page.add(text)
        gas, electric = _says(text)
        opened = _heading(text)
        if _SHARED.match(text):
            close()
            part, billed, footer, sample = None, True, True, None
            out.append(None)
        elif _SAMPLE.search(text) and len(text.split()) <= HEADING_WORDS and not (
                _GAS_FIGURE.search(text) or _POWER_FIGURE.search(text)):
            close()
            part, billed, footer, sample = None, True, False, i
            out.append(OTHER)
        elif sample is not None and (opened is None or i - sample <= SAMPLE_HEADING_REACH):
            out.append(OTHER)
        elif _SAMPLE.search(text):
            out.append(OTHER)
        elif opened is not None:
            close()
            part, billed, footer, sample = opened, not _NOT_BILLED.search(text), False, None
            parts.append((i, opened))
            out.append(opened)
        elif _EMISSIONS.search(text):
            out.append(OTHER)
        elif _OTHER.match(text):
            close()
            part = OTHER if len(text.split()) <= HEADING_WORDS else part
            out.append(OTHER)
        elif segment and (text in first_page or _PAGE_HEADER.match(text)):
            out.append(None)
        else:
            if part == OTHER:  # volumes there are water's: only a line that names its service is one of theirs
                gas = bool(_GAS_NAMED.search(text))
            if carried_over and part in (GAS, ELECTRIC) and not _PAGE_HEADER.match(text) and text not in first_page:
                segment.append(i)
            elif segment:
                segment.append(i)
            if part == GAS and electric and not _NAMED[ELECTRIC].search(text):  # the gas's energy, restated
                gas, electric = True, False
            if gas and electric:
                out.append(None)
            elif gas or electric:
                out.append(GAS if gas else ELECTRIC)
            elif footer and _kind(text) in ("meter", "period"):
                out.append(OTHER)
            else:
                out.append(part)
        stands_in.append(part)
        if not billed or out[i] == OTHER:
            unbilled.add(i)
    close()
    doubtful = _doubtful(texts, out, stands_in)
    above = _above_headings(texts, out, parts)
    _untold(texts, out, stands_in, doubtful - above)
    return out, unbilled, stands_in


def _doubtful(texts: list[str], out: list[str | None], stands_in: list[str | None]) -> set[int]:
    """The rows of a part that may be the other service's, under a heading that was not recognised: from the last line
    of the part's own service before a line of the other, to the part's end."""

    found: set[int] = set()
    own_at = 0
    doubt = False
    for i, (mine, part) in enumerate(zip(out, stands_in)):
        if i == 0 or part != stands_in[i - 1] or _heading(texts[i]):
            own_at, doubt = i, False
        if part not in (GAS, ELECTRIC) or mine == OTHER:
            continue
        gas, electric = _says(texts[i])
        if part == GAS and not _NAMED[ELECTRIC].search(texts[i]):
            electric = False
        if electric if part == GAS else gas:
            if not doubt:
                found.update(range(own_at + 1, i))
            doubt = True
        elif gas or electric:
            own_at = i
        if doubt:
            found.add(i)
    return found


def _untold(texts: list[str], out: list[str | None], stands_in: list[str | None], doubtful: set[int]) -> None:
    """A meter or period whose service cannot be told goes to neither record. One period outside both parts is both's,
    when neither has its own."""

    for i in doubtful:
        carried = out[i] in (GAS, ELECTRIC) and out[i] != stands_in[i]  # a later page's, by what that page says
        if _kind(texts[i]) in ("meter", "period") and not any(_says(texts[i])) and not carried:
            out[i] = OTHER
    own_period = any(mine in (GAS, ELECTRIC) and _PERIOD.search(text) for text, mine in zip(texts, out))
    for i, (text, mine) in enumerate(zip(texts, out)):
        kind = _kind(text)
        if mine is None and stands_in[i] is None and (kind == "meter" or (kind == "period" and own_period)):
            out[i] = OTHER


def _above_headings(texts: list[str], out: list[str | None], parts: list[tuple[int, str]]) -> set[int]:
    """An address, period or meter printed above a service's heading is that service's, unless the heading's own part
    says its own. A period or meter is only when the other service has one too; else it is nobody's. Returns the rows
    given to a service here."""

    above: list[list[int]] = []
    for at, _service in parts:
        run: list[int] = []
        j = at - 1
        while j >= 0 and _kind(texts[j]) and not any(_says(texts[j])):
            run.append(j)
            j -= 1
        above.append(run)
    taken = {j for run in above for j in run}
    own: list[set[str]] = []
    for n, (at, _service) in enumerate(parts):
        end = parts[n + 1][0] if n + 1 < len(parts) else len(texts)
        found: set[str] = set()
        for j in range(at + 1, end):
            if _SHARED.match(texts[j]) or _OTHER.match(texts[j]):
                break
            if j not in taken and (kind := _kind(texts[j])):
                found.add(kind)
        own.append(found)
    given: set[int] = set()
    for n, ((_at, service), run) in enumerate(zip(parts, above)):
        for j in run:
            kind = _kind(texts[j])
            if kind in own[n]:
                continue
            # above the first heading a line may be the whole statement's: it is this part's when another part has its own
            if (n and kind == "address") or any(kind in own[m] or any(_kind(texts[k]) == kind for k in above[m])
                                                for m in range(len(parts)) if m != n and parts[m][1] != service):
                out[j] = service
                given.add(j)
            elif n and kind != "address":
                out[j] = OTHER
    return given


def view(parser_output: dict, rows: list[Row], services: list[str | None], service: str) -> dict:
    """The parsed file without the lines that are not this service's, by lines and, in a sheet or a table, by rows."""

    # (block or page, the line's characters) -> whether each such line is dropped, in file order
    by_block: dict[tuple[Any, str], list[bool]] = {}
    by_page: dict[tuple[Any, str], list[bool]] = {}
    dropped: set[str] = set()
    kept: set[str] = set()
    dropped_blocks: set[Any] = set()
    kept_blocks: set[Any] = set()
    sheet_rows: set[tuple[Any, Any]] = set()
    entries: list[tuple[int, Any, Any, str, bool]] = []
    for row, mine in zip(rows, services):
        drop = mine is not None and mine != service
        whole = _squash("".join(c.text for c in row.cells))
        (dropped if drop else kept).add(whole)
        (dropped_blocks if drop else kept_blocks).update(c.block_id for c in row.cells if c.block_id)
        if drop and row.sheet is not None:
            sheet_rows.add((row.sheet, row.sheet_row))
        if row.cells and row.cells[0].box:
            entries += [(c.order, c.block_id, c.page, _squash(c.text), drop) for c in row.cells]
        elif row.cells:
            entries.append((row.cells[0].order, row.cells[0].block_id, row.page, whole, drop))
    for _order, block, page, text, drop in sorted(entries, key=lambda e: e[0]):
        by_block.setdefault((block, text), []).append(drop)
        by_page.setdefault((page, text), []).append(drop)
    gone_blocks = dropped_blocks - kept_blocks  # a cell or a row of its own: taken whole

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
        if isinstance(block, dict) and block.get("block_id") not in gone_blocks:
            text = lines(block.get("text"), by_block, block.get("block_id"))
            if text.strip():
                blocks.append({**block, "text": text})
    out["text_blocks"] = blocks
    out["pages"] = [{**p, "text": lines(p.get("text"), by_page, p.get("page_number"))} if isinstance(p, dict) else p
                    for p in parser_output.get("pages") or []]
    gone = dropped - kept

    def row_gone(table: dict, number: int, row: Any) -> bool:
        if table.get("sheet_name") is not None and (table.get("sheet_name"), number) in sheet_rows:
            return True
        return isinstance(row, list) and _squash("".join(str(c) for c in row if c is not None)) in gone

    # a dropped row stays in its place, empty: the rows below keep their numbers
    out["tables"] = [
        {**t, "rows": [[None] * len(r) if row_gone(t, n, r) and isinstance(r, list) else r
                       for n, r in enumerate(t.get("rows") or [], start=1)]}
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


def _quantity_row(item: dict[str, Any], rows: list[Row], billed: set[int]) -> int | None:
    """The billed row the quantity was read on."""

    snippet = _squash((item.get("source_reference") or {}).get("text_snippet"))
    if not snippet:
        return None
    whole = [_squash("".join(c.text for c in row.cells)) for row in rows]
    for matches in (lambda text: snippet in text,
                    lambda text: len(text) > 3 and snippet.endswith(text)):  # a table's line, its header in front
        found = next((n for n in sorted(billed) if matches(whole[n])), None)
        if found is not None:
            return found
    return next((n for n in sorted(billed) if any(_squash(c.text) == snippet for c in rows[n].cells)), None)


def _header_row(rows: list[Row], at: int) -> Row | None:
    return next((r for r in reversed(rows[max(at - HEADER_REACH, 0):at])
                 if len(r.cells) > 1 and not re.search(r"\d", r.text)), None)


def _header(rows: list[Row], at: int) -> str:
    row = _header_row(rows, at)
    return _text(row) if row else ""


def _header_cells(rows: list[Row], at: int) -> list[str]:
    row = _header_row(rows, at)
    return [" ".join(_norm(c.text).split()) for c in row.cells] if row else []


def _reads_as_usage(item: dict[str, Any], rows: list[Row], billed: set[int]) -> bool:
    """Whether the quantity was read on a line of this service that states its usage on this statement."""

    at = _quantity_row(item, rows, billed)
    if at is None:
        return False
    text = _text(rows[at])
    if _NOT_USAGE.search(text) or len(text.split()) > PROSE_WORDS:
        return False
    return bool(_USAGE.search(text) or _USAGE.search(_header(rows, at)))


def _is_billed(service: str, rows: list[Row], billed: set[int], own: set[int], quantity_rows: set[int]) -> bool:
    """Whether the service has its own meter number or service period. ``own``: the billed rows that name the service or
    stand in its part. The line a quantity was read on shows neither, except as a row of a table."""

    if service == GAS and not any(_GAS_NAMED.search(_text(rows[n])) for n in billed):
        return False  # volumes alone can be water's
    for n in own:
        text = _text(rows[n])
        if n not in quantity_rows and (_METER.search(text) or (_PERIOD.search(text) and _DATE.search(text))):
            return True
        if len(rows[n].cells) > 1:
            above = _header_cells(rows, n)
            if any(_METER_COLUMN.match(c) for c in above) and _METER_ID.search(text):
                return True
            if any(_DATE_COLUMN.search(c) for c in above) and _DATE.search(text):
                return True
    return False


@dataclass
class Combined:
    primary: str  # the canonical type the document was classified as
    other: str
    views: dict[str, dict]  # canonical type -> the parsed file as that service's reader sees it
    notes: list[str]  # of the read of the whole file, still true of it


def find(parser_output: dict, canonical_type_id: str | None,
         extract: Callable[[dict, str], dict]) -> Combined | None:
    """The two copies of a statement that bills both services, or None when the document is read as it is.
    ``extract``: (parsed file, canonical type) -> the rules' extraction result."""

    if canonical_type_id not in SERVICE_OF:
        return None
    reader = StationaryCombustionExtractor()
    rows = reader._rows(parser_output)
    services, unbilled, stands_in = services_of(rows)
    if not (GAS in services and ELECTRIC in services):
        return None
    views: dict[str, dict] = {}
    meters: dict[str, set[str]] = {}
    for service, type_id in TYPE_OF.items():
        billed = {n for n, mine in enumerate(services) if mine == service and n not in unbilled}
        meters[service] = {m.group(0).split()[-1] for n in billed if (m := _METER.search(_text(rows[n])))}
        seen = view(parser_output, rows, services, service)
        result = extract(seen, type_id)
        if result.get("halt_reason"):
            return None
        records = _records(result.get("items") or [])
        quantities = [q for r in records if (q := _quantity(r)) is not None]
        if not quantities or not all(_fits(service, q.get("unit")) and _reads_as_usage(q, rows, billed)
                                     for q in quantities):
            return None
        # not a line given to the service by its unit alone: a kWh does not say electricity
        own = {n for n in billed if stands_in[n] == service or _NAMED[service].search(text := _text(rows[n]))
               or not any(_says(text))}
        quantity_rows = {n for q in quantities if (n := _quantity_row(q, rows, billed)) is not None}
        if service == ELECTRIC and not quantity_rows <= own:
            return None  # a kWh line that nothing calls electricity's
        if service == GAS and any(i.get("field_name") == "fuel_type" and i.get("normalized_value") not in
                                  (None, "natural_gas") for i in result.get("items") or []):
            return None
        if not _is_billed(service, rows, billed, own, quantity_rows):
            return None
        views[type_id] = seen
    other = ELECTRICITY if canonical_type_id == STATIONARY else STATIONARY
    notes: list[str] = []
    if any(len(found) > 1 for found in meters.values()):  # several meters of one service: today's warnings stand
        notes = [n for n in extract(parser_output, canonical_type_id).get("notes") or [] if str(n) == SPLIT_NOTE]
    return Combined(canonical_type_id, other, views, notes)


def _numbered(items: list[dict[str, Any]], type_id: str, first: int,
              second: bool) -> tuple[list[dict[str, Any]], int]:
    """``items`` with their records numbered from ``first`` and marked with their type, and the next free number. A
    record of the ``second`` service (not the file's type) is keyed by its service, so no decision on one service's record
    is ever taken for the other's; the file's own records keep the keys their earlier decisions know them by."""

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
        if second:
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


def _other_dimension(service: str, item: dict[str, Any]) -> bool:
    """Whether the quantity is, or was converted from, the other service's units: a kWh answered for the gas, a therm for
    the electricity."""

    unit = item.get("unit")
    if unit and fuel_units.canonical_unit(str(unit)) is not None and not _fits(service, unit):
        return True
    value, raw = to_number(item.get("normalized_value")), to_number(item.get("raw_value"))
    if not value or not raw or "unit_converted" not in (item.get("validation_flags") or []):
        return False
    factors = (0.003412142, 3.412142) if service == GAS else (0.029307107, 0.29307107)
    return any(abs(value / raw - f) <= f * 1e-4 for f in factors)


def _placed(service: str, item: dict[str, Any]) -> dict[str, Any]:
    """A quantity Sustentra's AI gave in the other service's units, or cannot point to on its service's lines, does not
    replace the rules' figure: the rules' value and place stand, still flagged."""

    rules = item.get("ai_alternative")
    if item.get("field_name") != "activity_quantity" or not rules or rules.get("read_by") != "rules" \
            or not (_other_dimension(service, item)
                    or "ai_quote_not_found" in (item.get("validation_flags") or [])):
        return item
    kept = {k: v for k, v in item.items() if k != "ai_alternative"}
    kept.update(normalized_value=rules.get("value"), unit=rules.get("unit"), raw_value=str(rules.get("value")),
                source_reference={**rules["source_reference"], "record_key": item.get("record_key")},
                validation_flags=[f for f in item["validation_flags"]
                                  if f not in ("ai_quote_not_found", "unit_converted")])
    return kept


def merge(combined: Combined, primary: dict, other: dict) -> dict:
    """The two services' results as one document's. An item of one service in the other's units is not kept: a kWh is
    never on a gas record, nor a therm on an electricity one."""

    items: list[dict[str, Any]] = []
    first = 1
    for type_id, result in ((combined.primary, primary), (combined.other, other)):
        service = SERVICE_OF[type_id]
        own = [_placed(service, i) for i in result.get("items") or []]
        wrong = {i.get("record_index") for i in own
                 if i.get("field_name") == "activity_quantity" and _other_dimension(service, i)}
        numbered, first = _numbered([i for i in own if i.get("record_index") not in wrong], type_id, first,
                                    type_id == combined.other)
        items += numbered
    notes = list(dict.fromkeys([*(primary.get("notes") or []), *(other.get("notes") or []), *combined.notes]))
    out = {k: v for k, v in primary.items() if k != AI_MAY_READ}
    out.update(items=items, candidate_count=len(items), record_count=first - 1)
    if notes:
        out["notes"] = notes
    return out
