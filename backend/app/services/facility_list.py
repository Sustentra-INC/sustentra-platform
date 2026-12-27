"""The company's facility list, read from the company's documents (PRO-121).

Claire (24 Dec): facilities come from the company's document; the list is accepted as a whole and takes over
``settings.facilities`` then. A facility the company lists as out of scope is not in the list at all: it goes to the
"Regions or specific facilities excluded from organizational boundary" item. Her sheet (Methodology review, row 6): the
names and shares are editable and a facility can be added, on Methodology review only.

Deterministic, no AI call. It reads only what is already there, in this order (rows with one name and the same or no
address are one facility: the first value found wins, account and meter numbers are joined; the same name at another
address is another facility):

1. facility list documents (``CT-GHG-FACSRCLIST``, ``CT-FACILITY-NAME``): the name and location of each extracted record
   (a rejected value is not read);
2. workbook and CSV tables (``facility_tables``), which are also the only place a facility is left out from;
3. only when neither gives a facility, the facilities the AI read of the summary documents named on the entity rows.

What the reviewer did stays when the documents change: a name they gave, a facility they added, one they removed.

Pure functions; the caller (``api/methodology_review``) loads the documents.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from typing import Any

from backend.app.reference.emission_factor_loader import default_emission_factor_reference
from backend.app.services import facility_identifiers as ids
from backend.app.services.calc_trace.electricity import facility_region
from backend.app.services.calculation_lines import facility_anchor_id, slug
from backend.app.services.facility_tables import KNOWN_REASONS, clean, key_of, row_of, says_in, unread_row
from backend.app.services.reviewed_evidence import same_address

LIST_TYPES = ("CT-GHG-FACSRCLIST", "CT-FACILITY-NAME")
DRAFT_KEY = "facilityDraft"  # the reviewer's edits of the suggested list, saved with Setup's settings
SHARES_KEY = "facilityShares"  # consolidation_basis.ACCEPTED_KEY: the shares an Accept recorded, by facility
ACCEPTED_KEY = "facilityList"  # which suggested list was accepted (action-owned)
# The facility list's own cap in the engagement settings (not part of the 64 KB of the rest): about 860 bytes for each of
# 500 facilities; one with an address and a dozen account and meter numbers takes about 500. A save carries the list and
# the draft of a new one, and the proxy (Caddyfile) refuses a body over 1 MB, so the two together must stay under it.
MAX_LIST_BYTES = 420 * 1024
SHOWN_UNREAD = 3  # how many rows of a file that could not be read are shown
AT = " @@ "  # in the key of a facility that shares its name with one at another address
MAX_EXCLUDED_TEXT = 2000  # methodology_review.MAX_TEXT: what the exclusions item holds


# --- extracted records ---------------------------------------------------------------------------------------------
def _field_value(record: Any, name: str) -> tuple[str, Any]:
    found = record.fields.get(name)
    if found is None or found.status == "rejected":
        return "", None
    value = found.value if found.value is not None else found.extracted
    return clean(value), found


def from_records(docs: Iterable[Any]) -> list[dict[str, Any]]:
    """``docs``: the Evidence tree's loaded documents (``document_id``, ``document``, ``canonical_type_id``,
    ``records``). A record is one row without the rest of its table (its other columns, its footnotes), so it never leaves
    a facility out; one that says the facility is in scope keeps it in."""

    out: list[dict[str, Any]] = []
    for doc in docs:
        if doc.canonical_type_id not in LIST_TYPES:
            continue
        for record in doc.records:
            source = {"document_id": str(doc.document_id), "file_name": doc.document.get("file_name")}
            name, found = _field_value(record, "facility_name")
            address, _ = _field_value(record, "location")
            if not name:
                raw = record.fields.get("facility_name")
                if address and (raw is None or raw.status != "rejected"):  # a reviewer's rejection is not a gap
                    out.append(unread_row(address, source))
                continue
            status, _ = _field_value(record, "operating_status")
            out.append(row_of(name, {**source, "quote": name, "source_reference": found.source_reference},
                              address=address, excluded=False if says_in(status) else None))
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
        out += [row_of(clean(n), source) for n in value.get("facilities") or [] if clean(n)]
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


def _match(listed: Mapping[str, Mapping[str, Any]], existing: Sequence[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    """The existing facility of each listed one: by the name its document gave it (``listKey``), else by its name, the one
    with its key or address first. An existing facility is matched once."""

    out: dict[str, Mapping[str, Any]] = {}
    used: set[int] = set()
    for field in ("listKey", "name"):
        by: dict[str, list[int]] = {}
        for i, facility in enumerate(existing):
            if facility.get(field):
                by.setdefault(key_of(facility[field]).split(AT)[0], []).append(i)
        for near in (True, False):
            for key, row in listed.items():
                left = [] if key in out else [i for i in by.get(key_of(row["name"]), []) if i not in used]
                found = next((i for i in left if not near or key_of(existing[i].get("listKey")) == key
                              or same_address(existing[i].get("address"), row["address"])), None)
                if found is not None:
                    out[key] = existing[found]
                    used.add(found)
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


def excluded_text(excluded: Iterable[Mapping[str, Any]]) -> str:
    """The excluded facilities as the exclusions item names them, with the company's reason when it gave one."""

    return "; ".join(f"{e['name']} ({e['reason']})" if e.get("reason") else str(e["name"]) for e in excluded)


def _said_excluded(rows: Sequence[Mapping[str, Any]], exclusions: str | None) -> tuple[set[str], list[dict[str, Any]]]:
    """Of the facilities the company leaves out, those the exclusions item names or will name: a facility is never both
    out of the list and unnamed there. ``exclusions``: the item's text when it is not this list's to write. It names a
    facility only as a whole entry between semicolons, ``Name`` or ``Name (reason)`` with a reason we know: "Reno (still
    counted)" could not be read, and is the second answer."""

    if exclusions is None:
        taken: list[Mapping[str, Any]] = []
        for row in rows:
            if len(excluded_text([*taken, row])) <= MAX_EXCLUDED_TEXT:
                taken.append(row)
        return {key_of(r["name"]) for r in taken}, []
    said, unread, names = set(), [], {key_of(r["name"]) for r in rows}
    for entry in map(clean, re.findall(r"(?:[^;(]|\([^()]*\)|\()+", exclusions)):
        named = re.fullmatch(r"(.*?)\s*\(([^()]*)\)", entry)
        if key_of(entry) in names:
            said.add(key_of(entry))
        elif named and key_of(named[1]) in names:
            if KNOWN_REASONS.match(key_of(named[2])):
                said.add(key_of(named[1]))
            else:
                unread.append(unread_row(entry, {}))
    return said, unread


def _merged(rows: Iterable[Mapping[str, Any]]) -> tuple[dict[str, dict[str, Any]], int]:
    """The facilities the rows name, and how many rows only repeat one. One name is one facility, but for rows that give it
    different addresses: each address is a facility then, and a row with none says only that it is not left out."""

    by_name: dict[str, list[dict[str, Any]]] = {}
    repeated = 0
    numbered = [{**row, "at": i} for i, row in enumerate(rows)]
    for row in sorted(numbered, key=lambda r: not r["address"]):
        sites = by_name.setdefault(key_of(row["name"]), [])
        same = [s for s in sites if not row["address"] or same_address(s["address"], row["address"])]
        if not same:
            sites.append({**row, "accounts": list(row["accounts"]), "meters": list(row["meters"])})
            continue
        repeated += 1
        for kept in same:  # out only when a document leaves it out and none has it in
            if row["excluded"] is not None:
                kept["excluded"] = row["excluded"] and kept["excluded"] is not False
        if len(same) > 1:
            continue
        kept = same[0]
        if row["at"] < kept["at"]:
            kept.update({k: row[k] for k in ("at", "name", "source")})
        kept["reason"] = kept["reason"] or row["reason"]
        kept["jv"] = kept["jv"] if kept["jv"] is not None else row["jv"]
        for numbers in ("accounts", "meters"):
            kept[numbers] += [n for n in row[numbers] if n not in kept[numbers]]
    found = {name if len(sites) == 1 else f"{name}{AT}{key_of(s['address'])}":
             {**s, "excluded": bool(s["excluded"]) and len(sites) == 1} for name, sites in by_name.items() for s in sites}
    return dict(sorted(found.items(), key=lambda item: item[1]["at"])), repeated


def _by_file(unread: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The rows that could not be read, by the file they are in (none: an entry of the exclusions item)."""

    out: dict[Any, dict[str, Any]] = {}
    for row in unread:
        file = out.setdefault(row["source"].get("document_id"), {"file_name": row["source"].get("file_name"), "count": 0, "rows": []})
        file["count"] += 1
        file["rows"] = [*file["rows"], row["text"]][:SHOWN_UNREAD]
    return list(out.values())


def suggest(records: Sequence[dict[str, Any]], tables: Sequence[dict[str, Any]], entities: Sequence[dict[str, Any]],
            existing: Sequence[Mapping[str, Any]] = (), unread_documents: Sequence[Mapping[str, Any]] = (), *,
            earlier: Sequence[Mapping[str, Any]] = (), accepted: Sequence[Mapping[str, Any]] = (),
            removed: Collection[str] = (), exclusions: str | None = None) -> dict[str, Any]:
    """``{signature, facilities, excluded, removed, repeated, unread, unread_rows, unread_documents, documents, names_only}``.

    ``existing``: the list as the reviewer has it. A suggested facility that matches one of it by name keeps its id
    (placements survive), a name the reviewer gave it, and what the document does not give (grid region, shares, numbers,
    codes); one the reviewer added is in the list whatever the documents say. ``earlier``: facilities that only lend their
    id and values. ``accepted``: facilities a reviewer accepted: one the documents no longer name stays until it is removed,
    so an Accept never drops its emissions unseen. ``removed``: the names (``listKey``) the reviewer took out, which stay
    out. ``exclusions``: see ``_said_excluded``. ``repeated``: how many rows name a facility another row gave. ``unread``: how
    many rows could not be read (``unread_rows``: their first ones by file); while there is one, nobody is left out.
    ``unread_documents``: the workbooks that could not be read (``{document_id, file_name, is_list}``); ``documents``: the
    ids of the documents that gave a facility; ``names_only``: no document lists one, the names are the entity rows'."""

    as_tables = {r["source"].get("document_id") for r in tables}  # their records are the same rows, read once more
    in_tables = {(r["source"].get("document_id"), key_of(r["name"])) for r in tables if not r.get("unread")}
    unread = [r for r in [*records, *tables] if r.get("unread") and not (r in records and r["source"].get("document_id") in as_tables)]
    listed_rows = []
    for row in (r for r in [*records, *tables] if not r.get("unread")):
        if row["excluded"] is None:
            again = (row["source"].get("document_id"), key_of(row["name"])) in in_tables
            # another document names it and does not leave it out
            row = {**row, "address": ""} if again else {**row, "excluded": False}
        listed_rows.append(row)
    merged, repeated = _merged(listed_rows or entities)
    said, not_read = _said_excluded([r for r in merged.values() if r["excluded"]], exclusions)
    unread += not_read
    for row in merged.values():
        row["excluded"] = row["excluded"] and not unread and key_of(row["name"]) in said
    # What the documents say (never ids or reviewer values): a new signature means the list is suggested again.
    says = sorted([k, r["address"], sorted(r["accounts"]), sorted(r["meters"]), r["jv"], r["excluded"]]
                  for k, r in merged.items())
    signature = hashlib.sha256(json.dumps(says).encode()).hexdigest()[:16]
    added = {key_of(f.get(k)) for f in existing if f.get("added") for k in ("listKey", "name")}
    for key, row in merged.items():  # one the reviewer added is in, whatever a document says
        row["excluded"] = row["excluded"] and not added & {key, key_of(row["name"])}
    left_out = [{"name": r["name"], "reason": r["reason"], "source": r["source"]} for r in merged.values() if r["excluded"]]

    listed = {k: r for k, r in merged.items() if not r["excluded"]}
    mine = _match(listed, existing)
    gone = {key_of(k) for k in removed} - set(mine)
    listed = {k: r for k, r in listed.items() if k not in gone}
    matched = {**_match({k: r for k, r in listed.items() if k not in mine}, earlier), **mine}
    ids_of = _ids(list(listed), matched, [*existing, *earlier])
    facilities: list[dict[str, Any]] = []
    for key, row in listed.items():
        old = matched.get(key) or {}
        entry: dict[str, Any] = {k: old[k] for k in ("gridRegion", "sharePct", "jointVenturePct", "codes", "added",
                                                     ids.KINDS[ids.ACCOUNT][0], ids.KINDS[ids.METER][0],
                                                     "address") if old.get(k) not in (None, "", [])}
        # A name that is not the one the document gave is the reviewer's.
        renamed = old.get("listKey") and str(old.get("name") or "").strip() and key_of(old["name"]) != old["listKey"].split(AT)[0]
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
    if facilities or left_out:  # with nothing from the documents there is no list to suggest, and the reviewer's stands
        used = {id(f) for f in matched.values()}
        facilities += [dict(f) for f in existing if f.get("added") and id(f) not in used]
        out = {*gone, *(k for k, r in merged.items() if r["excluded"])}
        # With a ``listKey``, so that a removal is remembered for one typed in before the lists too.
        facilities += [{**f, "listKey": f.get("listKey") or key_of(f["name"])} for f in accepted if not f.get("added")
                       and id(f) not in used and not out & {key_of(f.get("listKey")), key_of(f["name"])}]
    return {"signature": signature, "facilities": facilities, "excluded": left_out, "removed": sorted(gone),
            "repeated": repeated, "unread": len(unread), "unread_rows": _by_file(unread), "unread_documents": [dict(d) for d in unread_documents],
            "documents": sorted({str(r["source"].get("document_id")) for r in listed_rows}),
            "names_only": bool(facilities) and not listed_rows}


def reviewer_of(settings: Mapping[str, Any] | None) -> dict[str, Any]:
    """``suggest``'s ``existing``, ``earlier``, ``accepted`` and ``removed``: the list as the reviewer last left it. The
    saved edits of a list that waits for Accept come before the facility list, whose other facilities then only lend their
    values, and stay when they were accepted. A facility with no grid region takes the one chosen for it earlier under
    Recalculation inputs: that choice goes by its name, which the company's list may write another way."""

    chosen = ((settings or {}).get("recalculation") or {}).get("grid_regions") or {}
    current = [{**f, "gridRegion": region[0]} if not f.get("gridRegion") and (region := facility_region(
                   None, chosen.get(f["name"]), default_emission_factor_reference())) else f
               for f in (settings or {}).get("facilities") or [] if isinstance(f, dict) and f.get("name")]
    shares = ((settings or {}).get(SHARES_KEY) or {}).get("shares") or {}
    agreed = [f for f in current if accepted_of(settings) or facility_anchor_id(f) in shares]
    draft = (settings or {}).get(DRAFT_KEY)
    if not isinstance(draft, Mapping):
        return {"existing": current, "earlier": [], "accepted": agreed,
                "removed": (accepted_of(settings) or {}).get("removed") or []}
    edited = [f for f in draft.get("facilities") or [] if isinstance(f, dict)]
    held = {facility_anchor_id(e) for e in edited}
    return {"existing": edited, "removed": draft.get("removed") or [],
            "earlier": [f for f in current if facility_anchor_id(f) not in held],
            "accepted": [f for f in agreed if facility_anchor_id(f) not in held]}


# --- what waits for Accept -------------------------------------------------------------------------------------------
def _as_stored(facilities: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Facilities as an Accept stores them: without where they were read and without empty fields."""

    return [{k: v for k, v in f.items() if k != "source" and v not in (None, "", [])} for f in facilities]


def _draft_for(settings: Mapping[str, Any] | None, signature: Any) -> Mapping[str, Any] | None:
    """The saved edits of the suggested list with this signature, or None."""

    draft = (settings or {}).get(DRAFT_KEY)
    return draft if isinstance(draft, Mapping) and draft.get("signature") == signature else None


def waiting(suggestion: Mapping[str, Any], settings: Mapping[str, Any] | None) -> tuple[list[dict[str, Any]], list[str]]:
    """The list that waits for Accept (the suggested one, or the reviewer's saved edits of it), as it will be stored, and
    the names the reviewer removed from it."""

    left = _draft_for(settings, suggestion["signature"]) or suggestion
    return _as_stored(left.get("facilities") or []), list(left.get("removed") or [])


def same_list(shown: Iterable[Mapping[str, Any]], stored: Iterable[Mapping[str, Any]]) -> bool:
    """Whether the page shows the stored list (``listKey`` is the server's: a save can add one the page has not read)."""

    def bare(facilities: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
        return [{k: v for k, v in f.items() if k != "listKey"} for f in _as_stored(facilities)]

    return bare(shown) == bare(stored)


def view(suggestion: Mapping[str, Any], settings: Mapping[str, Any] | None) -> dict[str, Any]:
    """The list as the page shows it: ``suggest`` with its ``state``, the names of the workbooks that could not be read
    (``unread_documents``) and of those that hold back an updated list (``blocked_by``)."""

    held = {str(d["document_id"]) for d in blocking(suggestion, settings)}
    return {**{k: v for k, v in suggestion.items() if k != "documents"},
            "state": state_of(suggestion, settings),
            "unread_documents": [d["file_name"] for d in suggestion["unread_documents"] if d["document_id"] not in held],
            "blocked_by": [d["file_name"] for d in suggestion["unread_documents"] if d["document_id"] in held]}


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


# --- saves -----------------------------------------------------------------------------------------------------------
NOT_SAVED = "The facility list changed after you opened it, so your facility changes were not saved."


def rev_of(settings: Mapping[str, Any] | None) -> str:
    """The version of the facility box: the facility list, the edits of a waiting one and which one was accepted."""

    held = [(settings or {}).get(k) for k in ("facilities", DRAFT_KEY, ACCEPTED_KEY)]
    return hashlib.sha256(json.dumps(held, sort_keys=True).encode()).hexdigest()[:16]


def merge_save(sent: Mapping[str, Any], stored: Mapping[str, Any] | None,
               made_from: str | None) -> tuple[dict[str, Any], bool]:
    """The settings of a save with the facility list it leaves, and whether facility changes in it were not taken.

    ``facilities`` and ``facilityDraft`` are sent only by a page that edited them, whole: without them the stored ones
    stay. A change is taken only when it was made from the box as it is stored (``made_from`` is its ``rev_of``), whoever
    or whatever tab changed it since. A company facility no longer in an accepted list is remembered as removed."""

    before = stored or {}
    out = {k: v for k, v in sent.items() if k not in ("facilities", DRAFT_KEY, ACCEPTED_KEY)}
    out.update({k: before[k] for k in ("facilities", DRAFT_KEY, ACCEPTED_KEY) if k in before})
    changed = {k: sent[k] for k in ("facilities", DRAFT_KEY) if k in sent and (sent[k] or None) != (before.get(k) or None)}
    if not changed:
        return out, False
    if made_from != rev_of(before):
        return out, True
    if "facilities" in changed:
        current = [f for f in before.get("facilities") or [] if isinstance(f, dict)]
        out["facilities"] = _with_keys(changed["facilities"], current)
        if accepted := accepted_of(before):
            kept = {key_of(f.get(k)) for f in out["facilities"] for k in ("listKey", "name")}
            gone = {*(accepted.get("removed") or []), *(f["listKey"] for f in current if f.get("listKey"))} - kept
            out[ACCEPTED_KEY] = {**accepted, "removed": sorted(gone)}
    if DRAFT_KEY in changed:
        out.pop(DRAFT_KEY, None)
        if draft := changed[DRAFT_KEY]:
            out[DRAFT_KEY] = {k: draft[k] for k in ("signature", "facilities", "removed") if k in draft}
    return out, False


def _with_keys(facilities: Iterable[Mapping[str, Any]], current: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The facilities of a save, each still tied to the name its document gives it: the stored ``listKey``, and for a
    facility from before the lists that was renamed, the name it had."""

    before = {str(f["facilityId"]): f for f in current if f.get("facilityId")}
    out = []
    for facility in facilities:
        old = before.get(str(facility.get("facilityId") or "")) or {}
        key = old.get("listKey") or facility.get("listKey") or (
            key_of(old.get("name")) if key_of(facility.get("name")) != key_of(old.get("name")) and not old.get("added") else "")
        out.append({**facility, **({"listKey": key} if key else {})})
    return out
