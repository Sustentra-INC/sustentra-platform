"""Facility-list reader (chunk C1): reads the facility list a company submits, either a separate xlsx / csv file or one
tab of its workbook.

No side effects and nothing calls it yet (chunk C2 wires it in). It takes bytes and returns a ``FacilityListResult``;
no database, no network, no AI.

What it reads: it finds the header row (one row, or a two-row header with merged group cells such as "Address" over
"Street / City / State / ZIP"), then one row per facility with name, address, city / state / ZIP (combined or split),
account numbers, meter numbers, eGRID subregion, ownership %, financial control / joint venture % and in scope. Every
row, and every value on it, keeps its source: document, sheet and cell.

What it refuses (``rows`` is empty and ``refusal`` says why):

* a table with no column that names a facility or site ("Facility", "Facility name", "Site", "Site name",
  "Location name", "Plant", "Property"); a bare "Name" or "Location" is not enough;
* a table with a person, vendor, customer, asset or vehicle column (Phone, Email, Title, Vendor, Customer, VIN ...);
* a table with ANY bill column (usage, kWh, therms, period start / end, amount, charges) or emissions column;
* two candidate tables (two tabs, or two tables on one tab): nothing is returned and ``two_candidate_tables`` is flagged;
* a table whose content does not look like places (names that are people, codes) or is too thin: confidence below
  ``MIN_CONFIDENCE``.

Reading stops at the first fully blank row or at a repeated header row; anything below is reported as a problem.
"""

from __future__ import annotations

import csv
import html
import io
import re
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import PurePath
from typing import Any

# The same labels as request_file_service._TOTAL_LABELS (that file is not edited: the set is repeated here).
_TOTAL_LABELS = frozenset({"total", "totals", "grand total", "subtotal", "sub total", "sum", "all sites", "all facilities"})
_SKIP_NAMES = _TOTAL_LABELS | {"all locations", "company"}

MAX_ROWS = 20000
MAX_COLS = 80
MAX_MERGE_RANGES = 5000
MAX_MERGE_CELLS = 50000
HEADER_SEARCH_ROWS = 40
MIN_DATA_ROWS = 2
MIN_CONFIDENCE = 0.55
_ERRORS = frozenset({"#REF!", "#N/A", "#VALUE!", "#DIV/0!", "#NAME?", "#NULL!", "#NUM!"})

# --- header vocabulary ----------------------------------------------------------------------------
# Exact matches on the normalised header text (lower case, letters and digits only, words joined by one space).
# The facility-name column must name a facility or a site; the rank decides between several (lower wins).
_NAME_RANK: dict[str, int] = {
    "facility name": 0, "facility site name": 0, "site name": 1, "location name": 2, "plant name": 3,
    "property name": 3, "facility": 4, "facility site": 4, "site": 5, "plant": 6, "property": 6,
}
_SYNONYMS: dict[str, frozenset[str]] = {
    "name": frozenset(_NAME_RANK),
    "address": frozenset({
        "address", "street address", "street", "address line 1", "address 1", "site address", "facility address",
        "service address", "physical address", "street 1", "address line", "mailing address", "property address",
    }),
    "city": frozenset({"city", "town", "city town", "municipality"}),
    "state": frozenset({"state", "st", "state province", "state code", "province", "state abbreviation"}),
    "zip": frozenset({"zip", "zip code", "zipcode", "postal code", "postcode", "postal", "zip postal code", "zip5"}),
    "csz": frozenset({"city state zip", "city state zip code", "city st zip", "city state postal code", "city and state"}),
    "accounts": frozenset({
        "account number", "account numbers", "account no", "account", "accounts", "utility account", "utility accounts",
        "utility account number", "utility account numbers", "acct", "acct no", "acct number", "account id",
        "electric account", "gas account", "utility account no",
    }),
    "meters": frozenset({
        "meter number", "meter numbers", "meter no", "meter", "meters", "meter id", "meter ids", "meter ids numbers",
        "electric meter", "gas meter", "meter serial", "meter number s",
    }),
    "egrid": frozenset({
        "egrid", "egrid subregion", "egrid sub region", "egrid region", "egrid code", "egrid subregion acronym",
        "grid region", "grid subregion", "subregion", "egrid subregion code",
    }),
    "ownership": frozenset({
        "ownership", "ownership pct", "pct ownership", "ownership percentage", "ownership percent", "equity share",
        "equity pct", "pct equity", "equity ownership", "equity percentage", "equity share pct", "share of ownership",
        "ownership share", "pct owned", "percent owned", "owned pct",
    }),
    "control": frozenset({
        "financial control", "financial control pct", "pct financial control", "financial control percentage",
        "jv", "jv pct", "pct jv", "joint venture", "joint venture pct", "pct joint venture",
        "joint venture percentage", "jv percentage", "jv share", "joint venture share",
    }),
    "in_scope": frozenset({
        "in scope", "included", "include", "in boundary", "in inventory", "included in inventory", "in the inventory",
        "included in boundary", "in scope y n", "include y n", "included y n", "in reporting boundary", "inscope",
    }),
    "excluded": frozenset({
        "excluded", "exclude", "out of scope", "out of boundary", "excluded y n", "excluded from inventory",
        "out of scope y n", "not in scope", "excluded from boundary",
    }),
}
_PLACE_FIELDS = ("address", "city", "state", "zip", "csz", "accounts", "meters")
_NAME_HINTS = ("facilit", "site", "plant", "propert", "location")

# Header words that make a table something other than a facility list.
# People, vendors, customers, assets, vehicles: only when the column is about nothing else ("Phone", "Contact name",
# "Payment terms"). "Site Contact" is a column of a facility list.
_PERSON_TOKENS = frozenset({
    "phone", "telephone", "tel", "mobile", "email", "title", "contact", "vendor", "vendors", "supplier", "suppliers",
    "customer", "customers", "payment", "terms", "asset", "assets", "equipment", "serial", "vin", "make", "model",
    "plate", "vehicle", "vehicles", "driver", "employee", "employees",
})
_PERSON_FILLER = frozenset({"name", "names", "number", "no", "id", "type", "of", "the", "address", "details", "info"})
# Bills and emissions: any such word in a header refuses the table. The units t, tonnes, mt and kg count: a column in
# tonnes is an emissions column.
_QUANTITY_TOKENS = frozenset({
    "kwh", "mwh", "therm", "therms", "ccf", "mcf", "mmbtu", "gallons", "gallon", "usage", "consumption", "billing",
    "invoice", "charges", "charge", "amount", "cost", "reading", "statement", "due", "kw", "period",
    "tco2e", "mtco2e", "co2e", "co2", "emissions", "emission", "ghg", "scope1", "scope2", "scope3", "tonnes", "tonne",
    "tons", "gwp", "method", "t", "mt", "kg",
})
_QUANTITY_PHRASES = ("scope 1", "scope 2", "scope 3", "metric tons", "mt co2", "emission factor", "kg co2", "lb mwh",
                     "heat content", "co2 factor", "period start", "period end", "location based", "market based")
_IGNORED_HEADERS = frozenset({"site contact", "site contact name", "cost center", "cost centre", "cost center code", "cost code"})


@dataclass(frozen=True)
class Source:
    document: str
    sheet: str | None
    cell: str


@dataclass(frozen=True)
class Problem:
    code: str
    message: str
    cell: str | None = None  # the cell the problem is on, when it is one cell


@dataclass
class FacilityRow:
    name: str
    address: str | None = None
    city: str | None = None
    state: str | None = None
    zip: str | None = None
    site_id: str | None = None  # a site code kept next to the site name ("ST-001")
    account_numbers: tuple[str, ...] = ()
    meter_numbers: tuple[str, ...] = ()
    egrid_subregion: str | None = None
    ownership_pct: float | None = None
    financial_control_pct: float | None = None
    in_scope: bool | None = None
    source: Source = field(default_factory=lambda: Source("", None, ""))  # where the row starts: its name cell
    cells: dict[str, Source] = field(default_factory=dict)  # field -> the cell it was read from
    problems: list[Problem] = field(default_factory=list)


@dataclass
class FacilityListResult:
    rows: list[FacilityRow]
    confidence: float
    problems: list[Problem]  # every row's problems plus list-level ones
    sheet: str | None = None
    header_row: int | None = None
    columns: dict[str, str] = field(default_factory=dict)  # field -> header text found
    refusal: str | None = None  # not_a_facility_list / two_candidate_tables / unreadable_file / tab_not_found
    candidates: list[tuple[str | None, int]] = field(default_factory=list)  # (sheet, header row) for two_candidate_tables

    @property
    def found(self) -> bool:
        return bool(self.rows) and self.refusal is None


# --- a sheet as a grid ----------------------------------------------------------------------------
@dataclass
class _Sheet:
    name: str | None
    grid: list[list[Any]]  # grid[r - 1][c - 1]
    formats: dict[tuple[int, int], str] = field(default_factory=dict)  # percent number formats
    merges: dict[tuple[int, int], tuple[int, int]] = field(default_factory=dict)  # cell -> top-left of its merged range
    errors: set[tuple[int, int]] = field(default_factory=set)  # cells that held #REF!, #N/A ... (now empty)
    hidden: set[int] = field(default_factory=set)  # hidden rows
    capped: bool = False  # content below MAX_ROWS: the rest was not read
    merges_capped: bool = False  # too many merged ranges: merges were not read in full
    ncols: int = 0

    def __post_init__(self) -> None:
        self.ncols = min(max((len(row) for row in self.grid), default=0), MAX_COLS)  # once, not per cell

    def value(self, r: int, c: int) -> Any:
        if 1 <= r <= len(self.grid):
            row = self.grid[r - 1]
            if 1 <= c <= len(row):
                return row[c - 1]
        return None

    def merged_value(self, r: int, c: int) -> Any:
        """The cell's value, or the value of the top-left cell of the merged range it sits in."""
        v = self.value(r, c)
        if not _blank(v):
            return v
        top = self.merges.get((r, c))
        return self.value(*top) if top else v


def _blank(v: Any) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


def _col_letters(c: int) -> str:
    out = ""
    while c > 0:
        c, rem = divmod(c - 1, 26)
        out = chr(65 + rem) + out
    return out


def _coord(r: int, c: int) -> str:
    return f"{_col_letters(c)}{r}"


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return re.sub(r"\s+", " ", str(value)).strip()


def _norm(value: Any) -> str:
    """Header text as words: lower case, every run of non-letters/digits one space ("City, State / ZIP" -> "city state zip")."""
    text = _text(value).lower().replace("%", " pct ").replace("#", " no ").replace("&", " and ")
    text = re.sub(r"[^a-z0-9]+", " ", text).strip()
    return re.sub(r"\bpercent(age)?\b", "pct", text)


# --- opening files --------------------------------------------------------------------------------
def _clean_cell(value: Any, r: int, c: int, errors: set[tuple[int, int]]) -> Any:
    if isinstance(value, str):
        if value.strip() in _ERRORS:
            errors.add((r, c))
            return None
        return value if value.strip() else None
    return value


def _sheets_from_csv(data: bytes) -> list[_Sheet]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    delimiter = ","
    try:
        delimiter = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|").delimiter
    except csv.Error:
        pass
    grid: list[list[Any]] = []
    errors: set[tuple[int, int]] = set()
    capped = False
    for r, raw in enumerate(csv.reader(io.StringIO(text), delimiter=delimiter), start=1):
        if r > MAX_ROWS:
            capped = any(v.strip() for v in raw)
            break
        grid.append([_clean_cell(v, r, c, errors) for c, v in enumerate(raw[:MAX_COLS], start=1)])
    return [_Sheet(None, grid, errors=errors, capped=capped)]


def _xml_attrs(tag: str) -> dict[str, str]:
    """Attributes of one xml tag, namespace prefixes dropped (r:id -> id)."""
    return {m.group(1): html.unescape(m.group(2)) for m in re.finditer(r'(?:\w+:)?(\w+)="([^"]*)"', tag)}


def _sheet_xml_paths(zf: zipfile.ZipFile) -> dict[str, str]:
    """Sheet title -> the sheet's xml path in the archive."""
    workbook = zf.read("xl/workbook.xml").decode("utf-8", "replace")
    rels = zf.read("xl/_rels/workbook.xml.rels").decode("utf-8", "replace")
    targets: dict[str, str] = {}
    for tag in re.findall(r"<Relationship\b[^>]*>", rels):
        a = _xml_attrs(tag)
        if "Id" in a and "Target" in a:
            t = a["Target"]
            targets[a["Id"]] = t.lstrip("/") if t.startswith("/") else "xl/" + t
    out: dict[str, str] = {}
    for tag in re.findall(r"<sheet\b[^>]*>", workbook):
        a = _xml_attrs(tag)
        if "name" in a and a.get("id") in targets:
            out[a["name"]] = targets[a["id"]]
    return out


def _merges_and_hidden(zf: zipfile.ZipFile, path: str) -> tuple[dict[tuple[int, int], tuple[int, int]], set[int], bool]:
    """Merged ranges and hidden rows of one sheet, read from its xml (openpyxl's read-only mode does not give them)."""
    from openpyxl.utils.cell import range_boundaries

    xml = zf.read(path).decode("utf-8", "replace")
    merges: dict[tuple[int, int], tuple[int, int]] = {}
    ranges = walked = 0
    capped = False
    for m in re.finditer(r'<mergeCell\b[^>]*\bref="([^"]+)"', xml):
        ranges += 1
        if ranges > MAX_MERGE_RANGES or walked > MAX_MERGE_CELLS:  # a hostile or generated sheet: stop reading merges
            capped = True
            break
        try:
            c1, r1, c2, r2 = range_boundaries(m.group(1))
        except (ValueError, TypeError):
            continue
        if None in (c1, r1, c2, r2) or (r2 - r1 + 1) * (c2 - c1 + 1) > 5000:
            continue
        walked += (min(r2, MAX_ROWS) - r1 + 1) * (min(c2, MAX_COLS) - c1 + 1)
        for r in range(r1, min(r2, MAX_ROWS) + 1):
            for c in range(c1, min(c2, MAX_COLS) + 1):
                merges[(r, c)] = (r1, c1)
    hidden: set[int] = set()
    for m in re.finditer(r"<row\b([^>]*)>", xml):
        attrs = m.group(1)
        if re.search(r'\bhidden="(?:1|true)"', attrs):
            rn = re.search(r'\br="(\d+)"', attrs)
            if rn:
                hidden.add(int(rn.group(1)))
    return merges, hidden, capped


def _sheets_from_xlsx(data: bytes, only: str | None) -> tuple[list[_Sheet], list[str]]:
    from openpyxl import load_workbook

    workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
    titles = [ws.title for ws in workbook.worksheets]
    paths: dict[str, str] = {}
    zf: zipfile.ZipFile | None = None
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
        paths = _sheet_xml_paths(zf)
    except Exception:
        zf = None
    out: list[_Sheet] = []
    try:
        for ws in workbook.worksheets:
            if only is not None and ws.title != only:
                continue
            if getattr(ws, "sheet_state", "visible") != "visible" and only is None:
                continue
            grid: list[list[Any]] = []
            formats: dict[tuple[int, int], str] = {}
            errors: set[tuple[int, int]] = set()
            capped = False
            for r, row in enumerate(ws.iter_rows(min_row=1, max_row=MAX_ROWS + 1, max_col=MAX_COLS), start=1):
                if r > MAX_ROWS:
                    capped = any(not _blank(getattr(cell, "value", None)) for cell in row)  # a stray empty row is no cap
                    break
                values: list[Any] = []
                for c, cell in enumerate(row, start=1):
                    v = _clean_cell(getattr(cell, "value", None), r, c, errors)
                    values.append(v)
                    if v is not None and not isinstance(v, str) and "%" in str(getattr(cell, "number_format", "")):
                        formats[(r, c)] = str(cell.number_format)
                grid.append(values)
            merges: dict[tuple[int, int], tuple[int, int]] = {}
            hidden: set[int] = set()
            merges_capped = False
            if zf is not None and ws.title in paths:
                try:
                    merges, hidden, merges_capped = _merges_and_hidden(zf, paths[ws.title])
                except Exception:
                    pass
            out.append(_Sheet(ws.title, grid, formats, merges, errors, hidden, capped, merges_capped))
    finally:
        workbook.close()
    return out, titles


# --- header detection -----------------------------------------------------------------------------
@dataclass
class _Header:
    row: int  # the first header row
    data_start: int  # the first row that can be data
    columns: dict[str, list[int]]  # field -> columns
    labels: dict[str, str]  # field -> header text
    refused: bool  # a person / vendor / asset / bill / emissions column is present


def _label_candidates(sheet: _Sheet, row: int, col: int, two_row: bool) -> list[str]:
    """The texts a column header can be read as, most specific first."""
    own = _norm(sheet.value(row, col))
    top = sheet.merges.get((row, col))
    parent = _norm(sheet.value(*top)) if top else own
    if not two_row:
        return [t for t in (own or parent,) if t]
    child = _norm(sheet.value(row + 1, col))
    out = [child, f"{parent} {child}".strip(), parent]
    return [t for t in out if t]


def _field_for(texts: Sequence[str]) -> str | None:
    for text in texts:
        for fld, words in _SYNONYMS.items():
            if text in words:
                return fld
    for text in texts:  # headers that carry the percent columns' words ("Financial Control % / JV %")
        tokens = set(text.split())
        if "financial control" in text:
            return "control"
        if tokens & {"ownership", "equity"}:
            if "joint venture" in text or tokens & {"jv", "partner", "partners"}:
                return "pct_ambiguous"  # "Ownership % (JV partner)": whose share? nothing is stored from it
            return "ownership" if "pct" in tokens else None
        if "joint venture" in text or "jv" in tokens:
            return "control"
    return None


def _not_a_list(headers: Sequence[str]) -> bool:
    for h in headers:
        if h in _IGNORED_HEADERS:
            continue
        tokens = h.split()
        if set(tokens) & _QUANTITY_TOKENS or any(p in h for p in _QUANTITY_PHRASES):
            return True
        rest = [t for t in tokens if t not in _PERSON_FILLER]
        if rest and all(t in _PERSON_TOKENS for t in rest):
            return True
    return False


def _nonblank_cells(sheet: _Sheet, row: int) -> int:
    return sum(1 for c in range(1, sheet.ncols + 1) if not _blank(sheet.value(row, c)))


def _try_header(sheet: _Sheet, row: int, two_row: bool) -> _Header | None:
    # a two-row header has labels on both rows; a lone title line above the header row is no group header
    if two_row and _nonblank_cells(sheet, row) < 2:
        return None
    columns: dict[str, list[int]] = {}
    labels: dict[str, str] = {}
    all_texts: list[str] = []
    name_cols: list[tuple[int, int]] = []  # (rank, col)
    for c in range(1, sheet.ncols + 1):
        cands = _label_candidates(sheet, row, c, two_row)
        if not cands:
            continue
        all_texts.append(" ".join(dict.fromkeys(cands)))
        fld = _field_for(cands)
        if fld is None:
            continue
        shown = _text(sheet.value(row + 1, c) if two_row and sheet.value(row + 1, c) else sheet.value(row, c))
        if fld == "name":
            rank = min((_NAME_RANK[t] for t in cands if t in _NAME_RANK), default=9)
            name_cols.append((rank, c))
            labels.setdefault(f"name@{c}", shown)
            continue
        if fld in columns and fld not in ("accounts", "meters"):
            continue  # a merged header cell is one column of its field, not several
        columns.setdefault(fld, []).append(c)
        labels.setdefault(fld, shown)
    if not name_cols:
        return None
    name_cols.sort()
    columns["name"] = [name_cols[0][1]]
    labels["name"] = labels.pop(f"name@{name_cols[0][1]}")
    if len(name_cols) > 1:  # "Site" with codes next to "Site Name": the name wins, the code is kept as the site id
        columns["site_id"] = [c for _, c in name_cols[1:]]
    for key in [k for k in labels if k.startswith("name@")]:
        del labels[key]
    if len(columns) - len(columns.get("pct_ambiguous", [])) < 3 or not any(f in columns for f in _PLACE_FIELDS):
        return None
    return _Header(row, row + (2 if two_row else 1), columns, labels, _not_a_list(all_texts))


def _maybe_header_row(sheet: _Sheet, r: int) -> bool:
    """A cheap test before the real one: some cell of the row (or the next) names a facility, site, plant ..."""
    for rr in (r, r + 1):
        if rr > len(sheet.grid):
            continue
        for v in sheet.grid[rr - 1]:
            if isinstance(v, str) and any(h in v.lower() for h in _NAME_HINTS):
                return True
    return False


def _name_header_cell(sheet: _Sheet, r: int) -> bool:
    """Far down the sheet (looking for a second table): a cell that is, as written, a facility-name header. Cheap, because
    it runs on every data row of a long list."""
    for rr in (r, r + 1):
        if rr <= len(sheet.grid):
            for v in sheet.grid[rr - 1]:
                if isinstance(v, str) and len(v) <= 40 and v.lower().replace("_", " ").replace("-", " ").strip(" *:#") in _NAME_RANK:
                    return True
    return False


def _header_candidates(sheet: _Sheet) -> list[_Header]:
    """Every row that reads as a header, nearby two-row forms folded into one table."""
    found: list[_Header] = []
    r = 1
    last = len(sheet.grid)
    while r <= last:
        best: _Header | None = None
        if (r <= HEADER_SEARCH_ROWS and _maybe_header_row(sheet, r)) or (r > HEADER_SEARCH_ROWS and found and _name_header_cell(sheet, r)):
            for two_row in (False, True):
                h = _try_header(sheet, r, two_row)
                if h is not None and (best is None or len(h.columns) > len(best.columns)):
                    best = h
        if best is not None:
            found.append(best)
            r = best.data_start  # the rest of this header's own rows are not another table
            continue
        r += 1
    return found


# --- reading rows ---------------------------------------------------------------------------------
_NOTE_RE = re.compile(r"^\s*(\*|note|notes|source|sources|footnote|\(\d+\)|\d+\)|n\.b\.|nb:|legend|key:|see )", re.IGNORECASE)
_CSZ_RE = re.compile(r"^(?P<city>.*?)[,\s]+(?P<state>[A-Za-z]{2})[,\s]+(?P<zip>\d{4,5}(?:-\d{4})?)$")
_YES = frozenset({"yes", "y", "true", "1", "x", "in", "included", "include", "in scope", "inscope"})
_NO = frozenset({"no", "n", "false", "0", "out", "excluded", "exclude", "out of scope", "not included", "not in scope"})


_TOTAL_END_RE = re.compile(r"\b(totals?|sub-?total)$")
_TOTAL_START_RE = re.compile(r"^(totals?|sub-?total)\b")


def _is_total(label: str) -> bool:
    """A total label by its words alone: "Total", "Grand total", "Regional total". A name that only STARTS with total
    ("Total Wine Store") is a total only when the row has no place on it (see _read_row)."""
    low = label.strip().lower().rstrip(":")
    return low in _SKIP_NAMES or bool(_TOTAL_END_RE.search(low))


def _split_ids(value: Any) -> tuple[str, ...]:
    """Account / meter numbers, split only on ';', '|' and line breaks ('/', '-' and ',' belong to a number)."""
    if value is None:
        return ()
    raw = _text(value) if isinstance(value, (int, float)) else str(value)
    parts = [re.sub(r"\s+", " ", p).strip() for p in re.split(r"[;|\r\n]+", raw)]
    return tuple(dict.fromkeys(p for p in parts if p))


def _num(text: str) -> float | None:
    try:
        return float(text.replace(",", ""))
    except ValueError:
        return None


def _plain_number(v: Any, formatted: bool) -> float | None:
    """The number in a cell that is neither percent-formatted nor a "60%" text; None for anything else."""
    if _blank(v) or isinstance(v, bool) or formatted:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    text = str(v).strip()
    return None if text.endswith("%") else _num(text)


def _column_scale(sheet: _Sheet, col: int, rows: Sequence[int]) -> str:
    """fraction: every plain number lies in 0..1 (and none is a "60%" text); percent: none does; mixed: 0..1 numbers sit
    next to numbers above 1 or "%" texts, so a 0..1 number cannot be told from a percent."""
    small = big = percent_text = False
    for r in rows:
        v = sheet.value(r, col)
        if isinstance(v, str) and v.strip().endswith("%"):
            percent_text = True
            continue
        number = _plain_number(v, (r, col) in sheet.formats)
        if number is None:
            continue
        if 0 < number <= 1:
            small = True
        elif number > 1:
            big = True
    if small and (big or percent_text):
        return "mixed"
    return "fraction" if small else "percent"


def _parse_pct(value: Any, fmt: str | None, fraction_col: bool) -> tuple[float | None, str | None]:
    """A percent as 0-100. A cell formatted as a percent: 0.6 and 60 both mean 60%. A plain number is a fraction only
    when the whole column is 0..1. "60%" is 60. Returns (value, unreadable_text)."""
    if value is None or isinstance(value, bool):
        return None, None
    if isinstance(value, (int, float)):
        number = float(value)
        scale = (fmt is not None and 0 <= number <= 1) or (fmt is None and fraction_col)
        return round(number * 100 if scale else number, 4), None
    text = str(value).strip()
    if not text or text.lower() in {"n/a", "na", "-", "--", "none", "tbd", "not applicable"}:
        return None, None
    number_ = _num(text.rstrip("%").strip())
    if number_ is None:
        return None, text
    if not text.endswith("%") and fraction_col:
        number_ *= 100
    return round(number_, 4), None


def _parse_flag(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    text = _text(value).lower().replace("✓", "x").replace("✔", "x")
    if text in _YES:
        return True
    if text in _NO:
        return False
    return None


def _zip_text(value: Any) -> tuple[str | None, str | None]:
    """(zip, bad_text): 5 digits, 9 digits or 5-4. A 4-digit number is a ZIP that lost its leading zero."""
    if _blank(value):
        return None, None
    text = _text(value)
    if re.fullmatch(r"\d{5}", text):
        return text, None
    if re.fullmatch(r"\d{4}", text):
        return text.zfill(5), None
    if re.fullmatch(r"\d{9}", text):
        return f"{text[:5]}-{text[5:]}", None
    if re.fullmatch(r"\d{5}-\d{4}", text):
        return text, None
    return None, text


# The first three digits of a ZIP by state (USPS ranges, a few known exceptions added). A mismatch is a problem for the
# reviewer, not a refusal.
_ZIP3: dict[str, tuple[tuple[int, int], ...]] = {
    "AL": ((350, 369),), "AK": ((995, 999),), "AZ": ((850, 865),), "AR": ((716, 729),), "CA": ((900, 961),),
    "CO": ((800, 816),), "CT": ((60, 69),), "DE": ((197, 199),), "DC": ((200, 205), (569, 569)), "FL": ((320, 349),),
    "GA": ((300, 319), (398, 399)), "HI": ((967, 968),), "ID": ((832, 838),), "IL": ((600, 629),), "IN": ((460, 479),),
    "IA": ((500, 528),), "KS": ((660, 679),), "KY": ((400, 427),), "LA": ((700, 714),), "ME": ((39, 49),),
    "MD": ((206, 219),), "MA": ((10, 27), (55, 55)), "MI": ((480, 499),), "MN": ((550, 567),), "MS": ((386, 397),),
    "MO": ((630, 658),), "MT": ((590, 599),), "NE": ((680, 693),), "NV": ((889, 898),), "NH": ((30, 38),),
    "NJ": ((70, 89),), "NM": ((870, 884),), "NY": ((5, 5), (100, 149)), "NC": ((270, 289),), "ND": ((580, 588),),
    "OH": ((430, 459),), "OK": ((730, 749),), "OR": ((970, 979),), "PA": ((150, 196),), "RI": ((28, 29),),
    "SC": ((290, 299),), "SD": ((570, 577),), "TN": ((370, 385),), "TX": ((750, 799), (885, 885)), "UT": ((840, 847),),
    "VT": ((50, 59),), "VA": ((201, 201), (220, 246)), "WA": ((980, 994),), "WV": ((247, 268),), "WI": ((530, 549),),
    "WY": ((820, 831),), "PR": ((6, 9),), "VI": ((8, 8),), "GU": ((969, 969),),
}


def _zip_fits_state(state: str, zip_: str) -> bool | None:
    """None when the state or ZIP cannot be judged."""
    ranges = _ZIP3.get(state.upper())
    if ranges is None or not re.fullmatch(r"\d{5}(-\d{4})?", zip_):
        return None
    prefix = int(zip_[:3])
    return any(lo <= prefix <= hi for lo, hi in ranges)


@dataclass
class _Table:
    rows: list[FacilityRow]
    problems: list[Problem]  # list-level: rows below the table, hidden rows, error rows


def _read_row(sheet: _Sheet, r: int, header: _Header, document: str, scales: dict[int, str]) -> FacilityRow | None:
    def cell_value(fld: str) -> tuple[Any, int | None]:
        for c in header.columns.get(fld, []):
            v = sheet.value(r, c)
            if not _blank(v):
                return v, c
        return None, None

    def src(c: int) -> Source:
        return Source(document, sheet.name, _coord(r, c))

    name_col = header.columns["name"][0]
    name = _text(sheet.merged_value(r, name_col))  # a name merged over several rows is carried down
    if not name or _is_total(name):
        return None
    if (_NOTE_RE.match(name) or len(name) > 80) and not any(
            not _blank(sheet.value(r, c)) for c in range(1, sheet.ncols + 1) if c != name_col):
        return None  # a note line

    row = FacilityRow(name=name, source=src(name_col), cells={"name": src(name_col)})
    problems = row.problems

    for fld, attr in (("address", "address"), ("city", "city"), ("egrid", "egrid_subregion"), ("site_id", "site_id")):
        value, col = cell_value(fld)
        if col is not None:
            setattr(row, attr, _text(value))
            row.cells[attr] = src(col)
    value, col = cell_value("state")
    if col is not None:
        row.state = _text(value).upper() or None
        row.cells["state"] = src(col)
    value, col = cell_value("zip")
    if col is not None:
        row.zip, bad = _zip_text(value)
        row.cells["zip"] = src(col)
        if bad:
            problems.append(Problem("zip_invalid", f"ZIP '{bad}' is not 5 digits, 9 digits or 5-4.", src(col).cell))

    value, col = cell_value("csz")
    if col is not None:
        match = _CSZ_RE.match(_text(value))
        row.cells["city_state_zip"] = src(col)
        if match:
            zip_, bad = _zip_text(match["zip"])
            row.city = row.city or match["city"].strip(" ,") or None
            row.state = row.state or match["state"].upper()
            row.zip = row.zip or zip_
            if bad:
                problems.append(Problem("zip_invalid", f"ZIP '{bad}' is not 5 digits, 9 digits or 5-4.", src(col).cell))
        else:
            row.city = row.city or _text(value)
            problems.append(Problem("city_state_zip_unreadable", f"Could not split '{_text(value)}' into city, state and ZIP.", src(col).cell))

    # one cell holding the whole address ("123 Main St, Austin, TX 78701") when there are no city / state / ZIP columns
    if row.address and not (row.city or row.state or row.zip) and not {"city", "state", "zip", "csz"} & set(header.columns):
        parts = [p.strip() for p in row.address.split(",")]
        if len(parts) >= 3:
            tail = _CSZ_RE.match(", ".join(parts[-2:]))
            if tail:
                zip_, _bad = _zip_text(tail["zip"])
                row.address = ", ".join(parts[:-2])
                row.city, row.state, row.zip = tail["city"].strip(" ,") or None, tail["state"].upper(), zip_

    for fld, attr in (("accounts", "account_numbers"), ("meters", "meter_numbers")):
        found: list[str] = []
        for c in header.columns.get(fld, []):
            ids = _split_ids(sheet.value(r, c))
            found.extend(ids)
            if ids:
                row.cells.setdefault(attr, src(c))
        setattr(row, attr, tuple(dict.fromkeys(found)))

    for fld, attr, label in (("ownership", "ownership_pct", "Ownership"), ("control", "financial_control_pct", "Financial control / JV")):
        for c in header.columns.get(fld, []):
            scale = scales.get(c, "percent")
            plain = _plain_number(sheet.value(r, c), (r, c) in sheet.formats)
            if scale == "mixed" and plain is not None and 0 < plain <= 1:  # 0.6 or 60%? the column does not say
                problems.append(Problem("pct_mixed_scale", f"{label} {plain:g} sits in a column that mixes 0-1 numbers with percents; not used.", src(c).cell))
                continue
            number, bad = _parse_pct(sheet.value(r, c), sheet.formats.get((r, c)), scale == "fraction")
            if bad is not None:
                problems.append(Problem("pct_unreadable", f"{label} '{bad}' is not a percentage.", src(c).cell))
                continue
            if number is None:
                continue
            if not 0 <= number <= 100:  # never stored
                problems.append(Problem("pct_out_of_range", f"{label} {number:g}% is outside 0 to 100; not used.", src(c).cell))
                break
            setattr(row, attr, number)
            row.cells[attr] = src(c)
            break

    value, col = cell_value("in_scope")
    if col is not None:
        row.in_scope = _parse_flag(value)
        row.cells["in_scope"] = src(col)
        if row.in_scope is None:
            problems.append(Problem("in_scope_unreadable", f"'{_text(value)}' is not a yes or no.", src(col).cell))
    else:
        value, col = cell_value("excluded")  # "Excluded" / "Out of scope" Yes: the inverse of in scope
        if col is not None:
            flag = _parse_flag(value)
            row.in_scope = None if flag is None else not flag
            row.cells["in_scope"] = src(col)
            if flag is None:
                problems.append(Problem("in_scope_unreadable", f"'{_text(value)}' is not a yes or no.", src(col).cell))

    if _TOTAL_START_RE.match(name.lower()) and not (
            row.address or row.city or row.state or row.zip or row.account_numbers or row.meter_numbers):
        return None  # "Total owned sites" with numbers only: a total row
    if not row.address:
        problems.append(Problem("missing_address", f"{name} has no address.", row.source.cell))
    if row.state and row.zip:
        if _zip_fits_state(row.state, row.zip) is False:
            cell = (row.cells.get("zip") or row.cells.get("city_state_zip") or row.source).cell
            problems.append(Problem("zip_state_mismatch", f"ZIP {row.zip} does not fit state {row.state}.", cell))
    return row


def _header_like(sheet: _Sheet, r: int, header: _Header) -> bool:
    """A repeated header row: its name cell reads as a facility-name header."""
    v = sheet.value(r, header.columns["name"][0])
    return isinstance(v, str) and _norm(v) in _NAME_RANK


def _read_table(sheet: _Sheet, header: _Header, document: str) -> _Table:
    problems: list[Problem] = []
    name_col = header.columns["name"][0]
    last = len(sheet.grid)
    # where the table ends: the first fully blank row, or a repeated header row
    stop = last + 1
    for r in range(header.data_start, last + 1):
        if r in sheet.hidden:
            continue
        if _nonblank_cells(sheet, r) == 0 and not any((r, c) in sheet.errors for c in range(1, sheet.ncols + 1)):
            stop = r
            break
        if _header_like(sheet, r, header):
            stop = r
            break
    for c in header.columns.get("pct_ambiguous", []):
        problems.append(Problem("pct_header_ambiguous", f"Header '{_text(sheet.value(header.row, c))}' mentions both ownership and JV / partner; no percent was stored from it.", _coord(header.row, c)))
    rows_in = [r for r in range(header.data_start, stop) if r not in sheet.hidden]
    scales = {c: _column_scale(sheet, c, rows_in) for f in ("ownership", "control") for c in header.columns.get(f, [])}

    rows: list[FacilityRow] = []
    for r in range(header.data_start, stop):
        if r in sheet.hidden:
            problems.append(Problem("hidden_row_skipped", f"Row {r} is hidden and was not read.", _coord(r, name_col)))
            continue
        row = _read_row(sheet, r, header, document, scales)
        if row is None:
            if _nonblank_cells(sheet, r) == 0 and any((r, c) in sheet.errors for c in range(1, sheet.ncols + 1)):
                problems.append(Problem("error_row_dropped", f"Row {r} holds only error cells (#REF!, #N/A ...) and was dropped.", _coord(r, name_col)))
            continue
        top = sheet.merges.get((r, name_col))
        if top is not None and top[0] < r and rows and rows[-1].name == row.name:
            prev = rows[-1]  # the same merged name over several rows: one facility, every row's accounts and meters kept
            prev.account_numbers = tuple(dict.fromkeys(prev.account_numbers + row.account_numbers))
            prev.meter_numbers = tuple(dict.fromkeys(prev.meter_numbers + row.meter_numbers))
            for attr in ("address", "city", "state", "zip", "egrid_subregion", "ownership_pct", "financial_control_pct", "in_scope"):
                if getattr(prev, attr) is None and getattr(row, attr) is not None:
                    setattr(prev, attr, getattr(row, attr))
            continue
        rows.append(row)

    below = [r for r in range(stop + 1, last + 1) if r not in sheet.hidden and _nonblank_cells(sheet, r) > 0]
    if stop <= last and below:
        problems.append(Problem("rows_below_table_not_read", f"{len(below)} rows below row {stop} were not read (the list ends at the first blank or header row).", _coord(below[0], name_col)))
    return _Table(rows, problems)


_PLACE_WORDS = frozenset({
    "plant", "office", "warehouse", "store", "lab", "laboratory", "center", "centre", "facility", "building", "site", "campus",
    "mill", "yard", "hq", "headquarters", "branch", "depot", "factory", "station", "terminal", "plaza", "tower", "park",
    "hall", "hospital", "school", "clinic", "restaurant", "shop", "market", "hotel", "garage", "farm", "ranch", "mine",
    "refinery", "distribution", "dc", "hub", "complex", "works", "base", "port", "dock", "location", "store",
})
_PERSON_RE = re.compile(r"^[A-Z][a-z]+(?: [A-Z]\.?)?(?: [A-Z][a-z'-]+)$")
_CODE_RE = re.compile(r"^[A-Za-z]{0,4}[-_]?\d+[A-Za-z]?$")


def _is_person_like(name: str) -> bool:
    words = {w.lower() for w in re.split(r"\W+", name) if w}
    return bool(_PERSON_RE.match(name)) and not words & _PLACE_WORDS


def _place_share(rows: Sequence[FacilityRow]) -> float:
    """The share of rows whose location parses: a street address, a city and state, a ZIP, or an account / meter."""
    def ok(r: FacilityRow) -> bool:
        if r.address and re.search(r"\d", r.address) and re.search(r"[A-Za-z]{3}", r.address):
            return True
        return bool((r.city and r.state) or r.zip or r.account_numbers or r.meter_numbers)
    return sum(1 for r in rows if ok(r)) / len(rows)


def _names_are_places(rows: Sequence[FacilityRow]) -> bool:
    """Names are words, not numbers, dates or bare codes."""
    texty = [r for r in rows if re.search(r"[A-Za-z]{2}", r.name) and not re.fullmatch(r"[\d\W_]+", r.name) and not _CODE_RE.match(r.name)]
    return len(texty) >= max(MIN_DATA_ROWS, round(0.8 * len(rows)))


def _list_problems(rows: Sequence[FacilityRow]) -> list[Problem]:
    seen: dict[str, list[FacilityRow]] = {}
    for row in rows:
        seen.setdefault(re.sub(r"\s+", " ", row.name).strip().lower(), []).append(row)
    for same in seen.values():
        if len(same) > 1:
            for row in same:
                row.problems.append(Problem("duplicate_name", f"'{row.name}' appears {len(same)} times in the list.", row.source.cell))
    return [p for row in rows for p in row.problems]


def _confidence(header: _Header, rows: Sequence[FacilityRow]) -> float:
    """From the content: names that look like places (not people), locations that parse, how much of the list is flagged."""
    places = sum(1 for f in _PLACE_FIELDS if f in header.columns)
    person = sum(1 for r in rows if _is_person_like(r.name)) / len(rows)
    score = 0.4 + 0.07 * min(places, 3) + 0.2 * _place_share(rows) - 0.6 * person
    score += 0.05 if {"egrid", "ownership", "in_scope", "excluded"} & set(header.columns) else 0.0
    score += 0.05 if len(rows) >= 5 else 0.0
    if sum(1 for r in rows if r.problems) > 0.2 * len(rows):
        score -= 0.15
    return round(max(0.0, min(score, 0.95)), 2)


# --- the entry point ------------------------------------------------------------------------------
def read_facility_list(data: bytes, filename: str, sheet: str | None = None) -> FacilityListResult:
    """Read the facility list in ``data`` (an xlsx or csv file named ``filename``).

    ``sheet`` names the tab to read inside a workbook (``tab_not_found`` when there is none of that name); without it
    every visible tab is looked at, and exactly one must read as a facility list. Never raises: a bad file returns
    ``refusal='unreadable_file'``.
    """
    document = PurePath(filename).name
    try:
        return _read(data, document, PurePath(filename).suffix.lower(), sheet)
    except Exception:  # a corrupt or password-protected file, or anything unforeseen, is a refusal, not a crash
        return _nothing("unreadable_file", f"{document} could not be read.")


def _read(data: bytes, document: str, suffix: str, sheet: str | None) -> FacilityListResult:
    if suffix in (".csv", ".tsv", ".txt"):
        sheets = _sheets_from_csv(data)
    elif suffix in (".xlsx", ".xlsm"):
        sheets, titles = _sheets_from_xlsx(data, sheet)
        if sheet is not None and sheet not in titles:
            return _nothing("tab_not_found", f"{document} has no tab named '{sheet}'.")
    else:
        return _nothing("unreadable_file", f"{document} is not an xlsx or csv file.")

    found: list[tuple[_Sheet, _Header, _Table]] = []
    for sh in sheets:
        for header in _header_candidates(sh):
            if header.refused:
                continue
            table = _read_table(sh, header, document)
            if len(table.rows) >= MIN_DATA_ROWS and _names_are_places(table.rows):
                found.append((sh, header, table))

    if not found:
        return _nothing("not_a_facility_list", f"{document} does not read as a facility list.")
    if len(found) > 1:
        where = [(sh.name, h.row) for sh, h, _ in found]
        problem = Problem("two_candidate_tables", f"{document} has {len(found)} tables that could be the facility list: "
                          + ", ".join(f"{n or 'file'} row {r}" for n, r in where) + ". Choose one.")
        return FacilityListResult([], 0.0, [problem], refusal="two_candidate_tables", candidates=where)

    sh, header, table = found[0]
    confidence = _confidence(header, table.rows)
    if confidence < MIN_CONFIDENCE:
        return _nothing("not_a_facility_list", f"{document} reads too weakly as a facility list (confidence {confidence}).")
    problems = _list_problems(table.rows) + table.problems
    if sh.merges_capped:
        problems.append(Problem("merge_cap_reached", f"The sheet has more than {MAX_MERGE_RANGES} merged ranges; merged cells were not read in full."))
    if sh.capped:
        problems.append(Problem("row_cap_reached", f"Only the first {MAX_ROWS} rows were read; the rest of the sheet was not."))
    return FacilityListResult(
        rows=table.rows, confidence=confidence, problems=problems, sheet=sh.name, header_row=header.row,
        columns=dict(header.labels),
    )


def _nothing(refusal: str, message: str) -> FacilityListResult:
    return FacilityListResult([], 0.0, [Problem(refusal, message)], refusal=refusal)
