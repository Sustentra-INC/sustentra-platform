"""The facility tables of a workbook or CSV (PRO-121): the facilities a company's file names, which of them it lists as
out of scope, and whether the file is the company's facility list and nothing else.

Two readings of a sheet, on purpose:

* ``read_rows`` reads every facility it can find (a facility or site name beside an address, or on a sheet named as a
  facility list), whatever else the table has. Every filled row of a sheet it reads ends in one group: a header or title, a
  plain total, the facility or facilities it names, or unread. Unread is what is left over, so no row is lost unseen.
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
from itertools import takewhile
from typing import Any, NamedTuple

from backend.app.services import facility_identifiers as ids
from backend.app.services.company_column.grid import Cell, Grid, from_parser_output
from backend.app.services.reviewed_evidence import place_of, same_address

MAX_TEXT = 200
HEADER, TOTAL = "header", "total"  # what a row of a sheet is when it names no facility and is no gap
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


def unread_row(text: str, source: Mapping[str, Any]) -> dict[str, Any]:
    """Stands in the rows for one that could not be read as a facility, with its text."""

    return {"unread": True, "text": clean(text), "source": dict(source)}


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
_REGION_HEADER = re.compile(r"^(?:(?:e ?grid|grid)(?: (?:sub ?)?region)?(?: code)?|(?:e ?grid )?subregion|region)$")

# Reasons a company gives for leaving a facility out, alone or with a year or date ("sold in June 2024").
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
_WHEN = (rf"(?:,?\s*(?:in |on )?(?:(?:{_MONTH} (?:\d{{1,2}},? )?|\d{{1,2}} {_MONTH} )?(?:19|20)\d{{2}}|"
         r"(?:19|20)\d{2}-\d{2}(?:-\d{2})?|\d{1,2}/\d{1,2}/(?:\d{2}){1,2}))?")
_REASON = (r"(?:sold|divested|closed|not owned|leased out|not controlled|no operational control|no financial control|"
           rf"de minimis){_WHEN}")
KNOWN_REASONS = re.compile(rf"^{_REASON}\.?(?:\s*[;,]\s*{_REASON}\.?)*$")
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
_SHORT_YEAR = re.compile(r"(?<![a-z])(?:fy|cy|base[ _-]?year)[ _'-]?(\d\d)(?!\d)", re.I)  # "FY23", "BaseYear23"
_LEGAL_FORM = frozenset("inc incorporated llc ltd limited corp corporation co plc llp lp".split())
_HARMLESS_NOTE = re.compile(
    rf"^(?:(?:prepared|reviewed|approved|updated|last updated|compiled) (?:by|on)\b.{{0,60}}|source: company records|"
    rf"(?:as of|date:?) (?:{_MONTH} )?(?:\d{{1,2}},? )?(?:19|20)\d{{2}}|page \d+(?: of \d+)?)\.?$")
# A line around the tables that is wholly a note about the document: a date, the reporting year, who wrote it, a page.
_DAY = (rf"(?:(?:{_MONTH} (?:\d{{1,2}},? )?|\d{{1,2}} {_MONTH} )?(?:19|20)\d{{2}}|(?:19|20)\d{{2}}-\d{{2}}(?:-\d{{2}})?|"
        r"\d{1,2}/\d{1,2}/(?:\d{2}){1,2})")
_DATED_NOTE = re.compile(rf"^(?:(?:as of|last updated|updated|date|revised)\s*:? {_DAY}|(?:version|page)\s*:? \d+(?:\.\d+)*|"
                         r"page \d+ of \d+)\.?$")
# ... which may go on to name the boundary approach, and nothing else ("Reporting year 2025. Operational Control approach.").
_APPROACH = r"(?:\s*[.;,|]\s*(?:operational control|financial control|equity share)(?: approach)?)?"
_PERIOD_NOTE = re.compile(rf"^reporting (?:year|period)\s*:? (?:fy ?)?(?:(?:{_DAY}|{_MONTH}(?: \d{{1,2}})?)\s*(?:-|–|—|to|through)\s*)?"
                          rf"{_DAY}{_APPROACH}\.?$")
_BY_NOTE = re.compile(r"^(?i:prepared|reviewed|approved) (?i:by)\s*:? ((?:[^\W\d_a-z][^\W\d_]*(?:[.'’-][^\W\d_]+)*\.?)"
                      r"(?: [^\W\d_a-z][^\W\d_]*(?:[.'’-][^\W\d_]+)*\.?){0,2})$")
_ABOUT_STATUS = re.compile(r"\bstatus|\bscope\b|\bboundary\b|\bexclu|\binclu|\blegend\b|=")
# A register of something else by site. Its columns are usually unknown too; this is for one whose columns are not.
_OTHER_SUBJECT = re.compile(
    r"\b(?:contacts?|customers?|suppliers?|vendors?|haul\w*|carriers?|trucks?|vehicles?|fleet|tanks?|hvac|cooling|"
    r"refrigerants?|leaks?|spills?|incidents?|certificates?|recs?|visits?|inspections?|audits?|surveys?|samples?|sampling|"
    r"trackers?|requests?|projects?|leases?|employees?|training|insurance|bills?|invoices?|statements?|usage|consumption|"
    r"readings?|meters?|accounts?|deliver(?:y|ies)|fuels?|energy|electric\w*|gas|water|waste|steam|heating|boilers?|"
    r"generators?|equipment|assets?|sources?|factors?|permits?|scopes? \d|activit(?:y|ies))\b")

# --- what the wide reading needs ------------------------------------------------------------------------------------
_WIDE: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("name", re.compile(r"^(?:facility or site|facility site|facility|site|building)(?: name)?$")),
    ("address", re.compile(r"^(?:(?:site|facility|service|physical|property|plant|building) )?(?:street )?address(?: line)?(?: \d)?$|"
                           r"^(?:(?:site|facility) )?street(?: name)?$|^location$")),
    ("account", re.compile(r"\b(?:account|acct)(?: (?:number|no|id))?(?: ?s)?$")),
    ("meter", re.compile(r"\bmeter(?: (?:number|no|id))?(?: ?s)?$")),
    ("share", re.compile(r"\bjoint venture\b|\bjv\b|\bownership\b|\bequity\b")),
    ("city", re.compile(r"^(?:(?:facility|site) )?(?:city|town|city state(?: zip)?)$")),
    ("state", re.compile(r"^(?:(?:facility|site) )?(?:state|province|state (?:or )?province)$")),
    ("zip", re.compile(r"^(?:(?:facility|site) )?(?:zip|zip code|postal code|postcode)$")),
    ("country", re.compile(r"^(?:(?:facility|site) )?country$")),
)
_PLACES = ("city", "state", "zip", "country")  # the parts of an address in columns of their own, in the order they are written
# A header with one of these can name another site ("Plant", "Name of depot"), so a cell under one we do not know counts.
_SITE_WORD = re.compile(_PLACE_WORD.pattern + r"|\b(?:plants?|warehouses?|offices?|stores?|branch(?:es)?|depots?|names?)\b")
# ... unless it is one place word and what is said about that place: a person, a status or a measure ("Site manager").
_ABOUT_A_SITE = re.compile(
    r"^(?:plant|warehouse|office|store|branch|depot|facility|site|location|building|property)(?: (?:manager|supervisor|lead|"
    r"owner|operator|contact|phone|email|visit|status|type|size|area|sq ft|headcount|employees|code|id|number))+$")
# An address that is never the site's own. Any other we do not know ("Head office address") makes its row unread.
_NOT_A_PLACE = re.compile(r"\b(?:e ?mail|web|web ?site|ip|url)\b.*\baddress\b")
_POSTAL = re.compile(r"\b(?:mail|mailing|billing|bill to|remit|remit to|remittance)\b.*\baddress\b")
_TWO_THINGS = re.compile(r"[/&+]|\b(?:and|or)\b")
_ADDRESS_HEADER = re.compile(r"\baddress\b|^street(?: name)?$")
_PERCENT = re.compile(r"^(\d{1,3}(?:\.\d+)?)\s*(%?)$")
# What a facility's name does not have in a table the strict check understands: a mark, a colon, a word of an explanation.
_EXPLAINS = re.compile(r"^\W|[:=]|^(?:status|legend)\b|\bexclud|\binclud|\bout[ -]of[ -]scope\b")
_SENTENCE = re.compile(r"\b(?:is|are|was|were|has|have|been|refers?|means?|indicates?|shows?|applies)\b")
_PLAIN_NUMBER = re.compile(r"^[$€£]?[\d.,\s]+%?$")
_TITLE_OF_A_LIST = re.compile(r"\b(?:facilities|sites|locations|buildings|properties|lists?|register|inventory)\b")
_TOTAL = re.compile(r"^(?:(?:grand )?totals?|sub[ -]?totals?)\s*:?$")
# Not a facility's name, unless the row has an address, an account or a meter: such a row is counted as unread.
_SUM_ROW = re.compile(r"^sub[ -]?totals?\b|\b(?:sub[ -]?)?totals?\s*:?$|^total (?:number of )?(?:facilities|sites|locations|"
                      r"buildings|properties)\b|^total \(|^(?:average|count|sum)\s*:?$")
_PLACEHOLDER = re.compile(r"^(?:n/?a|tbd|tbc|none|nil|various|confidential|see notes?|[-–—]+)\.?$|^(?:copyright\b|©)")
# The column names of another kind of table.
_OTHER_HEADERS = frozenset((
    "month year date period quarter fuel usage consumption quantity amount unit units cost kwh mwh therms mmbtu source "
    "category supplier vendor invoice activity description contact email phone role version vehicle distance value").split()) | {
    "fuel type", "emission source", "source type", "start date", "end date", "service period", "vehicle type"}
_NUMBER_HEADER = re.compile(r"^(?:(?:account|activity|asset|building|document|equipment|facility|location|meter|site|source|"
                            r"unit|vehicle) )?(?:id|no|number|type|code|name)$")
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


def _signed_by(text: str) -> str:
    """The person of a line that is only "Prepared by J. Smith", as compared; "" for any other line, or for a name with a
    word for a place or a company in it."""

    found = _BY_NOTE.match(clean(text))
    name = _label(found.group(1)) if found else ""
    return "" if _SITE_WORD.search(name) or (_TITLE_WORDS | _LEGAL_FORM) & set(name.split()) else name


def _of_another_year(text: str, inventory: Inventory | None) -> bool:
    """Whether a line about the document gives a date before the inventory's first year, or another reporting year: what it
    says of the sites may not hold for this one."""

    said = key_of(text)
    if not inventory or not inventory.years or not (
            _PERIOD_NOTE.match(said) or _DATED_NOTE.match(said) or _HARMLESS_NOTE.match(said)):
        return False
    years = {*_YEAR.findall(said), *(f"20{y}" for y in re.findall(r"/(\d\d)(?![\d/])", said))}
    return not years <= set(inventory.years) if _PERIOD_NOTE.match(said) else any(y < inventory.years[0] for y in years)


def _is_note(text: str, inventory: Inventory | None) -> bool:
    """Whether a line is wholly a note about the document."""

    said = key_of(text)
    return not _of_another_year(text, inventory) and bool(
        _PERIOD_NOTE.match(said) or _DATED_NOTE.match(said) or _signed_by(text))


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
    heading: str | None = None  # the line directly above, notes aside
    at = 0  # its row
    last = 0
    explains = _explanation_rows(grid, sheet, inventory)
    for number in grid.rows(sheet):
        if number in explains:
            continue
        row = grid.row(sheet, number)
        if last and number > last + 1:
            table = heading = None
        last = number
        if header := _strict_columns(row):
            out = heading is not None and bool(_OUT_HEADING.match(key_of(heading)))
            table, columns, heading = _Table(header, out or (sheet_out and not tables), at if out else 0), header, None
            tables.append(table)
        elif len(row) == 1 and not (table and len(table.columns) == 1 and not _is_heading(row[0].text)):
            text = key_of(row[0].text)
            table = None
            if _is_note(row[0].text, inventory):
                continue
            if _of_another_year(row[0].text, inventory):
                return None
            heading = None
            if _HARMLESS_NOTE.match(text) and not _ABOUT_STATUS.search(text):
                continue
            title_of = Inventory() if inventory is None and tables else inventory  # below a table, only a known title
            if not _OUT_HEADING.match(text):
                if not _known_title(text, title_of):
                    return None
                if _PLACE_WORD.search(text):
                    sheet_out = False  # a title about sites of its own: the sheet's name does not speak for what follows
            heading, at = text, number
        else:
            if table is None:
                if heading is None or columns is None:  # rows with neither a header nor a heading above them
                    return None
                out = bool(_OUT_HEADING.match(heading))
                table, heading = _Table(columns, out, at if out else 0), None
                tables.append(table)
            if _heads_columns(row) or not _strict_row(table, row):
                return None
            table.rows.append(row)
    return tables


def _is_heading(text: str) -> bool:
    """A heading of a list of places: "Operating facilities", "Included and excluded sites"."""

    return bool(_PLACE_WORD.search(text)) and all(w in _TITLE_WORDS for w in _label(text).split())


def _strict_row(table: _Table, row: Sequence[Cell]) -> bool:
    """One facility of its own: not on an earlier row, nothing in a column with no header, every status known."""

    if any(c.column not in table.columns for c in row):
        return False
    names = [key_of(c.text) for c in table.of(row, "name")]
    if not names or any(p.search(names[0]) for p in (_PLACEHOLDER, _TOTAL, _SUM_ROW)) or any(
            _explains(key_of(c.text)) for c in row if table.columns[c.column][0] not in ("notes", *_STATUS_KINDS)):
        return False
    for other in table.rows:  # the same name again is one facility on two rows, unless both rows give their own address
        places = {_label(" ".join(c.text for c in table.of(r, "address", "place"))) for r in (row, other)}
        if key_of(table.of(other, "name")[0].text) == names[0] and (len(places) == 1 or "" in places):
            return False
    return all(_says(*table.columns[c.column], c.text)[0] for c in table.of(row, *_STATUS_KINDS))


def _is_text_sheet(grid: Grid, sheet: str) -> bool:
    """A sheet with no table (a cover, notes), however wide its lines are."""

    return not any(_strict_columns(r) or _heads_columns(r) or _wide_columns(r, sheet) for r in (
        grid.row(sheet, n) for n in grid.rows(sheet)))


def _plain_line(text: str, inventory: Inventory | None) -> bool:
    """A line of a cover or notes sheet that says nothing about what the file is limited to. Without the company's name
    (recognition) any words will do, but no figure: a bill can be one column of text."""

    said = key_of(text)
    if _of_another_year(text, inventory):
        return False
    if _HARMLESS_NOTE.match(said) and not _ABOUT_STATUS.search(said):
        return True
    return _known_title(text, inventory) and (inventory is not None or not re.search(r"\d", _YEAR.sub("", said)))


# "(office only, not a facility)" says what an address is, not what the list is limited to.
_NOT_A_SITE_ASIDE = re.compile(r"\([^()]*\bnot a (?:facility|site)\b[^()]*\)")


# The only sentences that are accepted beside a site marked out of scope: they plainly say why it is out. Anything
# else keeps the site, with the "row not read" warning.
_MARKED_OUT = re.compile(r"^(?:out[ -]of[ -]scope|out|excluded|not in scope|no)\b")
_MONTH_NAME = r"(?:january|february|march|april|may|june|july|august|september|october|november|december)"
_ADDRESS_ASIDE = re.compile(
    r"(?:the )?(?:billing|mailing) address(?: for all sites)?: [^.;:]*\([^()]*\bnot a (?:facility|site)\)\.")


def _explains_exclusion(said: str, sites: Iterable[str], inventory: Inventory) -> bool:
    """Whether a sentence is one of the known explanations of why one of ``sites`` is left out."""

    named = "|".join(re.escape(n) for n in sorted(sites, key=len, reverse=True))
    if not named:
        return False
    site = f"(?:the )?(?:{named})"
    if re.fullmatch(
            rf"{site} is leased to (?:a|the) tenant(?: (?:that|who) (?:controls|runs|operates) (?:it|its operations))?"
            r"(?: and is (?:excluded|not included|out of scope))?\."
            rf"|{site} is (?:controlled|operated|run) by (?:a|the|its) (?:tenant|landlord)\."
            rf"|the (?:tenant|landlord) controls {site}\."
            rf"|{site} was (?:sold|closed) before the (?:reporting )?(?:year|period)\."
            rf"|{site} is outside the (?:organizational|organisational|operational) boundary(?: and is not included)?\.", said):
        return True
    ended = re.fullmatch(rf"{site} was (?:sold|closed) (?:in|on) (?:{_MONTH_NAME} )?((?:19|20)\d\d)\.", said)
    return bool(ended and inventory.years and ended[1] < min(str(y) for y in inventory.years))


def says_why_out(text: str, names: Iterable[str]) -> set[str]:
    """The sites, by ``key_of``, that a text of nothing but known explanations leaves out."""

    names, said = list(names), set()
    for part in re.split(r"(?<=\.) +(?=[a-z])", key_of(text).rstrip(".") + "."):
        found = {n for n in names if _explains_exclusion(part, [n], Inventory())}
        if not found:
            return set()
        said.add(max(found, key=len))  # "The Depot" is not "Depot"
    return said


def _explained(text: str, sites: Iterable[str], inventory: Inventory) -> bool:
    """Every sentence of a line explains an exclusion, or says where the post goes."""

    sites = list(sites)
    return all(_explains_exclusion(part, sites, inventory) or (_ADDRESS_ASIDE.fullmatch(part) and not _SENTENCE.search(part))
               for part in re.split(r"(?<=\.) +(?=[a-z])", key_of(text)))


def _explanation_rows(grid: Grid, sheet: str, inventory: Inventory | None) -> set[int]:
    """The lines in one cell under a sheet's last table row, after a blank row, that only explain why a site marked out
    of scope above is out: they are no row of the table. Only when whose list it is is known."""

    found: set[int] = set()
    if inventory is None:
        return found
    numbers = list(grid.rows(sheet))
    marked = {key_of(c.text) for n in numbers for row in [grid.row(sheet, n)]
              if any(_MARKED_OUT.match(key_of(x.text)) for x in row[1:]) for c in row[:1]}
    for at in range(len(numbers) - 1, 0, -1):
        row = grid.row(sheet, numbers[at])
        if not (len(row) == 1 and _explained(row[0].text, marked, inventory)):
            break
        found.add(numbers[at])
    if not found:
        return found
    first = numbers.index(min(found))
    under_a_table = first > 0 and min(found) > numbers[first - 1] + 1 and len(grid.row(sheet, numbers[first - 1])) > 1
    return found if under_a_table else set()


# In the company's GHG workbook, what a header of a calculation or factor tab names, and what an "only" must speak of
# before it limits the list: elsewhere in such a file it says which gas or column a figure is in.
_CALCULATION_COLUMN = re.compile(
    r"\b(?:co2e?|ch4|n2o|factors?|quantity|qty|gallons?|therms?|[km]wh|mmbtu|pounds?|lit(?:re|er)s?|gwp)\b")
_ABOUT_SITES = re.compile(
    _PLACE_WORD.pattern + r"|\b(?:boundar(?:y|ies)|plants?|warehouses?|offices?|cent(?:er|re)s?|depots?|yards?|stores?|mills?)\b")
_NOT_FINAL = re.compile(r"\b(?:draft|proposed|superseded?|preliminary|obsolete|outdated)\b")
_SAYS_STATUS = re.compile(r"\bstatus|\b(?:in|out)[ -](?:of[ -])?scope\b|\bboundary\b|\bexclu|\binclu")
# A line of words on a calculation tab must be about the figures, and say nothing that could be about which sites count.
_ABOUT_FIGURES = re.compile(
    r"\b(?:fuel|gas(?:es)?|diesel|propane|gasoline|refrigerants?|vehicles?|gallons?|therms?|[km]wh|mmbtu|pounds?|steam|"
    r"electricity|emissions?|factors?|conversions?|gwps?|co2e?|ch4|n2o|hfcs?)\b")
_DOUBTS = re.compile(
    r"\b(?:scope|not|draft|propos\w*|supersed\w*|preliminary|obsolete|outdated|list\w*|sold|closed?|leased?|tenant|"
    r"landlord|subsidiar\w*|entit\w*|now|count(?:s|ed)?|back|reopen\w*|again|last|prior|previous|correct\w*|scenario)\b")
_SITE_KIND_WORDS = frozenset((
    "plant center centre storage annex distribution warehouse works yard office depot facility site building "
    "the and of").split())


def _other_site(one: str, other: str) -> bool:
    """Whether two addresses, both given, are two places: a part both give differs. Anything less may be one site."""

    if not one or not other:
        return False
    a, b = place_of(one), place_of(other)
    if not any(a) or not any(b):
        return _label(one) != _label(other)
    return any(x and y and x != y for x, y in zip(a[:-1], b[:-1]))


def _calculation_doubts(grid: Grid, sheet: str, inventory: Inventory) -> list[int]:
    """The rows of a calculation tab that say, or may say, something about which sites count."""

    found = []
    for number in grid.rows(sheet):
        row = grid.row(sheet, number)
        said = key_of(" ".join(c.text for c in row))
        doubt = bool(_SAYS_STATUS.search(said) or _NOT_FINAL.search(said))
        if len(row) <= 2 and not any(_PLAIN_NUMBER.match(c.text) for c in row):
            doubt = doubt or bool(_DOUBTS.search(said) or not _ABOUT_FIGURES.search(said)
                                  or set(_YEAR.findall(said)) - {str(y) for y in inventory.years})
        if doubt:
            found.append(number)
    return found


_NUMBER_WORD = r"(?:(?:no\.?|number|#)\s*)?"  # "Plant No. 2" and "Plant #2" are "Plant 2"


def _full_names(name: str, inventory: Inventory) -> list[str]:
    """Patterns of a name with no word of its own: whole, and without the company's name ("Annex"). A numbered one is
    also found as "Plant No. 2", and in "Plants 1 and 2"."""

    company = set(re.findall(r"[a-z]{3,}", key_of(inventory.company)))
    whole = [w for w in re.sub(r"\bno\.|\bnumber\b|#", " ", key_of(name)).split() if w != "no"]
    forms = {tuple(whole), tuple(w for w in whole if w not in company)} - {()}
    patterns = []
    for form in sorted(forms):
        words = [re.escape(w) for w in form]
        if form[-1].isdigit():
            number = rf"{_NUMBER_WORD}0*{words.pop()}"
            if words:  # "Plant-2", "Plant2"; several ("Plants 1-3", "Facilities 1 and 2") may include this one
                kind = words.pop()
                many = kind[:-1] + "ies" if kind.endswith("y") else kind + "s"
                number = rf"(?:{kind}[\s-]*(?:{_NUMBER_WORD}\d+\s*(?:,|and|&)\s*)*{number}|{many}[\s-]*{_NUMBER_WORD}\d+)"
            words.append(number)
        patterns.append(r"\s+".join(words))
    return patterns


def _mentions(grid: Grid, name: str, marked_out: set[tuple[str, int]], sites: Mapping[tuple[str, int], str],
              inventory: Inventory) -> list[tuple[str, int]]:
    """The rows, besides those marking it out and those explaining why, that name a site: activity for it, a scenario, a
    correction."""

    words = set(re.findall(r"[a-z]{3,}", key_of(name))) - _SITE_KIND_WORDS
    words -= set(re.findall(r"[a-z]{3,}", key_of(inventory.company)))  # the company's name is no site's
    named = re.compile(r"\b(?:" + "|".join(map(re.escape, sorted(words)) if words else _full_names(name, inventory)) + r")\b")
    found = []
    for sheet in grid.sheets:
        for number in grid.rows(sheet):
            row = grid.row(sheet, number)
            if (sheet, number) in marked_out or (len(row) == 1 and _explained(row[0].text, [key_of(name)], inventory)):
                continue
            if (sheet, number) in sites:  # another facility's own row: only its notes can speak of this one
                if named.search(key_of(sites[(sheet, number)])):
                    found.append((sheet, number))
                continue
            if any(named.search(key_of(c.text)) and not re.search(r"\d{5}", c.text) for c in row):
                found.append((sheet, number))
    return found




def _calculation_sheet(grid: Grid, sheet: str) -> bool:
    """A sheet with a header row that names quantities, factors or CO2."""

    return any(
        len(row) > 2 and not any(_PLAIN_NUMBER.match(c.text) for c in row)
        and any(_CALCULATION_COLUMN.search(key_of(c.text)) for c in row)
        for row in (grid.row(sheet, n) for n in grid.rows(sheet)))


def _site_words(grid: Grid, file_name: str, inventory: Inventory) -> set[str]:
    """The words of the listed facilities' names, so that "Elm only" still limits the list."""

    return {word for sheet in grid.sheets for table in _understood(grid, sheet, file_name, inventory) or []
            for row in table.rows for c in table.of(row, "name") for word in re.findall(r"[a-z]{3,}", key_of(c.text))}


def _limited(grid: Grid, inventory: Inventory, ghg_workbook: bool = False, file_name: str = "") -> bool:
    """Whether another sheet or a line anywhere says what the statuses mean or what the file is limited to."""

    sites = _site_words(grid, file_name, inventory) if ghg_workbook else set()

    def limits(line: str) -> bool:
        said = key_of(line)
        if ghg_workbook and not (_ABOUT_SITES.search(said) or sites & set(re.findall(r"[a-z]{3,}", said))):
            said = re.sub(r"\bonly\b", " ", said)
        return bool(_LIMITS.search(said))

    for sheet in grid.sheets:
        lines = [" ".join(c.text for c in grid.row(sheet, n)) for n in grid.rows(sheet)]
        explains = _explanation_rows(grid, sheet, inventory)
        if any(n not in explains and len(grid.row(sheet, n)) <= 2 and limits(line)
               for n, line in zip(grid.rows(sheet), lines)):
            return True
        if not _is_text_sheet(grid, sheet):
            continue
        if ghg_workbook and _calculation_sheet(grid, sheet):
            if _calculation_doubts(grid, sheet, inventory):
                return True
        elif not all(_plain_line(line, inventory) for line in lines):
            return True
    return False


def _left_out(
    grid: Grid, file_name: str, inventory: Inventory, ghg_workbook: bool = False,
) -> tuple[dict[tuple[str, int], str], set[tuple[str, int]], list[tuple[str, int]]]:
    """The rows of the understood sheets that leave their facility out, (sheet, row) -> the company's reason, if any; the
    rows of the headings that say so; and the rows that put an exclusion in doubt."""

    out: dict[tuple[str, int], str] = {}
    headings: dict[tuple[str, int], tuple[str, int]] = {}
    names: dict[tuple[str, int], str] = {}
    listed_in: list[tuple[str, str, tuple[str, int]]] = []  # (name, place, row) some table says is in
    places: dict[tuple[str, int], str] = {}
    sites: dict[tuple[str, int], str] = {}  # every facility's own row -> its notes
    marked: set[tuple[str, int]] = set()
    for sheet in grid.sheets:
        for table in _understood(grid, sheet, file_name, inventory) or []:
            for row in table.rows:
                said = [_says(*table.columns[c.column], c.text) for c in table.of(row, *_STATUS_KINDS)]
                notes = [clean(c.text) for c in table.of(row, "notes")]
                says = {s for s, _ in said}
                name = " ".join(_label(c.text) for c in table.of(row, "name"))
                place = ", ".join(c.text for c in table.of(row, "address", "place"))
                sites[(sheet, row[0].row)] = " ".join(notes)
                if IN in says:
                    listed_in.append((name, place, (sheet, row[0].row)))
                if IN in says or not (table.left_out or OUT in says):
                    continue
                marked.add((sheet, row[0].row))
                if not all(KNOWN_REASONS.match(key_of(n)) for n in notes):
                    continue
                reasons = [r.rstrip(".") for r in (*(r for _, r in said), *notes) if r]
                out[(sheet, row[0].row)] = "; ".join(dict.fromkeys(reasons))
                headings[(sheet, row[0].row)] = (sheet, table.heading)
                names[(sheet, row[0].row)] = " ".join(c.text for c in table.of(row, "name"))
                places[(sheet, row[0].row)] = place
    doubts: list[tuple[str, int]] = []
    for at in list(out):  # the same name with another address of its own is another site
        if said_in := [row for name, place, row in listed_in
                       if name == _label(names[at]) and not _other_site(place, places[at])]:
            doubts += said_in
            del out[at]
    if not out:
        return out, set(), doubts
    if _limited(grid, inventory, ghg_workbook, file_name):
        if ghg_workbook:
            doubts += [(sheet, n) for sheet in grid.sheets
                      if _is_text_sheet(grid, sheet) and _calculation_sheet(grid, sheet)
                      for n in _calculation_doubts(grid, sheet, inventory)]
        return {}, set(), doubts
    if ghg_workbook:
        for at in list(out):
            if found := _mentions(grid, names[at], marked, sites, inventory):
                doubts += found
                del out[at]
    return out, {headings[at] for at in out}, doubts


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


def read_rows(grid: Grid, document_id: str, file_name: str | None, inventory: Inventory = Inventory(),
              is_list: bool = False, ghg_workbook: bool = False) -> dict[tuple[str, int], str | list[dict[str, Any]]]:
    """What every filled row is, by sheet and row: ``HEADER`` (a title too), ``TOTAL``, or what it holds (its facilities, or
    one ``unread_row``). Of the company's facility list (``is_list``) every sheet; of another workbook only the sheets with
    a facility table or a header that says address or street."""

    left_out, headings, doubts = _left_out(grid, file_name or "", inventory, ghg_workbook)
    source = {"document_id": document_id, "file_name": file_name}
    out: dict[tuple[str, int], str | list[dict[str, Any]]] = {}
    unclear = False
    sheets = {sheet: {number: grid.row(sheet, number) for number in grid.rows(sheet)} for sheet in grid.sheets}
    reads = {sheet: _read_sheet(rows, sheet, source, left_out, headings, inventory, is_list) for sheet, rows in sheets.items()}
    names = {f" {_label(f['name'])} " for read in reads.values() for group in read.values() if not isinstance(group, str) for f in group}
    for sheet, rows in sheets.items():
        read = reads[sheet]
        for number in list(rows)[1:]:  # "Prepared by Kent" on a list with a Kent Cannery may name the site
            by = f" {_signed_by(rows[number][0].text)} " if len(rows[number]) == 1 and read.get(number) == HEADER else " "
            if by.strip() and any(by in name or name in by for name in names):
                del read[number]
        explains = _explanation_rows(grid, sheet, inventory) if any(s == sheet for s, _ in left_out) else set()
        read.update({number: HEADER for number in explains})
        if is_list or read or _lists_sites(rows.values(), sheet) or any(
                len(row) > 1 and any(_ADDRESS_HEADER.search(_label(c.text)) for c in row) for row in rows.values()):
            for number, row in rows.items():
                out[(sheet, number)] = read.get(number) or [unread_row(", ".join(c.text for c in row), source)]
        # A title that says something we do not know can limit what the statuses are about: then they leave nobody out.
        unclear = unclear or any(group == HEADER and n not in explains and len(rows[n]) == 1 and not _strict_columns(rows[n])
                                 and not _is_note(rows[n][0].text, inventory)
                                 and not _plain_line(rows[n][0].text, inventory) for n, group in read.items())
    for sheet, number in doubts:
        flag = unread_row(", ".join(c.text for c in sheets[sheet][number]), source)
        group = out.get((sheet, number))
        kept = [] if isinstance(group, str) else [e for e in group or [] if not e.get("unread")]  # beside, never instead
        out[(sheet, number)] = [*kept, flag]
    for group in out.values() if unclear else ():
        for entry in group if not isinstance(group, str) else ():
            entry.update({} if entry.get("unread") else {"excluded": False, "reason": ""})
    return out


def hidden_lists(parser_output: Mapping[str, Any], document_id: str, file_name: str | None,
                 is_list: bool = False) -> list[dict[str, Any]]:
    """An ``unread_row`` for each hidden sheet of a workbook that may list sites: it is not read."""

    hidden = [str(s) for s in parser_output.get("hidden_sheets") or []]
    grid = from_parser_output({**parser_output, "hidden_sheets": []}) if hidden else Grid()
    source = {"document_id": document_id, "file_name": file_name}
    return [unread_row(f"Hidden sheet {s}", source) for s in grid.sheets if s in hidden and (
        any(_wide_columns(grid.row(s, n), s, is_list) for n in grid.rows(s))
        or _lists_sites([grid.row(s, n) for n in grid.rows(s)], s, is_list))]


def _lists_sites(rows: Iterable[Sequence[Cell]], sheet: str, is_list: bool = False) -> bool:
    """Whether a sheet with a word for a site in its name ("Plants", "Our sites"), or one of the company's facility list, has a header that may name sites
    ("Plant, Location"), whether or not we can read it."""

    named = is_list or _OUT_HEADING.match(key_of(sheet)) or {*_SITE_WORD.findall(_label(sheet))} - {"name", "names"}
    return bool(named) and any(_wide_kind(c) == "name" or _may_name_a_site(c) for row in rows for c in row)


def from_grid(grid: Grid, document_id: str, file_name: str | None, inventory: Inventory = Inventory(),
              is_list: bool = False, ghg_workbook: bool = False) -> list[dict[str, Any]]:
    """The facilities of a workbook's rows, and an ``unread_row`` for each row that could not be read."""

    return [entry for group in read_rows(grid, document_id, file_name, inventory, is_list, ghg_workbook).values()
            if not isinstance(group, str) for entry in group]


def _numbers(text: str) -> list[str]:
    parts = (p.strip() for p in re.split(r"[;,]", text))
    return [p for p in parts if p and any(c.isdigit() for c in p) and ids.check_value(p) is None]


def _address(streets: Sequence[str], places: Sequence[tuple[str, str]]) -> str:
    """The address of a row: its address cells, then the city, state, ZIP and country they do not already give."""

    out = ", ".join(map(clean, streets))
    for kind, text in places:
        given, part = place_of(out), place_of(text)
        said = f" {given.city} {given.state} {given.postal_code} {given.country} "
        town = kind == "state" and not given.city and any(k == "city" for k, _ in places)  # "New York" reads as the state
        if town or not all(f" {value} " in said for value in part if value):
            out = f"{out}{' ' if kind == 'zip' and given.state else ', ' if out else ''}{clean(text)}"
    return out[:MAX_TEXT]


def _share(text: str) -> float | None:
    """A joint venture percentage as written: above 0 and below 100. A bare number of 1 or less is not guessed at."""

    match = _PERCENT.match(text.strip())
    if not match:
        return None
    value = float(match.group(1))
    if not match.group(2) and value <= 1:
        return None
    return value if 0 < value < 100 else None


def _explains(text: str) -> bool:
    """A line about the table ("Status refers to the site visit", "E = excluded"), not a facility's name. "Reno site
    (excluded from Scope 3)" is a name with a remark after it."""

    said = re.sub(r"\s*\(.*\)$", "", text)
    return bool(_EXPLAINS.search(said)) or (len(said.split()) >= 4 and bool(_SENTENCE.search(said)))


def _wide_kind(cell: Cell) -> str:
    return next((kind for kind, pattern in _WIDE if pattern.search(_label(cell.text))), "")


def _is_column_name(text: str) -> bool:
    label = _label(text)
    return text == "#" or label in _OTHER_HEADERS or bool(_NUMBER_HEADER.match(label)) or (
        not _is_status(text) and any(p.match(label) for _, p in _COLUMNS))


def _may_name_a_site(cell: Cell) -> bool:
    """A header we do not know with a word for a site or "name" in it. "Site contact" is known: a contact, not a site."""

    label = _label(cell.text)
    if _NOT_A_PLACE.search(label) or _POSTAL.search(label):
        return False
    other = " ".join(_SITE_WORD.sub(" ", label).split())
    return bool(_SITE_WORD.search(label)) and not (_wide_kind(cell) or _ABOUT_A_SITE.match(label) or other in _OTHER_HEADERS or any(
        p.match(label) for _, p in _COLUMNS) or re.search(r"\b(?:id|no|number|type|code)$", label))


def _is_status(text: str) -> bool:
    """"Included" and "In scope" are values, although a column can have such a name."""

    return bool(_SAYS_OUT.match(key_of(text)) or _SAYS_IN.match(key_of(text)))


def _heads_columns(row: Sequence[Cell]) -> bool:
    """Whether a row is a header, of any table: its first cell and another are column names. "Building | 1 A St" is not."""

    return _is_column_name(row[0].text) and sum(_is_column_name(c.text) for c in row) > 1


def _wide_columns(row: Sequence[Cell], sheet: str, is_list: bool = False) -> bool:
    """Whether a row is the header of a facility table: a facility name with an address, or in a facility list or on a sheet
    named as one, or in a header the strict check knows whole."""

    kinds = {_wide_kind(c) for c in row}
    named = is_list or _LIST_SHEET.match(key_of(sheet)) or _OUT_HEADING.match(key_of(sheet))
    return "name" in kinds and bool("address" in kinds or (len(row) > 1 and _strict_columns(row)) or (
        named and _is_column_name(row[0].text) and any(_COLUMNS[0][1].match(_label(c.text)) for c in row)))


def _is_title(row: Sequence[Cell], inventory: Inventory) -> bool:
    """One line with nothing but known words, that names a list of places ("Operating facilities")."""

    return len(row) == 1 and _known_title(row[0].text, inventory) and bool(_TITLE_OF_A_LIST.search(_label(row[0].text)))


def _lists(header: Sequence[Cell]) -> list[dict[int, str]]:
    """The columns of each list of a header, column -> kind (``site``: one we do not know that may name another site). The
    next list starts at a header seen before, or at an unknown one after an empty column. A second address belongs to the
    site named between the two: "Facility, Address, Plant, Plant address" is two lists."""

    out: list[dict[int, str]] = [{}]
    seen: set[str] = set()
    elsewhere = False  # after another place's address, a city, state or ZIP may be of that place
    for cell in header:
        kind, label = _wide_kind(cell) or ("site" if _may_name_a_site(cell) else ""), _label(cell.text)
        if not kind and _ADDRESS_HEADER.search(label) and not _NOT_A_PLACE.search(label):
            kind = "" if _POSTAL.search(label) and not _TWO_THINGS.search(cell.text.casefold()) else "other address"
            elsewhere = True
        elif kind in ("name", "site", "address"):
            elsewhere = False
        elif elsewhere and kind in _PLACES:
            kind = ""
        part = out[-1]
        again = kind in ("name", "address", *_PLACES) and label in seen
        apart = bool(part) and cell.column - 1 not in part and kind in ("", "site") and not _is_column_name(cell.text)
        if (again or kind == "address") and kind != "name" and (where := [c for c, k in part.items() if k in ("address", *_PLACES)]):
            named = next((c for c, k in part.items() if c > where[0] and k in ("name", "site")), None)
            if named is not None:
                out.append({c: part.pop(c) for c in [c for c in part if c >= named]})
                seen, again = set(), False
        if apart or again:
            out.append({})
            seen = set()
        seen.add(label)
        out[-1][cell.column] = kind
    for part in out:
        if "name" not in part.values() and "address" in part.values() and next(iter(part.values())) == "site":
            part[next(iter(part))] = "name"
    return out


def _read_sheet(rows: dict[int, list[Cell]], sheet: str, source: Mapping[str, Any],
                left_out: Mapping[tuple[str, int], str], headings: Collection[tuple[str, int]], inventory: Inventory,
                is_list: bool) -> dict[int, str | list[dict[str, Any]]]:
    """The rows of a sheet that are understood. A row that is not in the answer is unread."""

    heads: set[int] = set()  # rows that can be a facility table's header
    titles: set[int] = set()  # titles and notes with such a header below them
    below = False
    for number, row in reversed(rows.items()):
        if _wide_columns(row, sheet, is_list):
            heads.add(number)
        elif below and (_is_title(row, inventory) or (len(row) == 1 and _is_note(row[0].text, inventory))):
            titles.add(number)
        below = number in heads or (below and len(row) == 1)
    titles |= {n for n in list(rows)[:1] if heads and len(rows[n]) == 1 and n not in heads  # the sheet's own title
               and not _of_another_year(rows[n][0].text, inventory)}

    out: dict[int, str | list[dict[str, Any]]] = {}
    header: dict[int, str] | None = None  # of the table the row is in: column -> its name; None outside of one
    lists: list[dict[int, str]] = []
    alone: list[int] = []  # rows of the table with only a name since its last full row: facilities when another one follows
    names_only = False  # no row of the table has more than a name: each is then a facility
    last = 0
    for number, row in rows.items():
        labels = {c.column: _label(c.text) for c in row}
        names_only = names_only and number == last + 1
        last = number
        if (sheet, number) in headings or number in titles:
            out[number] = HEADER
            alone = []
        elif header is not None and (labels == header or (
                len(row) == 1 and lists[0].get(row[0].column) == "name" and _strict_columns(row))):
            out[number] = HEADER  # the same header again
            alone = []
        elif number in heads and (header is None or (_strict_columns(row) and not any(_is_status(c.text) for c in row))):
            header, lists, alone = labels, _lists(row), []
            under = [rows[n] for n in takewhile(lambda n: n not in heads, (n for n in rows if n > number))]
            names_only = all(len(r) == 1 for r in under)
            # "Building | 1 A St" may be a facility, and "Site name | Kent" over "Address | 1 A St" a form: such a header is
            # used, and counted as unread.
            if _strict_columns(row) or ("address" in map(_wide_kind, row) and under
                                        and not any(_is_column_name(r[0].text) for r in under)):
                out[number] = HEADER
        elif header is None:
            continue
        elif len(row) > 1 and (_heads_columns(row) or any(_is_column_name(c.text) and (
                header.get(c.column) == labels[c.column] or _ADDRESS_HEADER.search(labels[c.column]) or (_wide_kind(c) != "name" and any(
                    columns.get(c.column) == "name" for columns in lists))) for c in row)):
            header = None  # another table: its rows are unread, until a header we can read
        elif _TOTAL.match(key_of(row[0].text)) and all(_PLAIN_NUMBER.match(c.text) and not any(
                columns.get(c.column) in ("name", "address", "account", "meter", *_PLACES) for columns in lists) for c in row[1:]):
            out[number] = TOTAL
        elif len(row) == 1 and not names_only:
            alone.append(number)
        elif facilities := _facilities(lists, header, row, sheet, source, left_out):
            for n in alone:
                out.update({n: named} if (named := _facilities(lists, header, rows[n], sheet, source, left_out)) else {})
            out[number], alone = facilities, []
    return _without_unclear_repeats(out)


def _without_unclear_repeats(read: dict[int, str | list[dict[str, Any]]]) -> dict[int, str | list[dict[str, Any]]]:
    """The rows without those that give a name again and are not clearly its site again or another site: the same name and
    address with the rest of the row the same too, or with an account or meter number of its own, is that site again; the
    same name at another address is another site."""

    found = [(n, f, f["rest"]) for n, group in sorted(read.items()) if not isinstance(group, str) for f in group]
    sites: dict[str, list[tuple[dict[str, Any], dict[str, str]]]] = {}
    unclear: set[int] = set()
    for number, facility, rest in sorted(found, key=lambda item: not item[1]["address"]):  # the rows with an address first
        others = sites.setdefault(key_of(facility["name"]), [])
        address = facility["address"]
        near = [o for o in others if (same_address(o[0]["address"], address) if address else True)]
        given = {n for o, _ in others for n in (*o["accounts"], *o["meters"])}
        own = any(n not in given for n in (*facility["accounts"], *facility["meters"])) and all(
            same_address(near[0][0]["address"], o["address"]) or not o["address"] for o, _ in near)
        again = bool(address or not any(o["address"] for o, _ in others)) and any(
            place_of(o["address"]) == place_of(address) and all(text == rest.get(label, text) for label, text in other.items())
            for o, other in near)
        if near and not own and not again:
            unclear.add(number)
        else:
            others.append((facility, rest))
    return {n: group for n, group in read.items() if n not in unclear}


def differing_repeats(rows: Sequence[Mapping[str, Any]]) -> list[int]:
    """Of the facilities of several sheets or documents, the positions of those that give a name of another sheet again at
    the same address, or with none, and differ from it in a column both have ("Head office, 500" and "Head office, 900"):
    another site, or the same one, so they are unread. An account or meter number of its own makes it one site again."""

    seen: dict[str, list[Mapping[str, Any]]] = {}
    out: list[int] = []
    for i, row in sorted(enumerate(rows), key=lambda item: not item[1]["address"]):
        others = seen.setdefault(key_of(row["name"]), [])
        near: dict[tuple[Any, Any], list[Mapping[str, Any]]] = {}
        for o in others:
            if not row["address"] or not o["address"] or same_address(o["address"], row["address"]):
                near.setdefault(_sheet_of(o), []).append(o)
        near.pop(_sheet_of(row), None)
        given = {n for o in others for n in (*o["accounts"], *o["meters"])}
        own = any(n not in given for n in (*row["accounts"], *row["meters"]))
        if own or all(any(all(text == row["rest"].get(label, text) for label, text in o["rest"].items()) for o in sheet)
                      for sheet in near.values()):
            others.append(row)
        else:
            out.append(i)
    return sorted(out)


def _sheet_of(row: Mapping[str, Any]) -> tuple[Any, Any]:
    return row["source"].get("document_id"), (row["source"].get("source_reference") or {}).get("sheet_name")


def _facilities(lists: Sequence[Mapping[int, str]], header: Mapping[int, str], row: Sequence[Cell], sheet: str,
                source: Mapping[str, Any], left_out: Mapping[tuple[str, int], str]) -> list[dict[str, Any]]:
    """The facility each list has in a row; none when one of them has no name, or a cell is in no list."""

    parts = [(columns, [c for c in row if c.column in columns]) for columns in lists]
    found = [_facility(columns, header, cells, sheet, source, left_out) for columns, cells in parts if cells]
    read = [f for f in found if f]
    return read if len(read) == len(found) and sum(len(cells) for _, cells in parts) == len(row) else []


def _facility(columns: Mapping[int, str], header: Mapping[int, str], cells: Sequence[Cell], sheet: str,
              source: Mapping[str, Any], left_out: Mapping[tuple[str, int], str]) -> dict[str, Any] | None:
    """The facility of one row of a list, or None when the row does not name exactly one. ``rest``: its other cells, by
    header, for a row that gives the same name again."""

    def texts(kind: str) -> list[str]:
        return [c.text for c in cells if columns[c.column] == kind]

    names = [c for c in cells if columns[c.column] == "name"]
    text = key_of(names[0].text) if len(names) == 1 else ""
    if not text or any(p.search(text) for p in (_PLACEHOLDER, _OUT_HEADING, _TOTAL)) or (
            _SUM_ROW.search(text) and not (texts("address") or texts("account") or texts("meter"))) or texts("site") or texts("other address"):
        return None
    name, place = clean(names[0].text), (sheet, names[0].row)
    address = _address(texts("address"), [(kind, t) for kind in _PLACES for t in texts(kind)])
    if "address" in columns.values() and place_of(name).street and not place_of(address).street:
        return None  # the address may be in the name's column
    whole = [c.text for c in cells if columns[c.column] == "address" and re.search(r"address$", header[c.column])]
    if any(not same_address(whole[0], other) for other in whole[1:]):
        return None  # two addresses: the second may be of another site ("Address, Plant ID, Plant address")
    filled = {c.column: key_of(c.text) for c in cells}
    rest = {header[c]: filled.get(c, "") for c, kind in columns.items() if kind not in ("name", "address", "account", "meter", *_PLACES)}
    regions = {clean(c.text) for c in cells if _REGION_HEADER.match(header[c.column])}
    return {"rest": rest, "line": ", ".join(c.text for c in cells),
            **({"region": regions.pop()} if len(regions) == 1 else {})} | row_of(
        name, {**source, "quote": name, "source_reference": {"sheet_name": sheet or None, "cell_or_range": names[0].ref}},
        address=address,
        accounts=[n for t in texts("account") for n in _numbers(t)],
        meters=[n for t in texts("meter") for n in _numbers(t)],
        jv=next((s for t in texts("share") if (s := _share(t)) is not None), None),
        excluded=place in left_out, reason=left_out.get(place, ""))


# --- tables of a Word document or a PDF -------------------------------------------------------------------------------
_ALIGNED = 0.012  # of the page's width: how far a PDF cell may sit from its column's left edge or middle
_ROW_GAP = 2.5  # a PDF row further below the last one than this many of its heights is no longer the table


def _visual_rows(blocks: Sequence[Mapping[str, Any]]) -> list[list[tuple[str, float, float, float, float]]]:
    """A PDF page's pieces of text as rows, top down, each left to right: ``(text, x0, y0, x1, y1)``."""

    pieces = []
    for block in blocks:
        box, text = block.get("bounding_box"), " ".join(str(block.get("text") or "").split())
        if not isinstance(box, Mapping) or not text:
            continue
        try:
            x, y = float(box["left"]), float(box["top"])
            pieces.append((text, x, y, x + float(box["width"]), y + float(box["height"])))
        except (KeyError, TypeError, ValueError):
            continue
    rows: list[list[tuple[str, float, float, float, float]]] = []
    for piece in sorted(pieces, key=lambda p: (p[2] + p[4], p[1])):
        middle = (piece[2] + piece[4]) / 2
        if rows and rows[-1][0][2] <= middle <= rows[-1][0][4]:
            rows[-1].append(piece)
        else:
            rows.append([piece])
    return [sorted(row, key=lambda p: p[1]) for row in rows]


def _column_of(piece: tuple[str, float, float, float, float], header: Sequence[tuple[str, float, float, float, float]]) -> int:
    """The header column (from 1) a PDF piece sits under, 0 for none."""

    for i, head in enumerate(header, start=1):
        if abs(piece[1] - head[1]) <= _ALIGNED or abs((piece[1] + piece[3]) - (head[1] + head[3])) / 2 <= _ALIGNED:
            return i
    return 0


def _table_header(cells: Sequence[str]) -> dict[int, tuple[str, str]] | None:
    """The columns of a document's table that lists facilities: every column known, a name, and something that says which
    site it is or whether it counts (an address, a status or a grid region)."""

    columns = _strict_columns([Cell("", 1, i, text, None) for i, text in enumerate(cells, start=1) if text])
    if columns is None or not any(kind in ("address", "place", *_STATUS_KINDS) or _REGION_HEADER.match(label)
                                  for kind, label in columns.values()):
        return None
    return columns


def _document_tables(parser_output: Mapping[str, Any]) -> list[tuple[int | None, list[list[str]]]]:
    """``(page, rows)`` of each facility table of a parsed Word document (a table row is one tab-separated line) or PDF
    (cells are pieces of text placed under the header's). Each row is its cells by column, header first."""

    blocks = [b for b in parser_output.get("text_blocks") or [] if isinstance(b, Mapping)]
    found: list[tuple[int | None, list[list[str]]]] = []
    if not any(isinstance(b.get("bounding_box"), Mapping) for b in blocks):
        table: list[list[str]] | None = None
        for block in blocks:
            for line in str(block.get("text") or "").split("\n"):
                cells = [" ".join(c.split()) for c in line.split("\t")]
                if len(cells) > 1 and _table_header(cells):
                    table = [cells]
                    found.append((None, table))
                elif table is not None and 1 < len(cells) <= len(table[0]):
                    table.append(cells)
                else:
                    table = None
        return found
    pages: dict[int, list[Mapping[str, Any]]] = {}
    for block in blocks:
        pages.setdefault(int(block.get("page_number") or 1), []).append(block)
    for page, on_page in sorted(pages.items()):
        rows = _visual_rows(on_page)
        at = 0
        while at < len(rows):
            header = rows[at]
            at += 1
            columns = _table_header([p[0] for p in header]) if len(header) > 1 else None
            if columns is None:
                continue
            table = [[p[0] for p in header]]
            name = next(i for i, (kind, _) in columns.items() if kind == "name")
            bottom = header[0][4]
            while at < len(rows):
                row = rows[at]
                height = row[0][4] - row[0][2]
                places = [_column_of(p, header) for p in row]
                if row[0][2] - bottom > _ROW_GAP * height or 0 in places or len(set(places)) != len(places):
                    break
                cells = ["" for _ in header]
                for place, piece in zip(places, row):
                    cells[place - 1] = piece[0]
                if name not in places and len(table) > 1:  # a cell's text wrapped onto a second line
                    table[-1] = [" ".join(filter(None, pair)) for pair in zip(table[-1], cells)]
                elif len(row) > 1:
                    table.append(cells)
                else:
                    break
                bottom = row[0][4]
                at += 1
            found.append((page, table))
    return found


def _years_in(line: str) -> set[str]:
    return {*_YEAR.findall(line), *(f"20{year}" for year in _SHORT_YEAR.findall(line))}


# A line about the factors used or about the base year says nothing of which year the list is. "Base Year Report 2023"
# names the document itself.
_BASE_YEAR = re.compile(r"\bbase(?:line)?[ _-]?year\b(?![ _-]*(?:report|inventory))")
_FACTOR_SET = re.compile(r"factors?\b|egrid|green-?e\b|\b(?:epa|hub|defra|desnz|gwps?|ipcc)\b")


# When a document was written or saved is not the year of its list ("Prepared March 2024", "Last updated 12/15/2024",
# "Facilities 2024-12-31.xlsx"), and neither is a street number. The date a period ends on is.
_FULL_DATE = r"(?<!\d)(?:(?:19|20)\d\d-\d\d-\d\d|\d{1,2}[/.-]\d{1,2}[/.-](?:(?:19|20)\d\d|\d\d))(?!\d)"
_WRITTEN_ON = re.compile(
    r"\b(?:prepared|updated|revised|printed|issued|generated|exported|created|saved|modified|reviewed|approved|compiled|dated?|"
    r"version)\b(?:(?!\b(?:for|inventory|year|period|ended|ending)\b|\d{4}).){0,40}?"
    rf"(?:{_FULL_DATE}|(?:\d{{1,2}} )?(?:\b(?:{_MONTH})\.? (?:\d{{1,2}}(?:st|nd|rd|th)?,? )?)?(?<!\d)(?:19|20)\d\d(?!\d))", re.I)
_DATE_ALONE = re.compile(
    rf"(?<!ended )(?<!ending )(?<!through )(?<!period )(?<!from )(?<! to )(?<!as of ){_FULL_DATE}", re.I)
_STREET_NUMBER = re.compile(
    r"\b(?:19|20)\d\d(?= +(?:[A-Z0-9][\w.']* +){1,3}(?i:street|st|avenue|ave|road|rd|boulevard|blvd|way|drive|dr|lane|ln|"
    r"parkway|pkwy|highway|hwy|court|ct|place|pl)\b)")


def _said(lines: Iterable[str]) -> list[str]:
    """The lines that can say which year a list is of, without their dates of writing and their street numbers."""

    return [_STREET_NUMBER.sub(" ", _DATE_ALONE.sub(" ", _WRITTEN_ON.sub(" ", line.replace("_", " "))))
            for line in lines if not _FACTOR_SET.search(key_of(line))]


def _speaks_of_another_year(lines: Iterable[str], inventory: Inventory) -> bool:
    """Whether any of these gives a year before the inventory's, or another reporting year."""

    return bool(inventory.years) and any(
        _of_another_year(line, inventory) or any(year < inventory.years[0] for year in _years_in(line)) for line in _said(lines))


def _gives_current(lines: Iterable[str], inventory: Inventory) -> bool:
    return any(_years_in(line) & set(inventory.years) for line in _said(lines))


def _of_earlier(lines: Iterable[str], inventory: Inventory) -> bool:
    """Whether these give a year before the inventory's, or another reporting year, and none of its years."""

    said = list(lines)
    return not _gives_current(said, inventory) and _speaks_of_another_year(said, inventory)


def _titles(lines: Iterable[str]) -> list[str]:
    return [line for line in lines if not _BASE_YEAR.search(key_of(line))]


def earlier_workbook(grid: Grid, file_name: str | None, inventory: Inventory) -> bool:
    """Whether a workbook is of an earlier year, by its file name or its facility sheets' own titles (the sheet's name and
    the lines of one cell above the table) and nothing else: another tab, a factor set or a base year says nothing."""

    titles: list[list[str]] = []
    for sheet in grid.sheets:
        above: list[str] = [sheet]
        for number in grid.rows(sheet):
            row = grid.row(sheet, number)
            if _wide_columns(row, sheet, True):
                titles.append(_titles(above))
                break
            if len(row) == 1:
                above.append(row[0].text)
    if titles and all(_of_earlier(lines, inventory) for lines in titles):
        return True
    return _of_earlier([file_name or ""], inventory) and not any(_gives_current(lines, inventory) for lines in titles)


def from_document(parser_output: Mapping[str, Any], document_id: str, file_name: str | None,
                  inventory: Inventory = Inventory(), is_list: bool = False) -> list[dict[str, Any]]:
    """The facilities of the facility tables written in a Word document or a PDF, read as a workbook's sheet is. Each row
    says it is a ``report``'s: ``facility_list`` takes such a row as a suggestion only. A document that speaks of another
    year anywhere, in a table cell or its file name too, gives nothing."""

    lines = [file_name or "", *(line for block in parser_output.get("text_blocks") or [] if isinstance(block, Mapping)
                                for line in str(block.get("text") or "").split("\n"))]
    if _speaks_of_another_year(_titles(lines), inventory):
        return []
    tables = _document_tables(parser_output)
    out: list[dict[str, Any]] = []
    for page, rows in tables:
        grid = Grid(document_id=document_id)
        for number, cells in enumerate(rows, start=1):
            for column, text in enumerate(cells, start=1):
                if text:
                    grid.add("", number, column, text)
        for entry in from_grid(grid, document_id, file_name, inventory, is_list):
            entry["source"].pop("source_reference", None)
            if page is not None and not entry.get("unread"):
                entry["source"]["source_reference"] = {"page_number": page}
            out.append({**entry, "report": True})
    return out
