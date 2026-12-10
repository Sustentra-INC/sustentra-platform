"""Facility-list reader (chunk C1): reads the facility list a company submits, either a separate xlsx / csv file or one
tab of its workbook.

No side effects and nothing calls it yet (chunk C2 wires it in). It takes bytes and returns a ``FacilityListResult``;
no database, no network, no AI.

What it reads: it finds the header row (one row, or a two-row header with merged group cells such as "Address" over
"Street / City / State / ZIP"), then one row per facility with name, address, city / state / ZIP (combined or split),
account numbers, meter numbers, eGRID subregion, ownership %, financial control / joint venture % and in scope. Every
row, and every value on it, keeps its source: document, sheet and cell.

What it refuses (``rows`` is empty and ``refusal`` says why):

* the sheet is not clearly a facility list: it needs a facility-name column plus at least one place or identifier
  column, three recognised columns in all, and two data rows;
* a bill table (usage, charges, billing period), a GHG summary (scope 1 / 2, tCO2e) or an emission-factor table is
  never read as a facility list, even when it also has a name or address column;
* two candidate tables (two tabs, or two tables on one tab): nothing is returned and ``two_candidate_tables`` is flagged.
  Name the tab with ``sheet=`` to choose.
"""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import PurePath
from typing import Any

# The same labels as request_file_service._TOTAL_LABELS (that file is not edited: the set is repeated here).
_TOTAL_LABELS = frozenset({"total", "totals", "grand total", "subtotal", "sub total", "sum", "all sites", "all facilities"})

MAX_ROWS = 20000
MAX_COLS = 80
HEADER_SEARCH_ROWS = 40
MIN_DATA_ROWS = 2

# --- header vocabulary ----------------------------------------------------------------------------
# Exact matches on the normalised header text (lower case, letters and digits only, words joined by one space).
_SYNONYMS: dict[str, frozenset[str]] = {
    "name": frozenset({
        "name", "facility", "facility name", "facility site", "facility site name", "site", "site name", "location name",
        "property", "property name", "building", "building name", "entity name", "facility id name", "asset name",
        "operation name", "plant name", "store name", "location", "facilities", "sites",
    }),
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
        "utility account number", "utility account numbers", "account", "acct", "acct no", "acct number", "account id",
        "electric account", "gas account", "utility account no",
    }),
    "meters": frozenset({
        "meter number", "meter numbers", "meter no", "meter", "meters", "meter id", "meter ids", "meter ids numbers",
        "electric meter", "gas meter", "meter serial", "meter number s",
    }),
    "egrid": frozenset({
        "egrid", "egrid subregion", "egrid sub region", "egrid region", "egrid code", "egrid subregion acronym",
        "grid region", "grid subregion", "subregion", "egrid sub-region", "egrid subregion code",
    }),
    "ownership": frozenset({
        "ownership", "ownership pct", "pct ownership", "ownership percentage", "ownership percent", "equity share",
        "equity pct", "pct equity", "equity ownership", "equity percentage", "equity share pct", "share of ownership",
        "ownership share", "pct owned", "percent owned", "owned pct",
    }),
    "control": frozenset({
        "financial control", "financial control pct", "pct financial control", "financial control percentage",
        "jv", "jv pct", "pct jv", "joint venture", "joint venture pct", "pct joint venture", "jv ownership",
        "joint venture ownership", "joint venture percentage", "jv percentage", "jv share", "joint venture share",
    }),
    "in_scope": frozenset({
        "in scope", "included", "include", "in boundary", "in inventory", "included in inventory", "in the inventory",
        "included in boundary", "in scope y n", "include y n", "included y n", "in reporting boundary", "inscope",
    }),
}
_PLACE_FIELDS = ("address", "city", "state", "zip", "csz", "accounts", "meters")

# Tokens that mark a bill table, a GHG summary and an emission-factor table (never a facility list).
_BILL_TOKENS = frozenset({
    "kwh", "mwh", "therm", "therms", "ccf", "mcf", "mmbtu", "gallons", "usage", "consumption", "billing", "invoice",
    "charges", "charge", "due", "kw", "cost", "amount", "reading", "statement", "rate", "delivery",
})
_GHG_TOKENS = frozenset({"tco2e", "mtco2e", "co2e", "emissions", "emission", "ghg", "scope1", "scope2", "scope3", "tonnes", "gwp"})
_GHG_PHRASES = ("scope 1", "scope 2", "scope 3", "scope1", "scope2", "scope3", "metric tons", "mt co2")
_EF_PHRASES = ("emission factor", "kg co2", "lb mwh", "lb co2", "kg mmbtu", "heat content", "co2 factor", "kg gallon",
               "g co2", "lbs mwh", "factor")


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
    refusal: str | None = None  # why nothing was returned: not_a_facility_list / two_candidate_tables / unreadable_file
    candidates: list[tuple[str | None, int]] = field(default_factory=list)  # (sheet, header row) for two_candidate_tables

    @property
    def found(self) -> bool:
        return bool(self.rows) and self.refusal is None


# --- a sheet as a grid ----------------------------------------------------------------------------
@dataclass
class _Sheet:
    name: str | None
    grid: list[list[Any]]  # grid[r - 1][c - 1]
    formats: dict[tuple[int, int], str]  # number formats that matter (percent)
    merges: dict[tuple[int, int], tuple[int, int]]  # cell -> top-left cell of its merged range

    def value(self, r: int, c: int) -> Any:
        if 1 <= r <= len(self.grid) and 1 <= c <= len(self.grid[r - 1]):
            return self.grid[r - 1][c - 1]
        return None

    def width(self) -> int:
        return max((len(row) for row in self.grid), default=0)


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
def _sheets_from_csv(data: bytes) -> list[_Sheet]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    sample = text[:4096]
    delimiter = ","
    try:
        delimiter = csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        pass
    grid: list[list[Any]] = []
    for raw in csv.reader(io.StringIO(text), delimiter=delimiter):
        if len(grid) >= MAX_ROWS:
            break
        grid.append([cell if cell.strip() else None for cell in raw[:MAX_COLS]])
    return [_Sheet(None, grid, {}, {})]


def _sheets_from_xlsx(data: bytes, only: str | None) -> list[_Sheet]:
    from openpyxl import load_workbook

    workbook = load_workbook(io.BytesIO(data), data_only=True, keep_links=False)
    out: list[_Sheet] = []
    for ws in workbook.worksheets:
        if only is not None and ws.title != only:
            continue
        if getattr(ws, "sheet_state", "visible") != "visible" and only is None:
            continue
        grid: list[list[Any]] = []
        formats: dict[tuple[int, int], str] = {}
        for r, row in enumerate(ws.iter_rows(min_row=1, max_row=min(ws.max_row or 0, MAX_ROWS), max_col=MAX_COLS), start=1):
            values: list[Any] = []
            for c, cell in enumerate(row, start=1):
                values.append(cell.value)
                if cell.value is not None and "%" in str(cell.number_format):
                    formats[(r, c)] = str(cell.number_format)
            grid.append(values)
        merges: dict[tuple[int, int], tuple[int, int]] = {}
        for rng in ws.merged_cells.ranges:
            top, left = rng.min_row, rng.min_col
            for r in range(rng.min_row, min(rng.max_row, MAX_ROWS) + 1):
                for c in range(rng.min_col, min(rng.max_col, MAX_COLS) + 1):
                    merges[(r, c)] = (top, left)
        out.append(_Sheet(ws.title, grid, formats, merges))
    return out


# --- header detection -----------------------------------------------------------------------------
@dataclass
class _Header:
    row: int  # the first header row
    data_start: int  # the first row that can be data
    columns: dict[str, list[int]]  # field -> columns
    labels: dict[str, str]  # field -> header text
    refused: str | None  # bill / ghg / ef when the header looks like one of those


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
    for text in texts:  # headers that carry both percent columns' words ("Financial Control % / JV %")
        tokens = set(text.split())
        if "financial control" in text or "joint venture" in text or "jv" in tokens:
            return "control"
        if tokens & {"ownership", "equity"} and "pct" in tokens:
            return "ownership"
    return None


def _kind_of_table(headers: Sequence[str]) -> str | None:
    """bill / ghg / ef when the header words are those of a bill table, a GHG summary or an emission-factor table."""
    joined = " ".join(headers)
    tokens = {tok for h in headers for tok in h.split()}
    if tokens & _GHG_TOKENS or any(p in joined for p in _GHG_PHRASES):
        return "ghg"
    if any(p in joined for p in _EF_PHRASES):
        return "ef"
    if len(tokens & _BILL_TOKENS) >= 2:
        return "bill"
    return None


def _try_header(sheet: _Sheet, row: int, two_row: bool) -> _Header | None:
    # a two-row header has labels on both rows; a lone title line above the header row is no group header
    if two_row and sum(1 for c in range(1, min(sheet.width(), MAX_COLS) + 1) if _text(sheet.value(row, c))) < 2:
        return None
    columns: dict[str, list[int]] = {}
    labels: dict[str, str] = {}
    all_texts: list[str] = []
    for c in range(1, min(sheet.width(), MAX_COLS) + 1):
        cands = _label_candidates(sheet, row, c, two_row)
        if not cands:
            continue
        all_texts.append(cands[0] if len(cands) == 1 else " ".join(dict.fromkeys(cands)))
        fld = _field_for(cands)
        if fld is None:
            continue
        # a merged header cell is one column of its field, not several
        if fld in columns and fld not in ("accounts", "meters"):
            continue
        columns.setdefault(fld, []).append(c)
        labels.setdefault(fld, _text(sheet.value(row + 1, c) if two_row and sheet.value(row + 1, c) else sheet.value(row, c)))
    if "name" not in columns or len(columns) < 3 or not any(f in columns for f in _PLACE_FIELDS):
        return None
    return _Header(row, row + (2 if two_row else 1), columns, labels, _kind_of_table(all_texts))


def _header_candidates(sheet: _Sheet) -> list[_Header]:
    """Every row that reads as a header, nearby two-row forms folded into one table."""
    found: list[_Header] = []
    last = min(len(sheet.grid), MAX_ROWS)
    r = 1
    while r <= last:
        best: _Header | None = None
        if r <= HEADER_SEARCH_ROWS or found:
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
_CSZ_RE = re.compile(r"^(?P<city>.*?)[,\s]+(?P<state>[A-Za-z]{2})[,\s]+(?P<zip>\d{4,5})(?:-\d{4})?$")
_YES = frozenset({"yes", "y", "true", "1", "x", "in", "included", "include", "in scope", "inscope"})
_NO = frozenset({"no", "n", "false", "0", "out", "excluded", "exclude", "out of scope", "not included", "not in scope"})


def _is_total(label: str) -> bool:
    low = label.strip().lower().rstrip(":")
    return low in _TOTAL_LABELS or low.startswith(("total ", "grand total", "subtotal ", "sub-total"))


def _split_ids(value: Any) -> tuple[str, ...]:
    text = _text(value)
    if not text:
        return ()
    parts = [p.strip() for p in re.split(r"[;,/\n|]+", text)]
    return tuple(dict.fromkeys(p for p in parts if p))


def _parse_pct(value: Any, fmt: str | None) -> tuple[float | None, str | None]:
    """A percent as 0-100: 60, "60%", 0.6, "0.6" and a cell formatted as a percent (0.6 shown 60%) all give 60.
    Returns (value, unreadable_text)."""
    if value is None or isinstance(value, bool):
        return None, None
    if isinstance(value, (int, float)):
        number = float(value)
        scaled = number * 100 if (fmt is not None or 0 <= number <= 1) else number
        return round(scaled, 4), None
    text = str(value).strip()
    if not text or text.lower() in {"n/a", "na", "-", "--", "none", "tbd", "not applicable"}:
        return None, None
    percent = text.endswith("%")
    cleaned = text.rstrip("%").strip().replace(",", "")
    try:
        number = float(cleaned)
    except ValueError:
        return None, text
    if not percent and 0 <= number <= 1:
        number *= 100
    return round(number, 4), None


def _parse_flag(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    text = _text(value).lower().replace("✓", "x").replace("✔", "x")
    if text in _YES:
        return True
    if text in _NO:
        return False
    return None


def _zip_text(value: Any) -> str | None:
    text = _text(value)
    if not text:
        return None
    match = re.match(r"^(\d{3,5})(?:-\d{4})?$", text)
    return match.group(1).zfill(5) if match else text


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


def _zip_fits_state(state: str, zip5: str) -> bool | None:
    """None when the state or ZIP cannot be judged."""
    ranges = _ZIP3.get(state.upper())
    if ranges is None or not re.fullmatch(r"\d{5}", zip5):
        return None
    prefix = int(zip5[:3])
    return any(lo <= prefix <= hi for lo, hi in ranges)


def _read_row(sheet: _Sheet, r: int, header: _Header, document: str) -> FacilityRow | None:
    def cell_value(fld: str) -> tuple[Any, int | None]:
        for c in header.columns.get(fld, []):
            v = sheet.value(r, c)
            if _text(v):
                return v, c
        return None, None

    def src(c: int) -> Source:
        return Source(document, sheet.name, _coord(r, c))

    name_value, name_col = cell_value("name")
    name = _text(name_value)
    if name_col is None or not name:
        return None  # blank, or a row without a name (a note, a stray value)
    if _is_total(name):
        return None
    others = [c for c in range(1, sheet.width() + 1) if c != name_col and _text(sheet.value(r, c))]
    if not others and (_NOTE_RE.match(name) or len(name) > 80):
        return None  # a note line

    row = FacilityRow(name=name, source=src(name_col), cells={"name": src(name_col)})
    problems = row.problems

    for fld, attr in (("address", "address"), ("city", "city"), ("egrid", "egrid_subregion")):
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
        row.zip = _zip_text(value)
        row.cells["zip"] = src(col)

    value, col = cell_value("csz")
    if col is not None:
        match = _CSZ_RE.match(_text(value))
        row.cells["city_state_zip"] = src(col)
        if match:
            row.city = row.city or match["city"].strip(" ,") or None
            row.state = row.state or match["state"].upper()
            row.zip = row.zip or _zip_text(match["zip"])
        else:
            row.city = row.city or _text(value)
            problems.append(Problem("city_state_zip_unreadable", f"Could not split '{_text(value)}' into city, state and ZIP.", src(col).cell))

    # one cell holding the whole address ("123 Main St, Austin, TX 78701") when there are no city / state / ZIP columns
    if row.address and not (row.city or row.state or row.zip) and not {"city", "state", "zip", "csz"} & set(header.columns):
        parts = [p.strip() for p in row.address.split(",")]
        if len(parts) >= 3:
            tail = _CSZ_RE.match(", ".join(parts[-2:]))
            if tail:
                row.address = ", ".join(parts[:-2])
                row.city, row.state, row.zip = tail["city"].strip(" ,") or None, tail["state"].upper(), _zip_text(tail["zip"])

    for fld, attr in (("accounts", "account_numbers"), ("meters", "meter_numbers")):
        found: list[str] = []
        for c in header.columns.get(fld, []):
            found.extend(_split_ids(sheet.value(r, c)))
            if _text(sheet.value(r, c)):
                row.cells.setdefault(attr, src(c))
        setattr(row, attr, tuple(dict.fromkeys(found)))

    for fld, attr, label in (("ownership", "ownership_pct", "Ownership"), ("control", "financial_control_pct", "Financial control / JV")):
        for c in header.columns.get(fld, []):
            raw = sheet.value(r, c)
            number, bad = _parse_pct(raw, sheet.formats.get((r, c)))
            if bad is not None:
                problems.append(Problem("pct_unreadable", f"{label} '{bad}' is not a percentage.", src(c).cell))
                continue
            if number is None:
                continue
            setattr(row, attr, number)
            row.cells[attr] = src(c)
            if not 0 <= number <= 100:
                problems.append(Problem("pct_out_of_range", f"{label} {number:g}% is outside 0 to 100.", src(c).cell))
            break

    value, col = cell_value("in_scope")
    if col is not None:
        row.in_scope = _parse_flag(value)
        row.cells["in_scope"] = src(col)
        if row.in_scope is None:
            problems.append(Problem("in_scope_unreadable", f"'{_text(value)}' is not a yes or no.", src(col).cell))

    if not row.address:
        problems.append(Problem("missing_address", f"{name} has no address.", row.source.cell))
    if row.state and row.zip:
        fits = _zip_fits_state(row.state, row.zip)
        if fits is False:
            cell = (row.cells.get("zip") or row.cells.get("city_state_zip") or row.source).cell
            problems.append(Problem("zip_state_mismatch", f"ZIP {row.zip} does not fit state {row.state}.", cell))
    return row


def _read_table(sheet: _Sheet, header: _Header, document: str) -> list[FacilityRow]:
    rows: list[FacilityRow] = []
    for r in range(header.data_start, len(sheet.grid) + 1):
        row = _read_row(sheet, r, header, document)
        if row is not None:
            rows.append(row)
    return rows


def _name_looks_like_names(rows: Sequence[FacilityRow]) -> bool:
    """A facility-name column holds words, not numbers or dates."""
    texty = sum(1 for r in rows if re.search(r"[A-Za-z]{2}", r.name) and not re.fullmatch(r"[\d\W_]+", r.name))
    return texty >= max(MIN_DATA_ROWS, round(0.8 * len(rows)))


def _list_problems(rows: Sequence[FacilityRow]) -> list[Problem]:
    seen: dict[str, list[FacilityRow]] = {}
    for row in rows:
        seen.setdefault(re.sub(r"\s+", " ", row.name).strip().lower(), []).append(row)
    out: list[Problem] = []
    for same in seen.values():
        if len(same) > 1:
            for row in same:
                p = Problem("duplicate_name", f"'{row.name}' appears {len(same)} times in the list.", row.source.cell)
                row.problems.append(p)
    for row in rows:
        out.extend(row.problems)
    return out


def _confidence(header: _Header, rows: Sequence[FacilityRow]) -> float:
    places = sum(1 for f in _PLACE_FIELDS if f in header.columns)
    score = 0.5 + 0.08 * min(places, 3) + (0.06 if len(rows) >= 5 else 0.0)
    score += 0.05 if "egrid" in header.columns or "ownership" in header.columns or "in_scope" in header.columns else 0.0
    flagged = sum(1 for r in rows if r.problems)
    if flagged > 0.2 * len(rows):
        score -= 0.15
    return round(max(0.4, min(score, 0.95)), 2)


# --- the entry point ------------------------------------------------------------------------------
def read_facility_list(data: bytes, filename: str, sheet: str | None = None) -> FacilityListResult:
    """Read the facility list in ``data`` (an xlsx or csv file named ``filename``).

    ``sheet`` names the tab to read inside a workbook; without it every visible tab is looked at, and exactly one must
    read as a facility list. Never raises on a bad file: it returns ``refusal='unreadable_file'``.
    """
    document = PurePath(filename).name
    suffix = PurePath(filename).suffix.lower()
    try:
        if suffix in (".csv", ".tsv", ".txt"):
            sheets = _sheets_from_csv(data)
        elif suffix in (".xlsx", ".xlsm"):
            sheets = _sheets_from_xlsx(data, sheet)
        else:
            return _nothing("unreadable_file", f"{document} is not an xlsx or csv file.")
    except Exception:  # a corrupt or password-protected file is a refusal, not a crash
        return _nothing("unreadable_file", f"{document} could not be opened.")

    found: list[tuple[_Sheet, _Header, list[FacilityRow]]] = []
    for sh in sheets:
        for header in _header_candidates(sh):
            if header.refused is not None:
                continue
            rows = _read_table(sh, header, document)
            if len(rows) >= MIN_DATA_ROWS and _name_looks_like_names(rows):
                found.append((sh, header, rows))

    if not found:
        return _nothing("not_a_facility_list", f"{document} does not read as a facility list.")
    if len(found) > 1:
        where = [(sh.name, h.row) for sh, h, _ in found]
        problem = Problem("two_candidate_tables", f"{document} has {len(found)} tables that could be the facility list: "
                          + ", ".join(f"{n or 'file'} row {r}" for n, r in where) + ". Choose one.")
        return FacilityListResult([], 0.0, [problem], refusal="two_candidate_tables", candidates=where)

    sh, header, rows = found[0]
    problems = _list_problems(rows)
    return FacilityListResult(
        rows=rows, confidence=_confidence(header, rows), problems=problems, sheet=sh.name, header_row=header.row,
        columns={f: t for f, t in header.labels.items()},
    )


def _nothing(refusal: str, message: str) -> FacilityListResult:
    return FacilityListResult([], 0.0, [Problem(refusal, message)], refusal=refusal)

