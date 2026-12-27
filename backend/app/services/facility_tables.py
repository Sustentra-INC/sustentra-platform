"""The facility tables of a workbook or CSV (PRO-121): the facilities a company's file names, which of them it lists as
out of scope, and whether the file is the company's facility list and nothing else.

Two readings of a sheet, on purpose:

* ``from_grid`` reads every facility it can find (a facility or site name beside an address, or on a sheet named as a
  facility list), whatever else the table has. Inside such a table only a plain "Total" or "Subtotal" row and a note line
  are skipped; every other row with a filled cell is a facility or is counted (``UNREAD``).
* ``_understood`` is the one strict check: a sheet where every column, every status and every line of text around the
  tables is on a short known list, with one row for each facility. Only such a sheet can leave a facility out (which
  removes its emissions), and only a file of such sheets is recognised as a facility list (which takes it out of the
  other evidence). Anything not understood leaves nobody out, and the file typed as it was.

A facility is left out by its status, by a heading that is only "Excluded sites" or the like directly above its table,
or by a sheet with such a name (its first table only). Pure functions, no AI.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any, NamedTuple

from backend.app.services import facility_identifiers as ids
from backend.app.services.company_column.grid import Cell, Grid, from_parser_output

MAX_TEXT = 200
UNREAD = {"unread": True}  # stands in the rows for one that could not be read as a facility
OUT, IN, OTHER = "out", "in", "other"  # what a status says: out of the inventory, in it, or nothing about it


def key_of(name: Any) -> str:
    return " ".join(str(name or "").split()).casefold()


def clean(value: Any) -> str:
    return " ".join(str(value or "").split())[:MAX_TEXT]


def row_of(name: str, source: Mapping[str, Any], *, address: str = "", accounts: Iterable[str] = (),
           meters: Iterable[str] = (), jv: float | None = None, excluded: bool | None = False,
           reason: str = "") -> dict[str, Any]:
    """One facility as a document names it. ``excluded`` None: this reading says nothing about it either way."""

    return {"name": name, "address": address, "accounts": list(accounts), "meters": list(meters), "jv": jv,
            "excluded": excluded, "reason": reason, "source": dict(source)}


def _label(text: str) -> str:
    """A header, title or file name as compared: "In-scope? (Y/N)" is "in scope"."""

    text = re.sub(r"\(?\b(?:y|yes|true)\s*/\s*(?:n|no|false)\b\)?", " ", key_of(text))
    return " ".join(re.sub(r"[\W_]+", " ", text).split())


# --- the short known lists of the strict check ----------------------------------------------------------------------
_SIZE_UNIT = r"(?:sq ?ft|sf|sq ?m|m2|square (?:feet|foot|footage|met(?:er|re)s?))"
_WHOLE = r"(?:the )?(?:(?:organi[sz]ational|org|ghg|inventory|reporting) )*(?:scope|boundary|inventory)"
_COLUMNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple((kind, re.compile(rf"^(?:{pattern})$")) for kind, pattern in (
    ("name", r"(?:facility|site|facility (?:or )?site)(?: name)?"),
    ("address", r"(?:(?:street|facility|site) )?address(?: line)?(?: [12])?"),
    ("place", r"city|town|state|province|state (?:or )?province|zip|zip code|postal code|postcode|city state(?: zip)?"),
    ("known", r"country|region|(?:e ?grid|grid)(?: (?:sub ?)?region)?(?: code)?|subregion"),
    ("number", r"(?:utility )?(?:account|acct|meter)(?: (?:number|no|id))?s?"),
    ("known", r"(?:percent )?(?:ownership|equity|joint venture|jv)(?: (?:share|interest|percentage|percent|pct))?"),
    ("known", r"(?:owned|leased) (?:or )?(?:owned|leased)"),
    ("known", rf"(?:gross |total )?(?:floor )?(?:size|area)(?: {_SIZE_UNIT})?|{_SIZE_UNIT}"),
    ("known", r"business unit"),
    ("notes", r"notes?|comments?|(?:exclusion )?reasons?(?: for exclusion)?"),
    ("status", r"(?:(?:(?:organi[sz]ational |inventory )?boundary|scope|inventory|inclusion|facility|site|operating|"
               r"operational) )?status|in (?:or )?out of scope|included (?:or )?excluded"),
    ("in", rf"(?:is )?(?:(?:included?|inclusion)(?: in {_WHOLE})?|(?:in|within|inside) {_WHOLE}|scope|"
           r"(?:organi[sz]ational |inventory )?boundary)"),
    ("out", rf"(?:is )?(?:excluded?(?: from {_WHOLE})?|exclusion(?: status)?|out of {_WHOLE}|outside {_WHOLE}|"
            rf"not in {_WHOLE})"),
))
_STATUS_KINDS = ("status", "in", "out")

# Reasons a company gives for leaving a facility out, alone or with a year or date ("sold in June 2024").
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
_WHEN = (rf"(?:,?\s*(?:in |on )?(?:(?:{_MONTH} (?:\d{{1,2}},? )?|\d{{1,2}} {_MONTH} )?(?:19|20)\d{{2}}|"
         r"(?:19|20)\d{2}-\d{2}(?:-\d{2})?|\d{1,2}/\d{1,2}/(?:\d{2}){1,2}))?")
_REASON = (r"(?:sold|divested|closed|not owned|leased out|no operational control|no financial control|de minimis)"
           rf"{_WHEN}")
_NOTE_REASON = re.compile(rf"^{_REASON}\.?$")
_WITH_REASON = rf"(?:\s*(?:[-–—:;,]\s*(?P<a>{_REASON})|\(\s*(?P<b>{_REASON})\s*\)))?\s*\.?$"
_SAYS_OUT = re.compile(rf"^(?:out[ -]of[ -]{_WHOLE}|excluded?(?: from {_WHOLE})?|not included(?: in {_WHOLE})?|"
                       rf"not in {_WHOLE}|outside (?:of )?{_WHOLE}){_WITH_REASON}")
_SAYS_IN = re.compile(rf"^(?:included?(?: in {_WHOLE})?|in[ -]{_WHOLE}|within {_WHOLE}|inside {_WHOLE}|not excluded)\.?$")
_SHORT_OUT, _SHORT_IN = re.compile(rf"^out{_WITH_REASON}"), re.compile(r"^in$")  # under a header about scope or boundary
_YES, _NO = re.compile(rf"^(?:yes|y|true){_WITH_REASON}"), re.compile(rf"^(?:no|n|false){_WITH_REASON}")
_OPERATING = re.compile(rf"^(?:active|inactive|open|operating|operational|in operation|closed|sold|divested|idle|vacant|"
                        rf"owned|leased|leased out|under construction){_WHEN}\.?$")

# Titles, sheet names and the lines around a table.
_LISTED = r"(?:facilit(?:y|ies)|sites?)(?:(?: and | or |/| & )(?:facilit(?:y|ies)|sites?))*"
_LEFT_OUT = r"(?:excluded|out[ -]of[ -](?:scope|boundary))"
_OUT_HEADING = re.compile(rf"^(?:{_LEFT_OUT} {_LISTED}|{_LISTED} {_LEFT_OUT})\s*:?$")  # the whole heading or sheet name
_LIST_SHEET = re.compile(r"^(?:list of )?(?:facilit(?:y|ies)|sites?)(?: (?:and sites?|list|register))?(?: list)?$")
_SHEET_NUMBER = re.compile(r"^sheet ?\d*$")
_YEAR = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")
_PLACE_WORD = re.compile(r"\b(?:facilit(?:y|ies)|sites?|locations?|buildings?|propert(?:y|ies))\b")
_TITLE_WORDS = frozenset((
    "facility facilities site sites location locations building buildings property properties list lists register table "
    "details information of the and or all our other remaining operating operational active inactive closed open current "
    "former new owned leased rented managed included excluded in out not no scope boundary inventory organizational "
    "organisational ghg reporting status company by for with joint venture ventures office offices manufacturing "
    "production distribution warehouse retail domestic international overseas year period fy").split())
_LEGAL_FORM = frozenset("inc incorporated llc ltd limited corp corporation co plc llp lp".split())
_HARMLESS_NOTE = re.compile(
    rf"^(?:(?:prepared|reviewed|approved|updated|last updated|compiled) (?:by|on)\b.{{0,60}}|source: company records|"
    rf"(?:as of|date:?) (?:{_MONTH} )?(?:\d{{1,2}},? )?(?:19|20)\d{{2}}|page \d+(?: of \d+)?)\.?$")
_ABOUT_STATUS = re.compile(r"\bstatus|\bscope\b|\bboundary\b|\bexclu|\binclu|\blegend\b|=")
_LEGEND_SHEET = re.compile(r"\b(?:legend|key|notes?|read ?me|definitions?|glossary|instructions?|codes?)\b")
# A register of something else by site. Its columns are usually unknown too; this is for one whose columns are not.
_OTHER_SUBJECT = re.compile(
    r"\b(?:contacts?|customers?|suppliers?|vendors?|haul\w*|carriers?|trucks?|vehicles?|fleet|tanks?|hvac|cooling|"
    r"refrigerants?|leaks?|spills?|incidents?|certificates?|recs?|visits?|inspections?|audits?|surveys?|samples?|sampling|"
    r"trackers?|requests?|projects?|leases?|employees?|training|insurance|bills?|invoices?|statements?|usage|consumption|"
    r"readings?|meters?|accounts?|deliver(?:y|ies)|fuels?|energy|electric\w*|gas|water|waste|steam|heating|boilers?|"
    r"generators?|equipment|assets?|sources?|factors?|permits?|scopes? \d|activit(?:y|ies))\b")

# --- what the wide reading needs ------------------------------------------------------------------------------------
_WIDE: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("name", re.compile(r"^(?:facility or site|facility/site|facility|site|building)(?: name)?$")),
    ("address", re.compile(r"\baddress\b|^location$")),
    ("account", re.compile(r"\b(?:account|acct)\b\.?\s*(?:number|no\.?|#|id)?s?$")),
    ("meter", re.compile(r"\bmeter\b\s*(?:number|no\.?|#|id)?s?$")),
    ("share", re.compile(r"joint venture|\bjv\b|ownership|equity (?:share|interest|%)")),
)
_PERCENT = re.compile(r"^(\d{1,3}(?:\.\d+)?)\s*(%?)$")
_NOTE = re.compile(r"^(?:(?:notes?|source|date|version|disclaimer)\s*:|\*+\s|(?:prepared|reviewed|approved|updated|"
                   r"last updated|compiled) (?:by|on)\b|as of\b|page \d+(?: of \d+)?$|end of (?:list|table|report|file)$)")
_EXPLAINS = re.compile(r"^(?:status|legend)\b|^key\s*:|\bexclud|\binclud|\bout[ -]of[ -]scope\b|=")
_SENTENCE = re.compile(r"\b(?:is|are|was|were|has|have|been|refers?|means?|indicates?|shows?|applies)\b")
_TOTAL = re.compile(r"^(?:(?:grand )?totals?|sub[ -]?totals?)\s*:?$")
# Not a facility's name, unless the row has an address, an account or a meter: such a row is counted as unread.
_SUM_ROW = re.compile(r"^sub[ -]?totals?\b|\b(?:sub[ -]?)?totals?\s*:?$|^total (?:number of )?(?:facilities|sites|locations|"
                      r"buildings|properties)\b|^total \(|^(?:average|count|sum)\s*:?$")
_PLACEHOLDER = re.compile(r"^(?:n/?a|tbd|tbc|none|nil|various|confidential|see notes?|[-–—]+)\.?$|^(?:copyright\b|©)")
_LEGEND_WORD = re.compile(r"^(?:status|legend|key|notes?|scope(?: \d)?)\s*:?$")
# The column names of another kind of table: two of them in a row end the facility table above.
_OTHER_HEADERS = frozenset((
    "month year date period quarter fuel usage consumption quantity amount unit units cost kwh mwh therms mmbtu source "
    "category supplier vendor invoice activity description contact email phone role version vehicle distance value").split()) | {
    "fuel type", "emission source", "source type", "start date", "end date", "service period", "vehicle type"}
_NUMBER_HEADER = re.compile(r"^(?:#|(?:account|activity|asset|building|document|equipment|facility|location|meter|site|source|"
                            r"unit|vehicle) (?:id|no\.?|number|type|code|name))$")
# A quantity in a notes column: the file is then a record of usage by site, not a list of the sites.
_USAGE = re.compile(r"^[\d,.]+$|\d\s*(?:[kmg]?wh|gj|mj|therms?|dth|(?:mm|m)?btu|[cm]cf|m3|gal(?:lon)?s?|lit(?:er|re)s?|kg|"
                    r"lbs?|pounds?|(?:metric |short )?tons?|tonnes?|miles?|km|co2e?)\b")
# A line that limits what the file is about ("2025 site visits only").
_LIMITS = re.compile(r"\bonly\b|\blimited to\b|\bpurpose\b")


class Inventory(NamedTuple):
    """Whose inventory it is, for the titles of its list: the company's name (without "Inc.") and the reporting years."""

    company: str = ""
    years: tuple[str, ...] = ()


def inventory_of(client_name: str | None, start: date | None, end: date | None) -> Inventory:
    words = _label(client_name or "").split()
    while words and words[-1] in _LEGAL_FORM:
        words.pop()
    first, last = start or end, end or start
    years = tuple(str(y) for y in range(first.year, last.year + 1)) if first and last else ()
    return Inventory(" ".join(words), years)


# --- the strict check -------------------------------------------------------------------------------------------------
@dataclass
class _Table:
    """One table of an understood sheet. ``left_out``: its heading or its sheet's name says its facilities are excluded."""

    columns: dict[int, tuple[str, str]]  # column -> (kind, header as compared)
    left_out: bool
    heading: int = 0  # the row of the heading that says so
    rows: list[list[Cell]] = field(default_factory=list)

    def of(self, row: Sequence[Cell], *kinds: str) -> list[Cell]:
        return [c for c in row if self.columns[c.column][0] in kinds]


def _strict_columns(row: Sequence[Cell]) -> dict[int, tuple[str, str]] | None:
    """The columns of a header row when every one of them is known, there is one name column, and account or meter
    numbers stand beside an address or a status; None otherwise."""

    out: dict[int, tuple[str, str]] = {}
    for cell in row:
        label = _label(cell.text)
        kind = next((k for k, pattern in _COLUMNS if pattern.match(label)), None)
        if kind is None:
            return None
        out[cell.column] = (kind, label)
    kinds = [kind for kind, _ in out.values()]
    if kinds.count("name") != 1 or ("number" in kinds and not {"address", *_STATUS_KINDS} & set(kinds)):
        return None
    return out


def _says(kind: str, label: str, value: str) -> tuple[str | None, str]:
    """What a status cell says (``OUT``, ``IN``, ``OTHER``; None: not a known status) and the reason it gives."""

    patterns = [(_SAYS_OUT, OUT), (_SAYS_IN, IN)]
    if kind != "status" or re.search(r"\b(?:scope|boundary|inventory)\b", label):
        patterns += [(_SHORT_OUT, OUT), (_SHORT_IN, IN)]
    if kind == "in":
        patterns += [(_NO, OUT), (_YES, IN)]
    elif kind == "out":
        patterns += [(_YES, OUT), (_NO, IN)]
    else:
        patterns.append((_OPERATING, OTHER))
    tidy = clean(value)
    for pattern, says in patterns:
        if found := pattern.match(tidy.casefold()):
            place = next((found.span(g) for g, text in found.groupdict().items() if text), None)
            if place and says != OUT:  # "Yes - sold" under "In scope?" says two things
                return None, ""
            return says, tidy[place[0]:place[1]] if place else ""
    return None, ""


def says_in(status: str) -> bool:
    return bool(_SAYS_IN.match(key_of(status)))


def _known_title(text: str, inventory: Inventory | None) -> bool:
    """Whether a title or sheet name says nothing but that these are the company's facilities for the reporting year.
    ``inventory`` None: whose it is is not known (recognition), so it only must not be about something else."""

    label = _label(text)
    if _SHEET_NUMBER.match(label):
        return True
    if "=" in text or (_ABOUT_STATUS.search(label) and not _PLACE_WORD.search(label)):
        return False
    if inventory is None:
        return not _OTHER_SUBJECT.search(label) and not _SENTENCE.search(label)
    known = _TITLE_WORDS | {*inventory.years, *(f"fy{y}" for y in inventory.years)}
    if inventory.company and re.search(rf"\b{re.escape(inventory.company)}\b", label):
        label = re.sub(rf"\b{re.escape(inventory.company)}\b", " ", label)
        known |= _LEGAL_FORM
    return all(w in known for w in label.split())


def _known_file(file_name: str, inventory: Inventory | None) -> bool:
    """Whether a file is not named after something else or another year, whatever its sheets are called."""

    label = _label(file_name)
    years = [*_YEAR.findall(label), *(f"20{y}" for y in re.findall(r"\bfy ?(\d\d)\b", label))]
    return not _OTHER_SUBJECT.search(label) and (
        not inventory or not inventory.years or all(y in inventory.years for y in years))


def _understood(grid: Grid, sheet: str, file_name: str, inventory: Inventory | None) -> list[_Table] | None:
    """The tables of a sheet when all of it is understood, else None (see the module's docstring)."""

    sheet_out = bool(_OUT_HEADING.match(key_of(sheet)))
    if not _known_file(file_name, inventory):
        return None
    if sheet and not sheet_out and not _known_title(sheet, inventory):
        return None
    tables: list[_Table] = []
    table: _Table | None = None  # the one the next row belongs to: a blank row, a line of text or a header ends it
    columns: dict[int, tuple[str, str]] | None = None  # of the last header: a heading may be followed by rows alone
    heading: str | None = None  # the line directly above
    last = 0
    for number in grid.rows(sheet):
        row = grid.row(sheet, number)
        if last and number > last + 1:
            table = heading = None
        last = number
        if header := _strict_columns(row):
            out = heading is not None and bool(_OUT_HEADING.match(key_of(heading)))
            table, columns, heading = _Table(header, out or (sheet_out and not tables), number - 1 if out else 0), header, None
            tables.append(table)
        elif len(row) == 1 and not (table and len(table.columns) == 1 and not _is_text(row[0].text)):
            text = key_of(row[0].text)
            table, heading = None, None
            if _HARMLESS_NOTE.match(text) and not _ABOUT_STATUS.search(text):
                continue
            title_of = Inventory() if inventory is None and tables else inventory  # below a table, only a known title
            if not _OUT_HEADING.match(text):
                if not _known_title(text, title_of):
                    return None
                if _PLACE_WORD.search(text):
                    sheet_out = False  # a title about sites of its own: the sheet's name does not speak for what follows
            heading = text
        else:
            if table is None:
                if heading is None or columns is None:  # rows with neither a header nor a heading above them
                    return None
                out = bool(_OUT_HEADING.match(heading))
                table, heading = _Table(columns, out, number - 1 if out else 0), None
                tables.append(table)
            if _other_table(row) or not _strict_row(table, row):
                return None
            table.rows.append(row)
    return tables


def _is_text(text: str) -> bool:
    """A line about the table, not a facility's name, in a table of names only."""

    said = key_of(text)
    return bool(_NOTE.match(said) or _HARMLESS_NOTE.match(said) or _is_heading(said) or _explains(said))


def _is_heading(text: str) -> bool:
    """A heading of a list of places: "Operating facilities", "Included and excluded sites"."""

    return bool(_PLACE_WORD.search(text)) and all(w in _TITLE_WORDS for w in _label(text).split())


def _strict_row(table: _Table, row: Sequence[Cell]) -> bool:
    """One facility of its own: its name first seen here, nothing in a column with no header, every status known."""

    if any(c.column not in table.columns for c in row):
        return False
    names = [key_of(c.text) for c in table.of(row, "name")]
    if not names or _legend_row(table, row, names[0]) or _explains(names[0]) or any(
            p.search(names[0]) for p in (_PLACEHOLDER, _TOTAL, _SUM_ROW)):
        return False
    if any(key_of(c.text) == names[0] for r in table.rows for c in table.of(r, "name")):
        return False
    return all(_says(*table.columns[c.column], c.text)[0] for c in table.of(row, *_STATUS_KINDS))


def _legend_row(table: _Table, row: Sequence[Cell], name: str) -> bool:
    """A row that explains the table's codes, not a facility: "Status | what it means", "E | Excluded from the visit"."""

    others = [key_of(c.text) for c in row if table.columns[c.column][0] not in ("name", *_STATUS_KINDS)]
    return bool(_LEGEND_WORD.match(name)) or (len(name) == 1 and any(_explains(t) or _ABOUT_STATUS.search(t) for t in others))


def _is_text_sheet(grid: Grid, sheet: str) -> bool:
    """A sheet with no table (a cover, notes): no row has more than a label and its value, and none is a header."""

    rows = [grid.row(sheet, n) for n in grid.rows(sheet)]
    return all(len(r) <= 2 and not (_strict_columns(r) or _other_table(r) or _wide_columns(r, sheet)) for r in rows)


def _plain_line(text: str, inventory: Inventory | None) -> bool:
    """A line of a cover or notes sheet that says nothing about what the file is limited to. Without the company's name
    (recognition) any words will do, but no figure: a bill can be one column of text."""

    said = key_of(text)
    if _HARMLESS_NOTE.match(said) and not _ABOUT_STATUS.search(said):
        return True
    return _known_title(text, inventory) and (inventory is not None or not re.search(r"\d", _YEAR.sub("", said)))


def _limited(grid: Grid, inventory: Inventory) -> bool:
    """Whether another sheet or a line anywhere says what the statuses mean or what the file is limited to."""

    for sheet in grid.sheets:
        lines = [" ".join(c.text for c in grid.row(sheet, n)) for n in grid.rows(sheet)]
        if _LEGEND_SHEET.search(_label(sheet)) and any(_ABOUT_STATUS.search(key_of(line)) for line in lines):
            return True
        if any(len(grid.row(sheet, n)) <= 2 and _LIMITS.search(key_of(line)) for n, line in zip(grid.rows(sheet), lines)):
            return True
        if _is_text_sheet(grid, sheet) and not all(_plain_line(line, inventory) for line in lines):
            return True
    return False


def _left_out(grid: Grid, file_name: str, inventory: Inventory) -> tuple[dict[tuple[str, int], str], set[tuple[str, int]]]:
    """The rows of the understood sheets that leave their facility out, (sheet, row) -> the company's reason, if any; and
    the rows of the headings that say so."""

    out: dict[tuple[str, int], str] = {}
    headings: set[tuple[str, int]] = set()
    if _limited(grid, inventory):
        return out, headings
    for sheet in grid.sheets:
        for table in _understood(grid, sheet, file_name, inventory) or []:
            for row in table.rows:
                said = [_says(*table.columns[c.column], c.text) for c in table.of(row, *_STATUS_KINDS)]
                notes = [clean(c.text) for c in table.of(row, "notes")]
                says = {s for s, _ in said}
                if IN in says or not (table.left_out or OUT in says) or not all(_NOTE_REASON.match(key_of(n)) for n in notes):
                    continue
                reasons = [r.rstrip(".") for r in (*(r for _, r in said), *notes) if r]
                out[(sheet, row[0].row)] = "; ".join(dict.fromkeys(reasons))
                headings.add((sheet, table.heading))
    return out, headings


def reads_as_list(parser_output: Mapping[str, Any] | None, file_name: str = "") -> bool:
    """Whether a workbook or CSV is the company's facility list and nothing else: every sheet with a table is understood,
    every other sheet is a few lines of text, and every table gives its facilities an address, a city, state or ZIP, or a
    status, and no usage in its notes."""

    if not isinstance(parser_output, Mapping):
        return False
    grid, found = grid_of(parser_output), False
    for sheet in grid.sheets:
        lines = [grid.row(sheet, n) for n in grid.rows(sheet)]
        if all(len(line) == 1 for line in lines) and not any(_strict_columns(line) for line in lines):  # notes
            if not all(_plain_line(line[0].text, None) for line in lines):
                return False
            continue
        tables = _understood(grid, sheet, file_name, None)
        if not tables or any(not {"address", "place", *_STATUS_KINDS} & {k for k, _ in t.columns.values()} for t in tables):
            return False
        if any(_USAGE.search(key_of(c.text)) for t in tables for row in t.rows for c in t.of(row, "notes")):
            return False
        found = found or any(t.rows for t in tables)
    return found


# --- the wide reading -------------------------------------------------------------------------------------------------
def grid_of(parser_output: Mapping[str, Any]) -> Grid:
    """The cells of a workbook, or of a CSV as one sheet with no name."""

    grid = from_parser_output(parser_output)
    if grid.sheets or parser_output.get("parser_name") != "csv_parser":
        return grid
    rows = [r for t in parser_output.get("tables") or [] for r in t.get("rows") or []]
    places = [str(r.get("cell_or_range") or "") for r in parser_output.get("source_references") or []]  # "row 3"
    for i, row in enumerate(rows):
        number = int(places[i][4:]) if i < len(places) and places[i][4:].isdigit() else i + 1
        for column, value in enumerate(row, start=1):
            if text := " ".join(str(value or "").split()):
                grid.add("", number, column, text)
    return grid


def from_grid(grid: Grid, document_id: str, file_name: str | None,
              inventory: Inventory = Inventory()) -> list[dict[str, Any]]:
    """The facility rows of a workbook's facility tables, and an ``UNREAD`` for each row that could not be read."""

    left_out, headings = _left_out(grid, file_name or "", inventory)
    source = {"document_id": document_id, "file_name": file_name}
    return [row for sheet in grid.sheets for row in _read_sheet(grid, sheet, source, left_out, headings)]


def _numbers(text: str) -> list[str]:
    parts = (p.strip() for p in re.split(r"[;,]", text))
    return [p for p in parts if p and any(c.isdigit() for c in p) and ids.check_value(p) is None]


def _share(cell: Cell | None) -> float | None:
    """A joint venture percentage as written: above 0 and below 100. A bare number of 1 or less is not guessed at."""

    match = _PERCENT.match(cell.text.strip()) if cell else None
    if not match:
        return None
    value = float(match.group(1))
    if not match.group(2) and value <= 1:
        return None
    return value if 0 < value < 100 else None


def _wide_columns(row: Sequence[Cell], sheet: str) -> dict[str, list[int]] | None:
    """The columns of a facility table's header: a facility name with an address, or on a sheet named as a facility list,
    or in a header the strict check knows whole."""

    columns = _wide_kinds(row)
    if "name" not in columns:
        return None
    named = _LIST_SHEET.match(key_of(sheet)) or _OUT_HEADING.match(key_of(sheet))
    return columns if "address" in columns or named or (len(row) > 1 and _strict_columns(row)) else None


def _wide_kinds(row: Sequence[Cell]) -> dict[str, list[int]]:
    columns: dict[str, list[int]] = {}
    for cell in row:
        label = key_of(cell.text).rstrip(":*")
        if kind := next((k for k, pattern in _WIDE if pattern.search(label)), None):
            columns.setdefault(kind, []).append(cell.column)
    return columns


def _header_labels(row: Sequence[Cell]) -> list[str]:
    return [re.sub(r"\s*\(.*\)$", "", key_of(c.text)).rstrip(":*") for c in row]


def _other_table(row: Sequence[Cell]) -> bool:
    """Whether a header row is that of another kind of table."""

    labels = _header_labels(row)
    known = sum(1 for label in labels if label in _OTHER_HEADERS)
    return known >= 2 or (known == 1 and any(_WIDE[0][1].match(label) for label in labels))


def _is_column_name(label: str) -> bool:
    if label in _OTHER_HEADERS or _NUMBER_HEADER.match(label):
        return True
    return not (_SAYS_OUT.match(label) or _SAYS_IN.match(label)) and (  # "In scope" is a status, not a header
        any(p.search(label) for _, p in _WIDE) or any(p.match(_label(label)) for _, p in _COLUMNS))


def _is_header(row: Sequence[Cell], columns: Mapping[str, list[int]], name_header: str) -> bool:
    """Whether a row inside a facility table is the header of another table. "Building | 1 A St" or "Reno | Building" is a
    facility: at least two cells must be column names, the one in the name column among them. A single cell must repeat
    the name header, and a row with nothing in the name column must head a facility name and an address."""

    labels = _header_labels(row)
    names = {c.column for c in row} & set(columns["name"])
    if not names:
        return {"name", "address"} <= set(_wide_kinds(row))
    if len(row) == 1:
        return labels[0] == name_header or (labels[0].endswith(" name") and bool(_WIDE[0][1].match(labels[0])))
    known = {c.column for c, label in zip(row, labels) if _is_column_name(label)}
    return len(known) >= 2 and names <= known


def _explains(text: str) -> bool:
    """A line about the table ("Status refers to the site visit", "E = excluded"), not a facility's name. "Reno site
    (excluded from Scope 3)" is a name with a remark after it."""

    said = re.sub(r"\s*\(.*\)$", "", text)
    return bool(_EXPLAINS.search(said)) or (len(said.split()) >= 4 and bool(_SENTENCE.search(said)))


def _read_sheet(grid: Grid, sheet: str, source: Mapping[str, Any], left_out: Mapping[tuple[str, int], str],
                headings: Collection[tuple[str, int]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    columns: dict[str, list[int]] | None = None  # of the facility table the row is in, or None outside of one
    name_header = ""
    numbers = grid.rows(sheet)
    for index, number in enumerate(numbers):
        row = grid.row(sheet, number)
        if columns is None or _is_header(row, columns, name_header):
            found = _wide_columns(row, sheet)
            if found is None and columns is not None and not _other_table(row):
                kinds = _wide_kinds(row)
                found = kinds if "name" in kinds else columns  # an unknown header: what follows is still read or counted
            columns = found
            name_header = next((_header_labels([c])[0] for c in row if found and c.column == found.get("name", [0])[0]), name_header)
        elif len(row) == 1:
            text = key_of(row[0].text)
            following = grid.row(sheet, numbers[index + 1]) if index + 1 < len(numbers) else []
            # A line with a blank row above it and a header right below it is the next table's title.
            title = bool(following) and number > numbers[index - 1] + 1 and _is_header(following, columns, name_header)
            if not (title or (sheet, number) in headings or _TOTAL.match(text) or _NOTE.match(text)):
                out.append(dict(UNREAD) if _explains(text) else _facility(columns, row, sheet, source, left_out))
        elif not _total_row(columns, row):
            out.append(_facility(columns, row, sheet, source, left_out))
    return out


def _placed(columns: Mapping[str, list[int]], row: Sequence[Cell]) -> bool:
    return bool({c.column for c in row} & {c for kind in ("address", "account", "meter") for c in columns.get(kind, [])})


def _total_row(columns: Mapping[str, list[int]], row: Sequence[Cell]) -> bool:
    """A plain "Total" or "Subtotal" row: the word is its name, or its first cell when it has no name."""

    name = next((c for c in row if c.column in columns["name"]), None)
    return bool(_TOTAL.match(key_of((name or row[0]).text))) and not (name and _placed(columns, row))


def _facility(columns: Mapping[str, list[int]], row: Sequence[Cell], sheet: str, source: Mapping[str, Any],
              left_out: Mapping[tuple[str, int], str]) -> dict[str, Any]:
    """The facility of one row, or ``UNREAD`` when the row does not name one."""

    cells = {c.column: c for c in row}
    name_cell = next((cells[c] for c in columns["name"] if c in cells), None)
    text = key_of(name_cell.text) if name_cell else ""
    if name_cell is None or any(p.search(text) for p in (_PLACEHOLDER, _OUT_HEADING, _TOTAL, _NOTE)) or (
            _SUM_ROW.search(text) and not _placed(columns, row)):
        return dict(UNREAD)
    name, place = clean(name_cell.text), (sheet, name_cell.row)
    return row_of(
        name, {**source, "quote": name, "source_reference": {"sheet_name": sheet or None, "cell_or_range": name_cell.ref}},
        address=", ".join(clean(cells[c].text) for c in columns.get("address", []) if c in cells)[:MAX_TEXT],
        accounts=[n for c in columns.get("account", []) if c in cells for n in _numbers(cells[c].text)],
        meters=[n for c in columns.get("meter", []) if c in cells for n in _numbers(cells[c].text)],
        jv=next((s for s in (_share(cells.get(c)) for c in columns.get("share", [])) if s is not None), None),
        excluded=place in left_out, reason=left_out.get(place, ""))
