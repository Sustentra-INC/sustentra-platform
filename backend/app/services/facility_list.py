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

Leaving a facility out removes its emissions, so it is excluded only when the document says so about that facility and
the inventory as a whole: a clear status under a header that is, as a whole, about scope or the boundary; a heading or
sheet name that is, as a whole, "Excluded sites" or the like; or "(excluded)" after its name. Anything about one scope,
one year or one source, and anything the documents disagree on, leaves it in the list for the reviewer. A row of a
table that cannot be read as a facility is counted (``unread``), never dropped silently.

Pure functions; the caller (``api/methodology_review``) loads the documents.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from backend.app.services import facility_identifiers as ids
from backend.app.services.calculation_lines import facility_anchor_id, slug
from backend.app.services.company_column.grid import Cell, Grid

LIST_TYPES = ("CT-GHG-FACSRCLIST", "CT-FACILITY-NAME")
DRAFT_KEY = "facilityDraft"  # the reviewer's edits of the suggested list, saved with Setup's settings
ACCEPTED_KEY = "facilityList"  # which suggested list was accepted (action-owned)
# The facility list's own cap in the engagement settings (not part of the 64 KB of the rest): about 860 bytes for each of
# 500 facilities; one with an address and a dozen account and meter numbers takes about 500. A save carries the list and
# the draft of a new one, and the proxy (Caddyfile) refuses a body over 1 MB, so the two together must stay under it.
MAX_LIST_BYTES = 420 * 1024
MAX_TEXT = 200
MAX_HEADING = 80

_NAME_HEADER = re.compile(r"^(?:facility or site|facility/site|facility|site|building)(?: name)?$")
_ADDRESS_HEADER = re.compile(r"\baddress\b|^location$")
_ACCOUNT_HEADER = re.compile(r"\b(?:account|acct)\b\.?\s*(?:number|no\.?|#|id)?s?$")
_METER_HEADER = re.compile(r"\bmeter\b\s*(?:number|no\.?|#|id)?s?$")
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
# A status that says out (or in) from its first word.
_OUT_WORDS = (rf"(?:out[ -]of[ -]{_WHOLE}|excluded?(?: from {_WHOLE})?|not included(?: in {_WHOLE})?|"
              rf"not in {_WHOLE}|outside (?:of )?{_WHOLE})")
_OUT = re.compile(rf"^{_OUT_WORDS}(?!\w)")
_IN = re.compile(rf"^(?:included?|in[ -]{_WHOLE}|within {_WHOLE}|inside {_WHOLE}|not excluded|part(?:ly|ial|ially)\b.*)(?!\w)")
_YES, _NO = re.compile(r"^(?:yes|y|true)(?!\w)"), re.compile(r"^(?:no|n|false)(?!\w)")
# What may follow a clear "out": nothing, or a reason. A reason that narrows it (one scope, one source, one year, for a
# time, not decided yet, a pointer elsewhere) makes it unclear.
_REASON = re.compile(r"^(?:[-–—:;,.(\[]|(?:because|due to|as|since)\b)")
_NARROWS = re.compile(
    r"\bscope\b|\bonly\b|\bpart(?:ly|ial|ially)?\b|\bexcept|\bunless\b|\bsome\b|\buntil\b|\bpending\b|\bproposed\b|"
    r"\btb[cd]\b|\bto be\b|\bconfirm|\breview|\bdraft\b|\binclud|\bemissions?\b|\bsources?\b|\bgas\b|\belectric|\bsteam\b|"
    r"\brefrigerant|\bfuels?\b|\bfleet\b|\bvehicles?\b|\bgenerators?\b|\bsee\b|\brefer\b|\bappendix\b|\blisted\b|\bshown\b|"
    r"\bnone\b|\bnil\b|\bn/a\b|\?|^(?:from|after|before|effective|as of)\b|^(?:fy|cy|year)?\W*\d{2,4}\b")
_SCOPES = re.compile(r"\bscopes?\s*((?:[123]\b(?:\s*(?:,|&|and|\+|/|-|–)\s*)*)+)")
_YEAR = re.compile(r"^(?:fy|cy)?\s*\d{4}(?: inventory)?$")
# A table with a row for each source or piece of equipment: its status is about that, not about the facility.
_SOURCE_HEADER = re.compile(r"^(?:(?:emissions?|excluded) )?source(?: name| type| category)?$|^equipment(?: name| type)?$|"
                            r"^asset$|^emission (?:unit|category)$|^activity$")

# Headings (and sheet names), matched whole.
_PLACE = r"(?:facilit(?:y|ies)|sites?|locations?|buildings?|propert(?:y|ies))"
_PLACES = re.compile(r"\b(?:facilities|sites|locations|buildings|properties)\b")
_OUT_HEADING = re.compile(
    rf"^(?:list of |the |all )?(?:(?:excluded|out[ -]of[ -](?:scope|boundary)) {_PLACE}(?:(?: and | or |/| & ){_PLACE})*"
    rf"(?: (?:list|table|register))?|{_PLACE}(?:(?: and | or |/| & ){_PLACE})* (?:(?:that|which) are )?{_OUT_WORDS}|"
    rf"(?:facility|site) exclusions)(?!\w)")
_NUMBERING = re.compile(r"^(?:(?:table|section|appendix|schedule|part)\s+[\w.]+\s*[:.\-–—]\s*|\d+(?:\.\d+)*[.)]\s*|[a-z][.)]\s*)")
_COUNT = re.compile(r"\s*\(\s*[1-9]\d*\s*\)")
_HEADING_WORDS = frozenset((
    "facility facilities site sites location locations building buildings property properties list lists register table "
    "details information of the and or all our other operating operational active inactive closed open current former new "
    "owned leased rented managed included excluded in out not no non scope boundary inventory reporting company by for "
    "with joint venture ventures office offices manufacturing production distribution warehouse retail domestic "
    "international overseas").split())
_HEADING_NOUN = re.compile(r"\b(?:facilit(?:y|ies)|sites?|locations?|propert(?:y|ies)|buildings?) (?:list|register|table|details|information)\b")
_CONTRADICTS = re.compile(r"\b(?:included|in[ -]scope|in[ -]boundary|within|operating|active|current)\b")
_INCLUSION = re.compile(r"\bexclu|\binclu|\bscope\b|\bboundary\b")
_NOTE = re.compile(r"^(?:(?:notes?|source|legend|key|date|version|disclaimer)\s*:|\*|(?:prepared|reviewed|approved|updated|"
                   r"last updated|compiled) (?:by|on)\b|as of\b|page \d+(?: of \d+)?$|end of\b)")
_SENTENCE = re.compile(r"\b(?:is|are|was|were|has|have|been|will)\b")
_REMARK = re.compile(r"\b(?:emissions?|sources?|scope \d|method)\b")
_TOTAL = re.compile(r"^(?:total|totals|grand total)\s*:?$")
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


def _out_with(rest: str) -> str | None:
    """``OUT`` when nothing, or only a reason, follows the words that say so."""

    rest = rest.strip()
    if rest in ("", "."):
        return OUT
    body = rest.strip("-–—:;,.()[] ")
    if not _REASON.match(rest) or "?" in rest or _NARROWS.search(body) or (body and not re.search(r"[^\W\d]", body)):
        return None
    return OUT


def _says(value: str, yes: str | None = None, short: bool = False) -> str | None:
    """Whether a status cell says in or out, or None when it is not clear. ``yes``: what "yes" means under its header.
    ``short``: a bare "in" or "out" counts (a header about scope or the boundary)."""

    text = key_of(value)
    if found := _OUT.match(text):
        return _out_with(text[found.end():])
    if _IN.match(text):
        return IN
    if short and text in (IN, OUT):
        return text
    if yes and (found := (_YES if yes == OUT else _NO).match(text)):
        return _out_with(text[found.end():])
    if yes and (_NO if yes == OUT else _YES).match(text):
        return IN
    return None


def _label(header: str) -> str:
    """A header as compared: "In-scope? (Y/N)" is "in scope"."""

    text = re.sub(r"\(?\b(?:y|yes|true)\s*/\s*(?:n|no|false)\b\)?", " ", key_of(header))
    return " ".join(re.sub(r"[^\w]+", " ", text).split())


def _header_says(header: str, value: str) -> str | None:
    """What a cell says under its header. Out only under a header on the whitelist; in under any header."""

    label = _label(header)
    if _STATUS_HEADER.match(label):
        return _says(value, None, bool(_ABOUT_WHOLE.search(label)))
    if _IN_HEADER.match(label):
        return _says(value, IN, True)
    if _OUT_HEADER.match(label):
        return _says(value, OUT)
    yes = None
    if _ABOUT_WHOLE.search(label):
        yes = OUT if "exclu" in label or label.startswith(("out", "not")) else IN
    return IN if _says(value, yes) == IN else None


def _partial(text: str) -> bool:
    """Whether a text is about some of the scopes only ("Scope 3", "Scope 1"). "Scope 1 & 2" is the whole inventory."""

    spelled = re.sub(r"\b1\s*(?:-|–|to|through)\s*3\b", "1, 2, 3", key_of(text))
    named = {n for m in _SCOPES.finditer(spelled) for n in re.findall(r"[123]", m.group(1))}
    return bool(named) and not {"1", "2"} <= named


def _annotated(name: str) -> tuple[str, str | None]:
    """A name and what is said right after it: "Reno site (excluded)" is "Reno site", out."""

    found = re.match(r"^(.*\S)\s*[(\[]([^()\[\]]*)[)\]]$", name)
    tails = [(found.group(1), found.group(2))] if found else []
    tails += [(name[:m.start()], name[m.end():]) for m in re.finditer(r"\s+[-–—]\s+|:\s+", name)]
    for before, after in tails:
        said = _says(after)
        if before.strip() and (said == OUT or (said == IN and re.fullmatch(r"included|in[ -]scope", key_of(after)))):
            return before.strip(), said
    return name, None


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
                            address=address, excluded=_says(status) is OUT))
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
    columns: dict[str, list[int]] = {}
    for cell in row:
        label = key_of(cell.text).rstrip(":*")
        for kind, pattern in (("name", _NAME_HEADER), ("address", _ADDRESS_HEADER), ("account", _ACCOUNT_HEADER),
                              ("meter", _METER_HEADER), ("share", _SHARE_HEADER)):
            if pattern.search(label):
                columns.setdefault(kind, []).append(cell.column)
                break
    if "name" not in columns or ("address" not in columns and not _LIST_SHEET.match(key_of(sheet))
                                 and not _out_heading(sheet)):
        return None
    return columns


def _heading_text(text: str) -> str:
    return _COUNT.sub("", _NUMBERING.sub("", key_of(text))).strip()


def _out_heading(text: str) -> str | None:
    """``"places"`` for a heading that is, as a whole, about excluded facilities or sites ("Excluded sites"), ``"bare"``
    for only the status ("Out of scope"), else None."""

    label = _heading_text(text)
    if len(label) > MAX_HEADING or _partial(label):
        return None
    for kind, pattern in (("places", _OUT_HEADING), ("bare", _OUT)):
        if found := pattern.match(label):
            rest = label[found.end():].strip(" :.")
            # Only a reason in brackets may follow: "Excluded sites: Reno Depot" names a facility, it heads nothing.
            return kind if not rest or (rest[0] == "(" and rest[-1] == ")" and _out_with(rest)) else None
    return None


def _names_after(text: str) -> bool:
    """Whether a heading about excluded facilities goes on to name some on its own row ("Excluded sites: Reno Depot")."""

    label = _heading_text(text)
    found = _OUT_HEADING.match(label)
    rest = label[found.end():].strip() if found else ""
    return bool(re.match(r"^[:\-–—]\s*[^\W\d]", rest)) and not _NARROWS.search(rest)


def _other_heading(text: str) -> bool:
    """Any other heading of a list of places: "Operating facilities", "Facility list", "Included and excluded sites"."""

    label = _heading_text(text)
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
    """One sheet, read top to bottom: which table and section a row is in, and the facility it names."""

    def __init__(self, grid: Grid, sheet: str, document_id: str, file_name: str | None) -> None:
        self.grid, self.sheet, self.document_id, self.file_name = grid, sheet, document_id, file_name
        self.numbers = grid.rows(sheet)
        self.columns: dict[str, list[int]] | None = None
        self.labels: dict[int, str] = {}
        self.ignored: set[int] = set()  # columns under a group header about one scope or year
        self.sheet_out = _out_heading(sheet)
        self.section = self.sheet_out  # the excluded section the row is in, if any
        self.under: str | None = None  # the row above is this heading of an excluded section
        self.sheet_partial = _partial(sheet)
        self.partial = self.next_partial = False  # this table, or the next one, is about some of the scopes only
        self.by_source = False
        self.last = 0  # the last row with something in it
        self.out: list[dict[str, Any]] = []

    def read(self) -> list[dict[str, Any]]:
        for index, number in enumerate(self.numbers):
            row = self.grid.row(self.sheet, number)
            blank = number - self.last - 1 if self.last else 0
            self._row(row, blank, index)
            self.last = number
        return self.out

    def _unread(self) -> None:
        self.out.append(dict(UNREAD))

    def _row(self, row: Sequence[Cell], blank: int, index: int) -> None:
        under, self.under = self.under, None
        found = _header(row, self.sheet)
        if found:
            self._open(found, row, blank, index, under)
            return
        if blank >= 2 and self.section != self.sheet_out:
            self.section = self.sheet_out  # a gap ends an excluded section
        if len(row) == 1:
            self._single(row[0], blank, index)
        elif self.columns is not None:
            if _other_table(row):
                self.columns, self.section = None, self.sheet_out
            else:
                self._facility(row)

    def _open(self, columns: dict[str, list[int]], row: Sequence[Cell], blank: int, index: int,
              under: str | None) -> None:
        group = self.grid.row(self.sheet, self.numbers[index - 1]) if index and blank == 0 and self.columns is None else []
        self.section = under if under and blank <= 1 else self.sheet_out
        self.partial, self.next_partial = self.next_partial, False
        self.columns, self.labels = columns, {c.column: c.text for c in row}
        self.by_source = any(_SOURCE_HEADER.search(_label(c.text)) for c in row)
        self.ignored = set()
        for cell in row:
            over = [g for g in group if columns["name"][0] < g.column <= cell.column]
            if over and (_partial(over[-1].text) or _YEAR.match(key_of(over[-1].text))):
                self.ignored.add(cell.column)

    def _single(self, cell: Cell, blank: int, index: int) -> None:
        text = key_of(cell.text)
        if _TOTAL.match(text) or _NOTE.match(text):
            return
        if opened := _out_heading(text):
            self.section = self.under = opened
            return
        if _names_after(text):
            self.section = self.sheet_out
            self._unread()
            return
        other = _other_heading(text)
        following = (self.grid.row(self.sheet, self.numbers[index + 1]) if index + 1 < len(self.numbers) else [])
        title = self.columns is None or (blank >= 1 and _header(following, self.sheet) is not None)
        if other or title:
            if _CONTRADICTS.search(text):  # the sheet's name and its heading disagree
                self.sheet_out = None
            self.section = self.sheet_out
            self.next_partial = self.next_partial or _partial(text)
            if self.columns is not None and not other:
                self._unread()
            return
        assert self.columns is not None
        said = re.sub(r"\s*\(.*\)$", "", text)  # "Reno site (excluded from Scope 3)" is a name with a remark after it
        if (_REMARK.search(said) and _INCLUSION.search(said)) or (len(said.split()) >= 5 and _SENTENCE.search(said)):
            self.section = self.sheet_out
            self._unread()
            return
        if _PLACES.search(text) or (blank and "address" in self.columns):  # it may be a heading: not under the last one
            self.section = self.sheet_out
        self._facility([cell])

    def _facility(self, row: Sequence[Cell]) -> None:
        assert self.columns is not None
        columns, cells = self.columns, {c.column: c for c in row}
        name_cell = next((cells[c] for c in columns["name"] if c in cells), None)
        if name_cell is None:
            if any(c in cells for kind in ("address", "account", "meter") for c in columns.get(kind, [])):
                self._unread()
            return
        if _TOTAL.match(key_of(name_cell.text)):
            return
        if len(row) > 1 and _out_heading(name_cell.text):  # "Excluded sites | None": a label, not a facility
            self._unread()
            return
        name, after_name = _annotated(_clean(name_cell.text))
        address = ", ".join(_clean(cells[c].text) for c in columns.get("address", []) if c in cells)[:MAX_TEXT]
        jv = next((s for s in (_share(cells.get(c)) for c in columns.get("share", [])) if s is not None), None)
        self.out.append(_row(
            name, {"document_id": self.document_id, "file_name": self.file_name, "quote": _clean(name_cell.text),
                   "source_reference": {"sheet_name": self.sheet, "cell_or_range": name_cell.ref}},
            address=address,
            accounts=[n for c in columns.get("account", []) if c in cells for n in _numbers(cells[c].text)],
            meters=[n for c in columns.get("meter", []) if c in cells for n in _numbers(cells[c].text)],
            jv=jv, excluded=self._excluded(cells, name_cell, after_name)))

    def _excluded(self, cells: Mapping[int, Cell], name_cell: Cell, after_name: str | None) -> bool:
        assert self.columns is not None
        own = {name_cell.column, *self.columns.get("address", [])}
        others = [c for c in cells.values() if c.column not in own]
        said = {_header_says(self.labels.get(c.column, ""), c.text) for c in others if c.column not in self.ignored}
        if after_name == IN or IN in said or any(_says(c.text) == IN for c in others):
            return False  # any "in" on the row wins
        if self.partial or self.sheet_partial or any(
                key_of(c.text).startswith("scope") and _partial(c.text) for c in others):
            return False
        if after_name == OUT or self.section == "places":
            return True
        return not self.by_source and (OUT in said or self.section == "bare")


def from_grid(grid: Grid, document_id: str, file_name: str | None) -> list[dict[str, Any]]:
    """The facility rows of a workbook's facility tables, and an ``UNREAD`` for each row that could not be read."""

    return [row for sheet in grid.sheets for row in _SheetReader(grid, sheet, document_id, file_name).read()]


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
        out += [_row(_clean(n), source, excluded=value.get("included") == "No")
                for n in value.get("facilities") or [] if _clean(n)]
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
            existing: Sequence[Mapping[str, Any]], unread_documents: int = 0) -> dict[str, Any]:
    """``{signature, facilities, excluded, unread, unread_documents, too_large, names_only}``. A suggested facility that
    matches an existing one by name keeps its id (placements survive), a name the reviewer gave it, and what the document
    does not give (grid region, shares, numbers, codes). ``unread``: rows of the documents' lists that could not be read;
    ``names_only``: no document lists a facility, the names are the entity rows'."""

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
            entry["jointVenturePct"] = row["jv"]
        facilities.append(entry)
    # What the documents say (never ids or reviewer values): a new signature means the list is suggested again.
    said = sorted([k, r["address"], sorted(r["accounts"]), sorted(r["meters"]), r["jv"], r["excluded"]]
                  for k, r in merged.items())
    signature = hashlib.sha256(json.dumps(said).encode()).hexdigest()[:16]
    stored = [{k: v for k, v in f.items() if k != "source"} for f in facilities]
    return {"signature": signature, "facilities": facilities, "excluded": excluded, "unread": unread,
            "unread_documents": unread_documents, "too_large": size_of(stored) > MAX_LIST_BYTES,
            "names_only": bool(facilities) and not listed_rows}


def accepted_of(settings: Mapping[str, Any] | None) -> Mapping[str, Any] | None:
    """The stored record of the list's Accept, or None when no list has been accepted."""

    accepted = (settings or {}).get(ACCEPTED_KEY)
    return accepted if isinstance(accepted, Mapping) and accepted else None


def state_of(suggestion: Mapping[str, Any], settings: Mapping[str, Any] | None) -> str:
    """``pending`` (the company's list waits for Accept), ``accepted`` or ``none`` (no document lists a facility and none
    was accepted). An accepted list stands while the documents are gone or cannot all be read."""

    accepted = accepted_of(settings)
    if accepted is not None and (
            not suggestion.get("facilities") or suggestion.get("unread_documents")
            or accepted.get("signature") == suggestion["signature"]
            or (suggestion.get("names_only") and not accepted.get("names_only"))):
        return "accepted"
    return "pending" if suggestion.get("facilities") else "none"


def keep_accepted(sent: Mapping[str, Any], stored: Mapping[str, Any]) -> dict[str, Any]:
    """The settings of a save once a list is accepted: the same facilities, whatever the save holds. A save made from the
    accepted list (it carries the same ``facilityList``) still edits their fields, matched by id; their names, and which
    facilities there are, change only through Accept. Any other save was prepared before that Accept: its facilities and
    its draft are not taken."""

    out = {k: v for k, v in sent.items() if k not in ("facilities", DRAFT_KEY, ACCEPTED_KEY)}
    out[ACCEPTED_KEY] = stored[ACCEPTED_KEY]
    current = [f for f in stored.get("facilities") or [] if isinstance(f, dict)]
    if sent.get(ACCEPTED_KEY) != stored[ACCEPTED_KEY]:
        out["facilities"] = current
        if DRAFT_KEY in stored:
            out[DRAFT_KEY] = stored[DRAFT_KEY]
        return out
    edits = {str(f["facilityId"]): f for f in sent.get("facilities") or [] if isinstance(f, dict) and f.get("facilityId")}
    fixed = ("facilityId", "name", "listKey")
    out["facilities"] = [
        {**{k: v for k, v in edits.get(str(f.get("facilityId")), f).items() if k not in fixed},
         **{k: f[k] for k in fixed if k in f}} for f in current]
    if sent.get(DRAFT_KEY) is not None:
        out[DRAFT_KEY] = sent[DRAFT_KEY]
    return out
