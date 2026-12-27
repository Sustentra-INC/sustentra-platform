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

Pure functions; the caller (``api/methodology_review``) loads the documents.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from backend.app.services import facility_identifiers as ids
from backend.app.services.company_column.grid import Cell, Grid

LIST_TYPES = ("CT-GHG-FACSRCLIST", "CT-FACILITY-NAME")
DRAFT_KEY = "facilityDraft"  # the reviewer's edits of the suggested list, saved with Setup's settings
ACCEPTED_KEY = "facilityList"  # which suggested list was accepted (action-owned)
# What fits in the engagement settings (64 KB) with addresses and numbers.
MAX_FACILITIES = 150
MAX_TEXT = 200
MAX_HEADING = 60

_NAME_HEADER = re.compile(r"^(?:facility or site|facility/site|facility|site|building)(?: name)?$")
_ADDRESS_HEADER = re.compile(r"\baddress\b|^location$")
_ACCOUNT_HEADER = re.compile(r"\b(?:account|acct)\b\.?\s*(?:number|no\.?|#|id)?s?$")
_METER_HEADER = re.compile(r"\bmeter\b\s*(?:number|no\.?|#|id)?s?$")
_STATUS_HEADER = re.compile(r"\bstatus\b|\bscope\b|\bboundary\b|\bincluded\b")
_SHARE_HEADER = re.compile(r"joint venture|\bjv\b|ownership|equity (?:share|interest|%)")
_LIST_SHEET = re.compile(r"^(?:list of )?(?:facilit(?:y|ies)|sites?)(?: (?:and sites?|list|register))?(?: list)?$")
# A status cell (or record status) that says, on its own, the facility is out; never a word found inside a sentence.
_OUT_STATUS = re.compile(r"^(?:out[ -]of[ -](?:scope|boundary)|excluded|not included|outside (?:the )?boundary)\.?$")
# A section heading or sheet name opens an excluded (or included) section only when it names facilities or sites.
_PLACES = re.compile(r"\b(?:facilit(?:y|ies)|sites?|locations?|buildings?)\b")
_OUT_WORDS = re.compile(r"\bout[ -]of[ -](?:scope|boundary)\b|\bexcluded\b|\bexclusions\b|\bnot in (?:scope|the boundary)\b|"
                        r"\bnot included\b|\boutside (?:the )?(?:scope|boundary)\b")
_IN_WORDS = re.compile(r"\bincluded\b|\bin[ -](?:scope|boundary)\b")
_PERCENT = re.compile(r"^(\d{1,3}(?:\.\d+)?)\s*(%?)$")


def key_of(name: Any) -> str:
    return " ".join(str(name or "").split()).casefold()


def _clean(value: Any) -> str:
    return " ".join(str(value or "").split())[:MAX_TEXT]


def _row(name: str, source: Mapping[str, Any], *, address: str = "", accounts: Iterable[str] = (),
         meters: Iterable[str] = (), jv: float | None = None, excluded: bool = False) -> dict[str, Any]:
    return {"name": name, "address": address, "accounts": list(accounts), "meters": list(meters), "jv": jv,
            "excluded": excluded, "source": dict(source)}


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
            if not name:
                continue
            address, _ = _field_value(record, "location")
            status, _ = _field_value(record, "operating_status")
            out.append(_row(name, {"document_id": str(doc.document_id), "file_name": doc.document.get("file_name"),
                                   "quote": name, "source_reference": found.source_reference},
                            address=address, excluded=bool(_OUT_STATUS.match(status.casefold()))))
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
                              ("meter", _METER_HEADER), ("status", _STATUS_HEADER), ("share", _SHARE_HEADER)):
            if pattern.search(label):
                columns.setdefault(kind, []).append(cell.column)
                break
    if "name" not in columns or ("address" not in columns and not _LIST_SHEET.match(key_of(sheet))):
        return None
    return columns


def _out_of_scope(header: str, value: str) -> bool:
    text = key_of(value)
    if _OUT_STATUS.match(text):
        return True
    label = key_of(header)
    if ("in scope" in label or "included" in label) and text in ("no", "n"):
        return True
    return "excluded" in label and text in ("yes", "y")


def _heading(text: str) -> bool | None:
    """A short heading (or sheet name) naming facilities or sites: True when it opens an excluded section, False an
    included one, None when it is neither."""

    label = key_of(text)
    if len(label) > MAX_HEADING or not _PLACES.search(label):
        return None
    if _OUT_WORDS.search(label):
        return True
    return False if _IN_WORDS.search(label) else None


def from_grid(grid: Grid, document_id: str, file_name: str | None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for sheet in grid.sheets:
        columns: dict[str, list[int]] | None = None
        labels: dict[int, str] = {}
        section_out, previous = _heading(sheet) is True, 0
        for number in grid.rows(sheet):
            row = grid.row(sheet, number)
            found = _header(row, sheet)
            if found:
                columns, labels, previous = found, {c.column: c.text for c in row}, number
                continue
            if len(row) == 1 and (opened := _heading(row[0].text)) is not None:
                # A heading only outside a table: before one, or after a blank row. Inside it, it is not a facility.
                if columns is None or number - previous > 1:
                    section_out, previous = opened, number
                continue
            if columns is None:
                continue
            if number - previous > 2:  # the table ended
                columns = None
                continue
            previous = number
            cells = {c.column: c for c in row}
            name_cell = cells.get(columns["name"][0])
            name = _clean(name_cell.text) if name_cell else ""
            if (name_cell is None or not name or name_cell.number is not None or key_of(name).startswith("total")
                    or (len(row) == 1 and "address" in columns)):  # a note under the table
                continue
            address = ", ".join(_clean(cells[c].text) for c in columns.get("address", []) if c in cells)[:MAX_TEXT]
            excluded = section_out or any(_out_of_scope(labels[c], cells[c].text)
                                          for c in columns.get("status", []) if c in cells)
            jv = next((s for s in (_share(cells.get(c)) for c in columns.get("share", [])) if s is not None), None)
            out.append(_row(
                name, {"document_id": document_id, "file_name": file_name, "quote": name,
                       "source_reference": {"sheet_name": sheet, "cell_or_range": name_cell.ref}},
                address=address,
                accounts=[n for c in columns.get("account", []) if c in cells for n in _numbers(cells[c].text)],
                meters=[n for c in columns.get("meter", []) if c in cells for n in _numbers(cells[c].text)],
                jv=jv, excluded=excluded))
    return out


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
    slug = re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-")[:40].strip("-")
    return slug or hashlib.sha256(name.encode()).hexdigest()[:12]


def suggest(records: Sequence[dict[str, Any]], tables: Sequence[dict[str, Any]], entities: Sequence[dict[str, Any]],
            existing: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """``{signature, facilities, excluded}``. A suggested facility that matches an existing one by name keeps its id
    (placements survive) and what the document does not give (grid region, shares, numbers, codes)."""

    merged: dict[str, dict[str, Any]] = {}
    for row in [*records, *tables] or list(entities):
        kept = merged.setdefault(key_of(row["name"]), {**row, "accounts": list(row["accounts"]),
                                                       "meters": list(row["meters"])})
        if kept is row:
            continue
        kept["address"] = kept["address"] or row["address"]
        kept["jv"] = kept["jv"] if kept["jv"] is not None else row["jv"]
        kept["excluded"] = kept["excluded"] and row["excluded"]  # out only when no row has it in
        for numbers in ("accounts", "meters"):
            kept[numbers] += [n for n in row[numbers] if n not in kept[numbers]]
    excluded = [{"name": r["name"], "source": r["source"]} for r in merged.values() if r["excluded"]]

    before: dict[str, Mapping[str, Any]] = {}
    for facility in existing:
        for name in (facility.get("listKey"), facility.get("name")):
            if name:
                before.setdefault(key_of(name), facility)
    listed = [(k, r) for k, r in merged.items() if not r["excluded"]]
    omitted = max(0, len(listed) - MAX_FACILITIES)
    listed = listed[:MAX_FACILITIES]
    matched: dict[str, str] = {}  # the ids of the matching facilities are taken before any new one is made
    taken: set[str] = set()
    for key, _ in listed:
        facility_id = str((before.get(key) or {}).get("facilityId") or "")
        if facility_id and facility_id not in taken:
            matched[key] = facility_id
            taken.add(facility_id)
    facilities: list[dict[str, Any]] = []
    for key, row in listed:
        old = before.get(key) or {}
        facility_id = matched.get(key, "")
        if not facility_id:
            facility_id = base = f"facility-{_slug(key)}"
            n = 1
            while facility_id in taken:
                n += 1
                facility_id = f"{base}-{n}"
        taken.add(facility_id)
        entry: dict[str, Any] = {k: old[k] for k in ("gridRegion", "sharePct", "jointVenturePct", "codes",
                                                     ids.KINDS[ids.ACCOUNT][0], ids.KINDS[ids.METER][0],
                                                     "address") if old.get(k) not in (None, "", [])}
        entry.update({"facilityId": facility_id, "name": row["name"], "listKey": key, "source": row["source"]})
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
    return {"signature": signature, "facilities": facilities, "excluded": excluded, "omitted": omitted}


def state_of(suggestion: Mapping[str, Any], settings: Mapping[str, Any] | None) -> str:
    """``pending`` (the company's list waits for Accept), ``accepted`` or ``none`` (no document lists a facility)."""

    if not suggestion.get("facilities"):
        return "none"
    accepted = (settings or {}).get(ACCEPTED_KEY)
    same = isinstance(accepted, Mapping) and accepted.get("signature") == suggestion["signature"]
    return "accepted" if same else "pending"
