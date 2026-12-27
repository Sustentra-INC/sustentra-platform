"""The company's facility list, read from the company's documents (PRO-121).

Claire (24 Dec): facilities only come from the company's document; the list is accepted as a whole and takes over
``settings.facilities`` then. A facility the company lists as out of scope is not in the list at all: it goes to the
"Regions or specific facilities excluded from organizational boundary" item.

Deterministic, no AI call. It reads only what is already there, in this order (rows are merged by facility name, the
first value found wins, account and meter numbers are joined):

1. facility list documents (``CT-GHG-FACSRCLIST``, ``CT-FACILITY-NAME``): the name, location and operating status of
   each extracted record (a rejected value is not read);
2. workbook tables: a header row with a facility or site name column and either an address column or a sheet named as a
   facility or site list;
3. only when neither gives a facility, the facilities the AI read of the summary documents named on the entity rows.

Leaving a facility out removes its emissions, so one is excluded only in three forms, and stays in the list (where the
reviewer sees it and can remove it) in every other case:

a. a status about the whole inventory ("In scope?" = No, "Status" = "Out of scope - sold") in a table with one row per
   facility that is about nothing else (``_SheetReader._status_table``);
b. a table directly under a heading that is only "Excluded facilities", "Sites out of scope" or the like, until the
   first blank row, one-cell row or new header;
c. a sheet whose whole name says the same.

Anything the documents disagree on stays too. A row of a table that cannot be read as a facility is counted
(``unread``), never dropped silently.

Pure functions; the caller (``api/methodology_review``) loads the documents.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from datetime import date
from typing import Any, NamedTuple

from backend.app.services import facility_identifiers as ids
from backend.app.services.calculation_lines import facility_anchor_id, slug
from backend.app.services.company_column.grid import Cell, Grid, from_parser_output

LIST_TYPES = ("CT-GHG-FACSRCLIST", "CT-FACILITY-NAME")
SOURCE_FIELDS = ("equipment_id", "equipment_type", "source_name", "fuel_type")  # a record about one source has one
DRAFT_KEY = "facilityDraft"  # the reviewer's edits of the suggested list, saved with Setup's settings
ACCEPTED_KEY = "facilityList"  # which suggested list was accepted (action-owned)
# The facility list's own cap in the engagement settings (not part of the 64 KB of the rest): about 860 bytes for each of
# 500 facilities; one with an address and a dozen account and meter numbers takes about 500. A save carries the list and
# the draft of a new one, and the proxy (Caddyfile) refuses a body over 1 MB, so the two together must stay under it.
MAX_LIST_BYTES = 420 * 1024
MAX_TEXT = 200

_NAME_HEADER = re.compile(r"^(?:facility or site|facility/site|facility|site|building)(?: name)?$")
_ADDRESS_HEADER = re.compile(r"\baddress\b|^location$")
_ACCOUNT_HEADER = re.compile(r"\b(?:account|acct)\b\.?\s*(?:number|no\.?|#|id)?s?$")
_METER_HEADER = re.compile(r"\bmeter\b\s*(?:number|no\.?|#|id)?s?$")
_REGION_HEADER = re.compile(r"^(?:e ?grid|grid)(?: (?:sub ?)?region)?(?: code)?$|^subregion$")
_SHARE_HEADER = re.compile(r"joint venture|\bjv\b|ownership|equity (?:share|interest|%)")
_LIST_SHEET = re.compile(r"^(?:list of )?(?:facilit(?:y|ies)|sites?)(?: (?:and sites?|list|register))?(?: list)?$")
_PERCENT = re.compile(r"^(\d{1,3}(?:\.\d+)?)\s*(%?)$")

# The inventory as a whole: "scope", "the organizational boundary", "the GHG inventory". Never "scope 3" or a year.
_WHOLE = (r"(?:the )?(?:(?:organi[sz]ational|org|ghg|inventory|reporting) )*(?:scope|boundary|inventory)")
# Headers matched whole (see ``_label``): a status; "yes" means in; "yes" means out. Any other header excludes nothing.
_STATUS_HEADER = re.compile(r"^(?:(?:(?:organi[sz]ational |inventory )?boundary|scope|inventory|inclusion|facility|site|"
                            r"operating|operational) )?status$|^in (?:or )?out of scope$|^included (?:or )?excluded$")
_IN_HEADER = re.compile(rf"^(?:is )?(?:(?:included?|inclusion)(?: in {_WHOLE})?|(?:in|within|inside) {_WHOLE}|scope|"
                        r"(?:organi[sz]ational |inventory )?boundary)$")
_OUT_HEADER = re.compile(rf"^(?:is )?(?:excluded?(?: from {_WHOLE})?|exclusion(?: status)?|out of {_WHOLE}|"
                         rf"outside {_WHOLE}|not in {_WHOLE})$")
_ABOUT_WHOLE = re.compile(r"\b(?:scope|boundary|inventory)\b")
# A cell that says out: the status alone, or with one of these whole reasons ("Excluded (leased out)").
_REASON = (r"(?:sold|divested|closed|not owned|leased out|no operational control|no financial control|de minimis)")
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
_WHEN = (rf"(?:,?\s*(?:in |on )?(?:(?:{_MONTH} (?:\d{{1,2}},? )?|\d{{1,2}} {_MONTH} )?(?:19|20)\d{{2}}|(?:19|20)\d{{2}}-\d{{2}}(?:-\d{{2}})?|"
         r"\d{1,2}/\d{1,2}/(?:\d{2}){1,2}))?")  # "sold 2024", "closed in June 2024", "divested 2024-06-30"
_WITH_REASON = rf"(?:\s*(?:[-–—:;,]\s*{_REASON}{_WHEN}|\(\s*{_REASON}{_WHEN}\s*\)))?\s*\.?$"
_OUT = re.compile(rf"^(?:out[ -]of[ -]{_WHOLE}|excluded?(?: from {_WHOLE})?|not included(?: in {_WHOLE})?|"
                  rf"not in {_WHOLE}|outside (?:of )?{_WHOLE}){_WITH_REASON}")
_SHORT_OUT = re.compile(rf"^out{_WITH_REASON}")  # under a header about scope or the boundary
_YES_OUT, _NO_OUT = re.compile(rf"^(?:yes|y|true){_WITH_REASON}"), re.compile(rf"^(?:no|n|false){_WITH_REASON}")
_IN = re.compile(rf"^(?:included?|in[ -]{_WHOLE}|within {_WHOLE}|inside {_WHOLE}|not excluded|part(?:ly|ial|ially))(?!\w)")
_YES, _NO = re.compile(r"^(?:yes|y|true)(?!\w)"), re.compile(r"^(?:no|n|false)(?!\w)")
# A table with one of these columns has a status about that (a source, a fuel, a utility), not about the facility. A
# column of account or meter numbers is an ordinary part of a facility list.
_OTHER_SUBJECT = re.compile(r"\b(?:sources?|fuels?|utilit(?:y|ies)|gas(?:es)?|categor(?:y|ies)|"
                            r"equipment|assets?|activit(?:y|ies)|energy|electricity|water|waste|steam|refrigerants?)\b")
# The only words a sheet name, or a title above the table, may have for the table's status to be about the inventory.
_SUBJECT_WORDS = frozenset((
    "facility facilities site sites list lists register of and the all in out scope boundary inventory organizational "
    "organisational ghg company reporting operating status included excluded year period fy").split())
_LEGAL_FORM = frozenset("inc incorporated llc ltd limited corp corporation co plc llp lp".split())
# A column that makes a table something other than a list of facilities: bills, usage by month, vehicles, sources, visits.
_NOT_A_LIST = re.compile(
    rf"\b{_MONTH}(?!\w)|\b(?:19|20)\d{{2}}\b|\bfy ?\d{{2}}|\b(?:month|year|quarter|period|due|visit|audit|inspection|usage|consumption|"
    r"quantity|qty|volume|amount|costs?|charges?|price|total|kwh|mwh|therms?|mmbtu|dth|ccf|mcf|gallons?|gal|lit(?:er|re)s?|lbs?|kg|"
    r"tons?|tonnes?|t?co2e?|emissions?|scope \d|factors?|sources?|equipment|assets?|boilers?|generators?|refrigerants?|fuels?|"
    r"vehicles?|vin|plate|driver|odometer|miles|km|make|model|invoice|bill|ticket|activit(?:y|ies)|categor(?:y|ies)|order)\b|"
    r"^units?(?: (?:id|no|number))?$|^date$|\b(?:start|end|read|statement|delivery|service) date\b")
_SHEET_NUMBER = re.compile(r"^sheet ?\d*$")

# Headings.
_PLACE = r"(?:facilit(?:y|ies)|sites?|locations?|buildings?|propert(?:y|ies))"
_PLACES = re.compile(r"\b(?:facilities|sites|locations|buildings|properties)\b")
_LISTED = r"(?:facilit(?:y|ies)|sites?)(?:(?: and | or |/| & )(?:facilit(?:y|ies)|sites?))*"
_LEFT_OUT = r"(?:excluded|out[ -]of[ -](?:scope|boundary))"
_OUT_HEADING = re.compile(rf"^(?:{_LEFT_OUT} {_LISTED}|{_LISTED} {_LEFT_OUT})\s*:?$")  # the whole heading or sheet name
_OUT_NAMED = re.compile(rf"^(?:{_LEFT_OUT} {_LISTED}|{_LISTED} {_LEFT_OUT})\s*[:\-–—]\s*(?!none\b|nil\b|n/a\b)[^\W\d]")
_HEADING_WORDS = frozenset((
    "facility facilities site sites location locations building buildings property properties list lists register table "
    "details information of the and or all our other operating operational active inactive closed open current former new "
    "owned leased rented managed included excluded in out not no non scope boundary inventory reporting company by for "
    "with joint venture ventures office offices manufacturing production distribution warehouse retail domestic "
    "international overseas").split())
_HEADING_NOUN = re.compile(r"\b(?:facilit(?:y|ies)|sites?|locations?|propert(?:y|ies)|buildings?) (?:list|register|table|details|information)\b")
_SAYS_IN = re.compile(r"\b(?:included|in[ -]scope|in[ -]boundary)\b")
_INCLUSION = re.compile(r"\bexclu|\binclu|\bscope\b|\bboundary\b")
_NOTE = re.compile(r"^(?:(?:notes?|source|legend|key|date|version|disclaimer)\s*:|\*|(?:prepared|reviewed|approved|updated|"
                   r"last updated|compiled) (?:by|on)\b|as of\b|page \d+(?: of \d+)?$|end of\b)")
_SENTENCE = re.compile(r"\b(?:is|are|was|were|has|have|been|will)\b")
_REMARK = re.compile(r"\b(?:emissions?|sources?|scope \d|method)\b")
_TOTAL = re.compile(r"^(?:total|totals|grand total)\s*:?$")
# Not a facility's name, unless the row has an address, an account or a meter.
_SUM_ROW = re.compile(rf"^sub[ -]?totals?\b|\b(?:sub[ -]?)?totals?\s*:?$|^total (?:number of )?{_PLACE}\b|^total \(|"
                      r"^(?:average|count|sum)\s*:?$")
_PLACEHOLDER = re.compile(r"^(?:n/?a|tbd|tbc|none|nil|various|confidential|see notes?|[-–—]+)\.?$|^(?:copyright\b|©)")
# The column names of another kind of table: two of them in a row end the facility table above.
_OTHER_HEADERS = frozenset((
    "month year date period quarter fuel usage consumption quantity amount unit units cost kwh mwh therms mmbtu source "
    "category supplier vendor invoice activity description contact email phone role version vehicle distance value").split()) | {
    "fuel type", "emission source", "source type", "start date", "end date", "service period", "vehicle type"}


def key_of(name: Any) -> str:
    return " ".join(str(name or "").split()).casefold()


def _clean(value: Any) -> str:
    return " ".join(str(value or "").split())[:MAX_TEXT]


def _row(name: str, source: Mapping[str, Any], *, address: str = "", accounts: Iterable[str] = (),
         meters: Iterable[str] = (), jv: float | None = None, excluded: bool = False) -> dict[str, Any]:
    return {"name": name, "address": address, "accounts": list(accounts), "meters": list(meters), "jv": jv,
            "excluded": excluded, "source": dict(source)}


# --- what a cell says ----------------------------------------------------------------------------------------------
OUT, IN = "out", "in"
UNREAD = {"unread": True}  # stands in the rows for one that could not be read as a facility


def _header_says(header: str, value: str) -> str | None:
    """What a cell says about the facility and the whole inventory: ``OUT`` only when it is clear and its header is on
    the whitelist, ``IN`` under any header, None when it says nothing about it."""

    label, text = _label(header), key_of(value)
    listed = _STATUS_HEADER.match(label) or _IN_HEADER.match(label) or _OUT_HEADER.match(label)
    short = bool(_ABOUT_WHOLE.search(label))
    if _IN.match(text) or (short and text == "in"):
        return IN
    if listed and (_OUT.match(text) or (short and _SHORT_OUT.match(text))):
        return OUT
    if _STATUS_HEADER.match(label) or not (listed or short):
        return None
    if "exclu" in label or label.startswith(("out", "not", "is out", "is not")):
        yes, out = _NO, _YES_OUT
    else:
        yes, out = _YES, _NO_OUT
    if yes.match(text):
        return IN
    if listed and out.match(text):
        return OUT
    # Under a yes/no header, anything else that is written ("No - data requested", "Scope 3") is not clear: it stays in.
    return IN if listed and text else None


def _label(header: str) -> str:
    """A header as compared: "In-scope? (Y/N)" is "in scope"."""

    text = re.sub(r"\(?\b(?:y|yes|true)\s*/\s*(?:n|no|false)\b\)?", " ", key_of(header))
    return " ".join(re.sub(r"[^\w]+", " ", text).split())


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


def _about_inventory(text: str, inventory: Inventory) -> bool:
    """Whether a title or sheet name says nothing but that this is the company's facility list for the reporting year
    ("Facility list", "Sheet1", "Acme Foods, Inc. Facility List 2025")."""

    label = _label(text)
    if _SHEET_NUMBER.match(label):
        return True
    known = _SUBJECT_WORDS | {*inventory.years, *(f"fy{y}" for y in inventory.years)}
    if inventory.company and re.search(rf"\b{re.escape(inventory.company)}\b", label):
        label = re.sub(rf"\b{re.escape(inventory.company)}\b", " ", label)
        known |= _LEGAL_FORM
    return all(w in known for w in label.split())


# --- extracted records ---------------------------------------------------------------------------------------------
def _field_value(record: Any, name: str) -> tuple[str, Any]:
    found = record.fields.get(name)
    if found is None or found.status == "rejected":
        return "", None
    value = found.value if found.value is not None else found.extracted
    return _clean(value), found


def from_records(docs: Iterable[Any]) -> list[dict[str, Any]]:
    """``docs``: the Evidence tree's loaded documents (``document_id``, ``document``, ``canonical_type_id``,
    ``records``)."""

    out: list[dict[str, Any]] = []
    for doc in docs:
        if doc.canonical_type_id not in LIST_TYPES:
            continue
        # A record of one source, or one of several for a facility, has a status about that, not about the facility.
        named = Counter(key_of(_field_value(r, "facility_name")[0]) for r in doc.records)
        for record in doc.records:
            name, found = _field_value(record, "facility_name")
            address, _ = _field_value(record, "location")
            if not name:
                raw = record.fields.get("facility_name")
                if address and (raw is None or raw.status != "rejected"):  # a reviewer's rejection is not a gap
                    out.append(dict(UNREAD))
                continue
            status, _ = _field_value(record, "operating_status")
            out.append(_row(name, {"document_id": str(doc.document_id), "file_name": doc.document.get("file_name"),
                                   "quote": name, "source_reference": found.source_reference},
                            address=address,
                            excluded=_header_says("operating status", status) == OUT and named[key_of(name)] == 1
                            and not any(_field_value(record, f)[0] for f in SOURCE_FIELDS)))
    return out


# --- workbook tables -----------------------------------------------------------------------------------------------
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


def _header(row: Sequence[Cell], sheet: str) -> dict[str, list[int]] | None:
    """The columns of a facility table's header: a facility name with an address, or on a sheet named as a facility list,
    or in a table that is nothing but a list of facilities (``_is_list``)."""

    columns: dict[str, list[int]] = {}
    for cell in row:
        label = key_of(cell.text).rstrip(":*")
        for kind, pattern in (("name", _NAME_HEADER), ("address", _ADDRESS_HEADER), ("account", _ACCOUNT_HEADER),
                              ("meter", _METER_HEADER), ("share", _SHARE_HEADER)):
            if pattern.search(label):
                columns.setdefault(kind, []).append(cell.column)
                break
    if "name" not in columns or ("address" not in columns and not _LIST_SHEET.match(key_of(sheet))
                                 and not _OUT_HEADING.match(key_of(sheet)) and not _is_list(row)):
        return None
    return columns


def _is_list(row: Sequence[Cell]) -> bool:
    """Whether a header row is a facility list's: a facility name, at least one of an address, an account, a meter, a grid
    region, an ownership share or a status, and no column about bills, usage, vehicles or sources."""

    named = said = False
    for cell in row:
        text, label = key_of(cell.text).rstrip(":*"), _label(cell.text)
        if _NAME_HEADER.match(text):
            named = True
        elif any(p.search(text) for p in (_ADDRESS_HEADER, _ACCOUNT_HEADER, _METER_HEADER, _SHARE_HEADER)) or any(
                p.match(label) for p in (_REGION_HEADER, _STATUS_HEADER, _IN_HEADER, _OUT_HEADER)):
            said = True
        elif _NOT_A_LIST.search(label):
            return False
    return named and said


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


def reads_as_list(parser_output: Mapping[str, Any] | None) -> bool:
    """Whether a workbook or CSV is the company's facility list and nothing else: every sheet with a table has a facility
    list's header (``_is_list``) and names a facility, and no other kind of table."""

    if not isinstance(parser_output, Mapping):
        return False
    grid, found = grid_of(parser_output), False
    for sheet in grid.sheets:
        rows = [grid.row(sheet, n) for n in grid.rows(sheet)]
        if all(len(row) == 1 for row in rows):
            continue  # notes
        if not any(_is_list(row) for row in rows) or any(not _is_list(row) and _other_table(row) for row in rows):
            return False
        found = found or any(not r.get("unread") for r in _SheetReader(grid, sheet, "", None).read())
    return found


def _other_heading(text: str) -> bool:
    """A heading of a list of places: "Operating facilities", "Facility list", "Included and excluded sites"."""

    label = key_of(text)
    places = bool(_PLACES.search(label))
    if places and _INCLUSION.search(label):
        return True
    words = re.findall(r"[^\W\d]+", label)
    return bool(words) and (places or bool(_HEADING_NOUN.search(label))) and all(w in _HEADING_WORDS for w in words)


def _other_table(row: Sequence[Cell]) -> bool:
    """Whether a row is the header of another kind of table (a facility table's header is recognised before this)."""

    labels = [re.sub(r"\s*\(.*\)$", "", key_of(c.text)).rstrip(":*") for c in row]
    known = sum(1 for label in labels if label in _OTHER_HEADERS)
    return known >= 2 or (known == 1 and any(_NAME_HEADER.match(label) for label in labels))


class _SheetReader:
    """One sheet, read top to bottom: the table and the excluded section a row is in, and the facility it names."""

    def __init__(self, grid: Grid, sheet: str, document_id: str, file_name: str | None,
                 inventory: Inventory = Inventory()) -> None:
        self.inventory = inventory
        self.grid, self.sheet, self.document_id, self.file_name = grid, sheet, document_id, file_name
        self.numbers = grid.rows(sheet)
        self.columns: dict[str, list[int]] | None = None
        self.labels: dict[int, str] = {}
        self.sheet_out = bool(_OUT_HEADING.match(key_of(sheet)))
        self.section = False  # directly under a heading of excluded facilities, or in the table it opened
        self.under = False  # the row above is that heading
        self.titles: list[str] = []  # what is written above the table
        self.status_table = False
        self.by_status: list[dict[str, Any]] = []  # the table's rows whose status says out
        self.names: Counter[str] = Counter()  # the table's facility names
        self.last = 0  # the last row with something in it
        self.out: list[dict[str, Any]] = []

    def read(self) -> list[dict[str, Any]]:
        for index, number in enumerate(self.numbers):
            self._row(self.grid.row(self.sheet, number), number - self.last - 1 if self.last else 0, index)
            self.last = number
        self._close()
        return self.out

    def _close(self) -> None:
        """The end of a table: its statuses count only when it has one row for each facility."""

        for row in self.by_status:
            row["excluded"] = row["excluded"] or max(self.names.values()) == 1
        self.columns, self.by_status, self.names = None, [], Counter()

    def _unread(self) -> None:
        self.out.append(dict(UNREAD))

    def _row(self, row: Sequence[Cell], blank: int, index: int) -> None:
        under, self.under = self.under and blank == 0, False
        found = _header(row, self.sheet)
        self.section = self.section and blank == 0 and (len(row) > 1 or under) and (found is None or under)
        if found:
            self._open(found, row, blank, index)
        elif len(row) == 1:
            self.section = False
            self._single(row[0], blank, index)
        elif self.columns is None:
            self.titles += [c.text for c in row]
        elif _other_table(row):
            self._close()
        else:
            self._facility(row)

    def _open(self, columns: dict[str, list[int]], row: Sequence[Cell], blank: int, index: int) -> None:
        self._close()
        self.columns, self.labels = columns, {c.column: c.text for c in row}
        numbers = {c for kind in ("account", "meter") for c in columns.get(kind, [])}
        self.status_table = (all(_about_inventory(t, self.inventory) for t in (self.sheet, *self.titles)) and not any(
            _OTHER_SUBJECT.search(_label(c.text)) for c in row if c.column not in numbers))
        self.titles = []

    def _single(self, cell: Cell, blank: int, index: int) -> None:
        text = key_of(cell.text)
        self.titles.append(cell.text)
        if _OUT_HEADING.match(text):
            self.section = self.under = True
            return
        if _SAYS_IN.search(text):  # the sheet's name and what is written in it disagree
            self.sheet_out = False
        following = self.grid.row(self.sheet, self.numbers[index + 1]) if index + 1 < len(self.numbers) else []
        title = self.columns is None or (blank >= 1 and _header(following, self.sheet) is not None)
        if _OUT_NAMED.match(text) or _OUT.match(text):  # "Excluded sites: Reno Depot", or "Out of scope" by itself
            self._unread()
        elif _TOTAL.match(text) or _NOTE.match(text):
            pass
        elif title or _other_heading(text):
            if self.columns is not None and not _other_heading(text):
                self._unread()
        else:
            said = re.sub(r"\s*\(.*\)$", "", text)  # "Reno site (excluded from Scope 3)" is a name with a remark after it
            if (_REMARK.search(said) and _INCLUSION.search(said)) or (len(said.split()) >= 5 and _SENTENCE.search(said)):
                self._unread()
            else:
                self._facility([cell])

    def _facility(self, row: Sequence[Cell]) -> None:
        assert self.columns is not None
        columns, cells = self.columns, {c.column: c for c in row}
        name_cell = next((cells[c] for c in columns["name"] if c in cells), None)
        placed = any(c in cells for kind in ("address", "account", "meter") for c in columns.get(kind, []))
        text = key_of(name_cell.text) if name_cell else ""
        if name_cell is None:
            self.titles += [c.text for c in row]  # a group header has no name either
        if name_cell is None or _PLACEHOLDER.match(text) or (len(row) > 1 and _OUT_HEADING.match(text)):
            if placed:  # an address with no name
                self._unread()
            return
        if _TOTAL.match(text) or (_SUM_ROW.search(text) and not placed):
            return
        name = _clean(name_cell.text)
        address = ", ".join(_clean(cells[c].text) for c in columns.get("address", []) if c in cells)[:MAX_TEXT]
        jv = next((s for s in (_share(cells.get(c)) for c in columns.get("share", [])) if s is not None), None)
        own = {name_cell.column, *columns.get("address", [])}
        said = {_header_says(self.labels.get(c.column, ""), c.text) for c in row if c.column not in own}
        found = _row(
            name, {"document_id": self.document_id, "file_name": self.file_name, "quote": name,
                   "source_reference": {"sheet_name": self.sheet or None, "cell_or_range": name_cell.ref}},
            address=address,
            accounts=[n for c in columns.get("account", []) if c in cells for n in _numbers(cells[c].text)],
            meters=[n for c in columns.get("meter", []) if c in cells for n in _numbers(cells[c].text)],
            jv=jv, excluded=(self.section or self.sheet_out) and IN not in said)
        self.names[text] += 1
        if self.status_table and OUT in said and IN not in said:
            self.by_status.append(found)
        self.out.append(found)


def from_grid(grid: Grid, document_id: str, file_name: str | None,
              inventory: Inventory = Inventory()) -> list[dict[str, Any]]:
    """The facility rows of a workbook's facility tables, and an ``UNREAD`` for each row that could not be read."""

    return [row for sheet in grid.sheets for row in _SheetReader(grid, sheet, document_id, file_name, inventory).read()]


# --- the AI read's entity rows (names only) -------------------------------------------------------------------------
def from_entities(records: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for key, record in records.items():
        suggestion = record.get("suggestion")
        if not str(key).startswith("entity:") or record.get("removed") or not isinstance(suggestion, Mapping):
            continue
        value = suggestion.get("value")
        if not isinstance(value, Mapping):
            continue
        source = {k: suggestion.get(k) for k in ("document_id", "file_name", "quote", "source_reference")}
        out += [_row(_clean(n), source) for n in value.get("facilities") or [] if _clean(n)]
    return out


# --- the suggested list ---------------------------------------------------------------------------------------------
def _slug(name: str) -> str:
    """The name in an id. One cut short, or with nothing usable in it, ends in a hash of the whole name."""

    full = re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-")
    if full and len(full) <= 40:
        return full
    return f"{full[:40].strip('-')}-{_hash(name)}".strip("-")


def _hash(name: str) -> str:
    return hashlib.sha256(name.encode()).hexdigest()[:8]


def _match(keys: Sequence[str], existing: Sequence[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    """The existing facility of each listed one: by the name its document gave it (``listKey``), else by its name. An
    existing facility is matched once."""

    out: dict[str, Mapping[str, Any]] = {}
    used: set[int] = set()
    for field in ("listKey", "name"):
        by: dict[str, int] = {}
        for i, facility in enumerate(existing):
            if i not in used and facility.get(field):
                by.setdefault(key_of(facility[field]), i)
        for key in keys:
            if key not in out and key in by:
                out[key] = existing[by[key]]
                used.add(by[key])
    return out


def _ids(keys: Sequence[str], matched: Mapping[str, Mapping[str, Any]],
         existing: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """Each listed facility's id: a matched one keeps the id its placements are stored under; a new one is made from its
    name, never one an existing facility has, and the same whatever order the documents list them in."""

    out: dict[str, str] = {}
    taken = {slug(facility_anchor_id(dict(f))) for f in existing}
    given: set[str] = set()
    for key in keys:
        if key in matched and (anchor := facility_anchor_id(dict(matched[key]))) not in given:
            out[key] = anchor
            given.add(anchor)
    new = [k for k in keys if k not in out]
    bases = Counter(f"facility-{_slug(k)}" for k in new)
    for key in new:
        base = facility_id = f"facility-{_slug(key)}"
        if bases[base] > 1 or base in taken:
            facility_id = f"{base}-{_hash(key)}"
        n = 1
        while facility_id in taken:
            n += 1
            facility_id = f"{base}-{_hash(key)}-{n}"
        taken.add(facility_id)
        out[key] = facility_id
    return out


def size_of(facilities: Any) -> int:
    return len(json.dumps(facilities))


def suggest(records: Sequence[dict[str, Any]], tables: Sequence[dict[str, Any]], entities: Sequence[dict[str, Any]],
            existing: Sequence[Mapping[str, Any]], unread_documents: Sequence[Mapping[str, Any]] = ()) -> dict[str, Any]:
    """``{signature, facilities, excluded, unread, unread_documents, documents, names_only}``. A suggested facility that
    matches an existing one by name keeps its id (placements survive), a name the reviewer gave it, and what the document
    does not give (grid region, shares, numbers, codes). ``unread``: rows of the documents' lists that could not be read;
    ``unread_documents``: the workbooks that could not be (``{document_id, file_name, is_list}``); ``documents``: the ids of
    the documents that gave a facility; ``names_only``: no document lists one, the names are the entity rows'."""

    listed_rows = [*records, *tables]
    unread = sum(1 for r in listed_rows if r.get("unread"))
    listed_rows = [r for r in listed_rows if not r.get("unread")]
    merged: dict[str, dict[str, Any]] = {}
    for row in listed_rows or list(entities):
        key = key_of(row["name"])
        if key not in merged:
            merged[key] = {**row, "accounts": list(row["accounts"]), "meters": list(row["meters"])}
            continue
        kept = merged[key]
        kept["address"] = kept["address"] or row["address"]
        kept["jv"] = kept["jv"] if kept["jv"] is not None else row["jv"]
        kept["excluded"] = kept["excluded"] and row["excluded"]  # out only when no row has it in
        for numbers in ("accounts", "meters"):
            kept[numbers] += [n for n in row[numbers] if n not in kept[numbers]]
    excluded = [{"name": r["name"], "source": r["source"]} for r in merged.values() if r["excluded"]]

    listed = {k: r for k, r in merged.items() if not r["excluded"]}
    matched = _match(list(listed), existing)
    ids_of = _ids(list(listed), matched, existing)
    facilities: list[dict[str, Any]] = []
    for key, row in listed.items():
        old = matched.get(key) or {}
        entry: dict[str, Any] = {k: old[k] for k in ("gridRegion", "sharePct", "jointVenturePct", "codes",
                                                     ids.KINDS[ids.ACCOUNT][0], ids.KINDS[ids.METER][0],
                                                     "address") if old.get(k) not in (None, "", [])}
        # A name that is not the one the document gave is the reviewer's.
        renamed = old.get("listKey") and str(old.get("name") or "").strip() and key_of(old["name"]) != old["listKey"]
        entry.update({"facilityId": ids_of[key], "name": old["name"] if renamed else row["name"], "listKey": key,
                      "source": row["source"]})
        if row["address"]:
            entry["address"] = row["address"]
        for kind, numbers in ((ids.ACCOUNT, row["accounts"]), (ids.METER, row["meters"])):
            if numbers:
                entry[ids.KINDS[kind][0]] = numbers[:ids.MAX_PER_FACILITY]
        if row["jv"] is not None and math.isfinite(row["jv"]):
            if old.get("sharePct") is not None and old.get("sharePct") == old.get("jointVenturePct"):
                entry["sharePct"] = row["jv"]  # the share was the joint venture's %, which the document now changes
            entry["jointVenturePct"] = row["jv"]
        facilities.append(entry)
    # What the documents say (never ids or reviewer values): a new signature means the list is suggested again.
    said = sorted([k, r["address"], sorted(r["accounts"]), sorted(r["meters"]), r["jv"], r["excluded"]]
                  for k, r in merged.items())
    signature = hashlib.sha256(json.dumps(said).encode()).hexdigest()[:16]
    return {"signature": signature, "facilities": facilities, "excluded": excluded, "unread": unread,
            "unread_documents": [dict(d) for d in unread_documents],
            "documents": sorted({str(r["source"].get("document_id")) for r in listed_rows}),
            "names_only": bool(facilities) and not listed_rows}


def _as_stored(facilities: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Facilities as an Accept stores them: without where they were read and without empty fields."""

    return [{k: v for k, v in f.items() if k != "source" and v not in (None, "", [])} for f in facilities]


def draft_of(settings: Mapping[str, Any] | None, signature: str) -> list[dict[str, Any]] | None:
    """The saved edits of the suggested list with this signature, or None."""

    draft = (settings or {}).get(DRAFT_KEY)
    if not isinstance(draft, Mapping) or draft.get("signature") != signature:
        return None
    return [f for f in draft.get("facilities") or [] if isinstance(f, dict)]


def differs_from_draft(facilities: Sequence[Mapping[str, Any]], settings: Mapping[str, Any] | None,
                       signature: str) -> bool:
    """Whether the facilities a page accepts are not the saved edits: someone else changed them since it loaded."""

    draft = draft_of(settings, signature)
    return draft is not None and _as_stored(draft) != _as_stored(facilities)


def view(suggestion: Mapping[str, Any], settings: Mapping[str, Any] | None) -> dict[str, Any]:
    """The list as the page shows it: ``suggest`` with its ``state``, the names of the workbooks that could not be read
    (``unread_documents``) and of those that hold back an updated list (``blocked_by``), ``too_large`` (what waits for
    Accept is over the cap) and ``all_excluded`` (the documents now exclude every accepted facility)."""

    accepted = accepted_of(settings)
    listed = draft_of(settings, str(suggestion["signature"])) or suggestion["facilities"]
    held = {str(d["document_id"]) for d in blocking(suggestion, settings)}
    names = {key_of(e["name"]) for e in suggestion["excluded"]}
    current = [f for f in (settings or {}).get("facilities") or [] if isinstance(f, dict)]
    return {**{k: v for k, v in suggestion.items() if k != "documents"},
            "state": state_of(suggestion, settings),
            "unread_documents": [d["file_name"] for d in suggestion["unread_documents"] if d["document_id"] not in held],
            "blocked_by": [d["file_name"] for d in suggestion["unread_documents"] if d["document_id"] in held],
            "too_large": size_of(_as_stored(listed)) > MAX_LIST_BYTES,
            "all_excluded": accepted is not None and bool(current) and not suggestion["facilities"] and all(
                key_of(f.get("listKey") or f.get("name")) in names for f in current)}


def blocking(suggestion: Mapping[str, Any], settings: Mapping[str, Any] | None) -> list[Mapping[str, Any]]:
    """The unreadable workbooks that hold back an updated list once one is accepted: a facility list, or one that gave a
    facility to the accepted list. What the other documents say is not the whole list until they are read."""

    accepted = accepted_of(settings)
    if accepted is None:
        return []
    gave = {str(d) for d in accepted.get("documents") or []}
    return [d for d in suggestion.get("unread_documents") or [] if d.get("is_list") or str(d["document_id"]) in gave]


def accepted_of(settings: Mapping[str, Any] | None) -> Mapping[str, Any] | None:
    """The stored record of the list's Accept, or None when no list has been accepted."""

    accepted = (settings or {}).get(ACCEPTED_KEY)
    return accepted if isinstance(accepted, Mapping) and accepted else None


def state_of(suggestion: Mapping[str, Any], settings: Mapping[str, Any] | None) -> str:
    """``pending`` (the company's list waits for Accept), ``accepted`` or ``none`` (no document lists a facility and none
    was accepted). An accepted list stands while its documents are gone or cannot be read."""

    accepted = accepted_of(settings)
    if accepted is not None and (
            not suggestion.get("facilities") or blocking(suggestion, settings)
            or accepted.get("signature") == suggestion["signature"]
            or (suggestion.get("names_only") and not accepted.get("names_only"))):
        return "accepted"
    return "pending" if suggestion.get("facilities") else "none"


NOT_SAVED = "The facility list changed after you opened it, so your facility changes were not saved."
_FIXED = ("facilityId", "name", "listKey")  # of an accepted facility: only Accept changes them


def merge_save(sent: Mapping[str, Any], stored: Mapping[str, Any] | None, user_id: str) -> tuple[dict[str, Any], bool]:
    """The settings of a save with the facility list it leaves, and whether facility changes in it were not taken.

    ``facilities`` and ``facilityDraft`` are sent only by a page that edited them: without them the stored ones stay.
    Once a list is accepted no save adds, removes or renames a facility. A save made from that list (it carries the same
    ``facilityList``) changes the fields it sends, matched by id (null clears one); any other was prepared before the
    Accept, and its facility changes are not taken. A draft is not taken when someone else saved one the page has not
    seen (``was``: the ``rev`` of the draft it had)."""

    before = stored or {}
    out = {k: v for k, v in sent.items() if k not in ("facilities", DRAFT_KEY, ACCEPTED_KEY)}
    out.update({k: before[k] for k in ("facilities", DRAFT_KEY, ACCEPTED_KEY) if k in before})
    accepted = accepted_of(before)
    old_page = accepted is not None and sent.get(ACCEPTED_KEY) != accepted
    missed = False
    if "facilities" in sent:
        if accepted is None:
            out["facilities"] = sent["facilities"]
        else:
            current = [f for f in before.get("facilities") or [] if isinstance(f, dict)]
            edits = {} if old_page else {
                str(f["facilityId"]): {k: v for k, v in f.items() if k not in _FIXED}
                for f in sent["facilities"] if isinstance(f, dict) and f.get("facilityId")}
            out["facilities"] = [
                {k: v for k, v in {**f, **edits.get(str(f.get("facilityId")), {})}.items() if v is not None}
                for f in current]
            missed = old_page and sent["facilities"] != current
    if DRAFT_KEY in sent:
        draft, saved = sent[DRAFT_KEY], before.get(DRAFT_KEY) or {}
        other = saved.get("by") not in (None, user_id) and (draft or {}).get("was") != saved.get("rev")
        if old_page or other:
            missed = missed or bool(draft)
        elif draft is None:
            out.pop(DRAFT_KEY, None)
        else:
            kept = {k: v for k, v in draft.items() if k in ("signature", "facilities")}
            rev = hashlib.sha256(json.dumps(kept, sort_keys=True).encode()).hexdigest()[:16]
            out[DRAFT_KEY] = {**kept, "by": user_id, "rev": rev}
    return out, missed
