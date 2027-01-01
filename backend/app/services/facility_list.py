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
2. workbook and CSV tables (``facility_tables``), which are also the only place a facility is left out from.

When neither gives a facility there is no suggested list: the reviewer's own stands, whole.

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
from backend.app.services import facility_choices
from backend.app.services import facility_identifiers as ids
from backend.app.services.calc_trace.electricity import facility_region
from backend.app.services.calculation_lines import facility_anchor_id, slug
from backend.app.services.facility_tables import KNOWN_REASONS, clean, differing_repeats, key_of, row_of, says_in, says_why_out, unread_row
from backend.app.services.reviewed_evidence import place_of, same_address, with_address, without_address

LIST_TYPES = ("CT-GHG-FACSRCLIST", "CT-FACILITY-NAME")
DRAFT_KEY = "facilityDraft"  # the reviewer's edits of the suggested list, saved with Setup's settings
SHARES_KEY = "facilityShares"  # consolidation_basis.ACCEPTED_KEY: the shares an Accept recorded, by facility
ACCEPTED_KEY = "facilityList"  # which suggested list was accepted (action-owned)
# The facility list's own cap in the engagement settings (not part of the 64 KB of the rest): about 860 bytes for each of
# 500 facilities; one with an address and a dozen account and meter numbers takes about 500. A save carries the list and
# the draft of a new one, and the proxy (Caddyfile) refuses a body over 1 MB, so the two together must stay under it.
MAX_LIST_BYTES = 420 * 1024
SHOWN_UNREAD = 3  # how many rows of a file that could not be read are shown
AT = " @@ "  # between the name and the address in a facility's key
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


def _subregion(stated: Any) -> str:
    """The eGRID subregion a document's grid region names, by its code or its name written out; "" for anything else
    ("n/a", a state, a utility): a region is never worked out."""

    said = key_of(stated)
    return next((str(r["egrid_subregion"]) for r in default_emission_factor_reference().egrid_subregions()
                 if said in (key_of(r["egrid_subregion"]), key_of(r["name"]))), "")


def _region_of(row: Mapping[str, Any]) -> str:
    return "" if row.get("region_differs") else _subregion(row.get("region"))


# --- rows that only suggest -------------------------------------------------------------------------------------------
def _only_suggests(row: Mapping[str, Any]) -> bool:
    """A row of a table written in a report, or of an earlier year's workbook."""

    return bool(row.get("report") or row.get("earlier"))


def _one_site(one: str, other: str) -> bool:
    """Whether a report's address and another's, for one name, are one site: either has none, they are the same, or one
    gives no street and the city (and the state, where both do) agree."""

    if not one or not other or same_address(one, other):
        return True
    a, b = place_of(one), place_of(other)
    return not (a.street and b.street) and bool(a.city) and a.city == b.city and (not a.state or not b.state or a.state == b.state)


def _contradicts(facility: Mapping[str, Any], region: str) -> bool:
    """Whether a facility has another grid region than the one a document states."""

    own = facility.get("gridRegion")
    return bool(region and own and (_subregion(own) or own) != region)


def _add_suggestions(merged: dict[str, dict[str, Any]], rows: Sequence[Mapping[str, Any]]) -> tuple[int, list[dict[str, Any]]]:
    """Add what the rows that only suggest bring: a facility nobody else lists, and for one somebody does, the fields that
    are empty there (``fill``). They never change a value, a source or who is excluded, and an earlier year's row gives no
    share. Returns how many repeated a facility, and those that could not be told apart."""

    found, repeated, unclear = _merged([
        {**{k: v for k, v in r.items() if k not in ("rest", "line")}, "excluded": False, "reason": "",
         **({"jv": None, "region": ""} if r.get("earlier") else {})} for r in rows])
    listed = list(merged)
    for key, row in found.items():
        if "jv_source" in row:  # of the rows put together, the one with the share is the one named
            row = {**row, "source": row["jv_source"]}
        same = [k for k in listed if key_of(merged[k]["name"]) == key_of(row["name"])
                and _one_site(merged[k]["address"], row["address"])]
        if not same:
            merged[key] = {**row, "suggested": True}
            continue
        repeated += 1
        if len(same) > 1:
            continue
        kept = merged[same[0]]
        fill = kept.setdefault("fill", {})
        # No grid region: it would be shown beside a document that does not state it. Nor a share beside one the
        # listing document does state.
        values = {"address": row["address"], "accounts": row["accounts"], "meters": row["meters"],
                  "jv": None if _region_of(kept) else row["jv"]}
        for field, value in values.items():
            if value not in (None, "", []) and kept.get(field) in (None, "", []) and field not in fill:
                fill[field] = value
                if field == "jv":
                    fill["source"], fill["region"] = row["source"], _region_of(row)
    return repeated, unclear


# --- the suggested list ---------------------------------------------------------------------------------------------
def _slug(name: str) -> str:
    """The name in an id. One cut short, or with nothing usable in it, ends in a hash of the whole name."""

    full = re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-")
    if full and len(full) <= 40:
        return full
    return f"{full[:40].strip('-')}-{_hash(name)}".strip("-")


def _hash(name: str) -> str:
    return hashlib.sha256(name.encode()).hexdigest()[:8]


def list_key(name: Any, address: Any) -> str:
    """What a document's facility goes by (``listKey``): its name as the document writes it, and its address if it has one."""

    return f"{key_of(name)}{AT}{key_of(address)}" if key_of(address) else key_of(name)


def _parts(key: Any) -> tuple[str, str]:
    name, _, address = key_of(key).partition(AT)
    return name, address


def _address_of(facility: Mapping[str, Any]) -> str:
    return str(facility.get("address") or "") or _parts(facility.get("listKey"))[1]


def _plain_name(facility: Mapping[str, Any]) -> str:
    """A facility's name without the address a shared name is shown with."""

    name = clean(facility.get("name"))
    for address in (facility.get("address"), _parts(facility.get("listKey"))[1]):
        name = without_address(name, address)
    return name


def _may_be(one: str, other: str) -> bool:
    """Whether two keys can be one site: the same name, and the same address unless one has none."""

    (name, address), (its_name, its_address) = _parts(one), _parts(other)
    return name == its_name and (not address or not its_address or same_address(address, its_address))


def _left(facilities: Sequence[Mapping[str, Any]], out: Iterable[str]) -> list[Mapping[str, Any]]:
    """The facilities without those named in ``out`` (keys): the one with that name and address, or the only one with the
    name when one of the two has no address."""

    left = list(facilities)
    for key in out:
        fits = [f for f in left if any(_may_be(key, list_key(name, _address_of(f))) for name in _names(f))]
        same = [f for f in fits if place_of(_address_of(f)) == place_of(_parts(key)[1]) or same_address(_address_of(f), _parts(key)[1])]
        if same or len(fits) == 1:
            left = [f for f in left if not any(f is g for g in same or fits)]
    return left


def _names(facility: Mapping[str, Any]) -> tuple[str, str]:
    """The names a facility goes by: the one its document gave it, and the one it has now."""

    return _parts(facility.get("listKey"))[0], key_of(_plain_name(facility))


def _match(listed: Mapping[str, Mapping[str, Any]], existing: Sequence[Mapping[str, Any]],
           removed: Collection[str] = ()) -> tuple[dict[str, Mapping[str, Any]], set[str]]:
    """The existing facility of each listed one, and the listed ones the reviewer removed. A facility is known by its name
    (the one its document gave it, ``listKey``, before the one it has now) and its address. By the name alone only when
    each side has one of that name and one of the two has no address: else what is stored for a site (its id, its share,
    its grid region) could go to another. An existing facility is matched once."""

    out: dict[str, Mapping[str, Any]] = {}
    used: set[int] = set()
    names = [_names(f) for f in existing]

    def pairs(field: int, fits: Any) -> list[tuple[str, int]]:
        return [(key, i) for key in listed if key not in out for i, f in enumerate(existing)
                if i not in used and names[i][field] and names[i][field] == _parts(key)[0]
                and fits(listed[key]["address"], _address_of(f))]

    def take(found: list[tuple[str, int]], first: bool = False) -> None:
        for key, i in found:
            if key not in out and i not in used and (first or (
                    sum(k == key for k, _ in found) == 1 and sum(j == i for _, j in found) == 1)):
                out[key] = existing[i]
                used.add(i)

    for field in (0, 1):
        take(pairs(field, lambda a, b: bool(a) and place_of(a) == place_of(b)), first=True)
        take(pairs(field, same_address))
    for field in (0, 1):  # one that only a report lists: "Dayton, OH" typed is its full address there
        take([(key, i) for key, i in pairs(field, lambda a, b: bool(a and b) and _one_site(a, b)) if listed[key].get("suggested")])
    count = Counter(_parts(key)[0] for key in listed)
    gone = {key for key in listed if key not in out and any(
        _may_be(key, r) and (count[_parts(key)[0]] == 1 or (_parts(key)[1] and _parts(r)[1])) for r in removed)}
    for field in (0, 1):
        mine = Counter(name[field] for name in names)
        take([(key, i) for key, i in pairs(field, lambda a, b: not a or not b) if key not in gone
              and count[names[i][field]] == 1 and mine[names[i][field]] == 1])
    return out, gone


def _ids(keys: Sequence[str], matched: Mapping[str, Mapping[str, Any]], existing: Sequence[Mapping[str, Any]],
         removed: Collection[str] = ()) -> dict[str, str]:
    """Each listed facility's id: a matched one keeps the id its placements are stored under; a new one is made from its
    name, never one an existing or a removed facility has (documents may still be placed on it), and the same whatever
    order the documents list them in."""

    out: dict[str, str] = {}
    taken = {slug(facility_anchor_id(dict(f))) for f in existing} | {f"facility-{_slug(_parts(r)[0])}" for r in removed}
    given: set[str] = set()
    for key in keys:
        if key in matched and (anchor := facility_anchor_id(dict(matched[key]))) not in given:
            out[key] = anchor
            given.add(anchor)
    new = [k for k in keys if k not in out]
    bases = Counter(f"facility-{_slug(_parts(k)[0])}" for k in keys)
    for key in new:
        base = facility_id = f"facility-{_slug(_parts(key)[0])}"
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


# A part of the exclusions that says something, rather than names a place ("Canada").
_SPEAKS = re.compile(r"\b(?:its?|is|are|was|were|has|have|will|still|but|however|except|not|includ\w*|count\w*|runs?)\b")


def _said_excluded(rows: Sequence[Mapping[str, Any]], exclusions: str | None) -> tuple[set[str], list[dict[str, Any]]]:
    """Of the facilities the company leaves out, those the exclusions item names or will name: a facility is never both
    out of the list and unnamed there. ``exclusions``: the item's text when it is not this list's to write. It names a
    facility only as a whole entry between semicolons, ``Name``, ``Name (reason)`` with a reason we know, or the sentences
    ``says_why_out`` knows, as the AI writes them: "Reno (still counted)" could not be read, and is the second answer."""

    if exclusions is None:
        taken: list[Mapping[str, Any]] = []
        for row in rows:
            if len(excluded_text([*taken, row])) <= MAX_EXCLUDED_TEXT:
                taken.append(row)
        return {key_of(r["name"]) for r in taken}, []
    said, unread, names = set(), [], {key_of(r["name"]) for r in rows}
    explained: set[str] = set()
    doubted = False
    for entry in map(clean, re.findall(r"(?:[^;(]|\([^()]*\)|\()+", exclusions)):
        named = re.fullmatch(r"(.*?)\s*\(([^()]*)\)", entry)
        if key_of(entry) in names:
            said.add(key_of(entry))
        elif named and key_of(named[1]) in names:
            if KNOWN_REASONS.match(key_of(named[2])):
                said.add(key_of(named[1]))
            else:
                unread.append(unread_row(entry, {}))
        elif why := says_why_out(entry, names):
            explained |= why
        elif _SPEAKS.search(key_of(entry)) or any(re.search(rf"(?<!\w){re.escape(n)}(?!\w)", key_of(entry)) for n in names):
            doubted = True  # "...; but it is still counted": the sentences beside it do not settle it
    return said if doubted else said | explained, unread


def _merged(rows: Iterable[Mapping[str, Any]]) -> tuple[dict[str, dict[str, Any]], int, list[dict[str, Any]]]:
    """The facilities the rows name by ``list_key``, how many rows only repeat one, and those that could be more than one of
    them (unread). A name is one facility at each address it is given with. A row with none is the one facility of that
    name; it could not be read when there are several, or when the same document gives that name with an address in another
    record. ``again``: a record of a row a table gave too, which never adds anything but that it is in."""

    by_name: dict[str, list[dict[str, Any]]] = {}
    repeated = 0
    unclear: list[tuple[int, dict[str, Any]]] = []
    numbered = [{**row, "at": i} for i, row in enumerate(rows)]
    for row in sorted(numbered, key=lambda r: -sum(map(bool, place_of(r["address"])))):  # the fullest address first
        sites = by_name.setdefault(key_of(row["name"]), [])
        same = [s for s in sites if not row["address"] or same_address(s["address"], row["address"])]
        same = [s for s in same if place_of(s["address"]) == place_of(row["address"])] or same
        if not same:
            sites.append({**row, "accounts": list(row["accounts"]), "meters": list(row["meters"]),
                          **({"jv_source": row["source"]} if row["jv"] is not None else {}),
                          "region_from": {row["source"].get("document_id")} if row.get("region") else set()})
            continue
        gap = row.get("record") and same[0]["address"] and not row["address"] and (
            row["source"].get("document_id") == same[0]["source"].get("document_id"))
        if not row.get("again") and (len(same) > 1 or gap):
            unclear.append((row["at"], unread_row(", ".join(filter(None, (row["name"], row["address"]))), row["source"])))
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
        if kept["jv"] is None and row["jv"] is not None:
            kept["jv"], kept["jv_source"] = row["jv"], row["source"]
        if row.get("region"):
            kept["region_from"].add(row["source"].get("document_id"))
            kept["region_differs"] = kept.get("region_differs") or bool(kept.get("region")) and _subregion(kept["region"]) != _subregion(row["region"])
            kept["region"] = kept.get("region") or row["region"]
        for numbers in ("accounts", "meters"):
            kept[numbers] += [n for n in row[numbers] if n not in kept[numbers]]
    found = {list_key(s["name"], s["address"]): {**s, "excluded": bool(s["excluded"]) and len(sites) == 1}
             for sites in by_name.values() for s in sites}
    return dict(sorted(found.items(), key=lambda item: item[1]["at"])), repeated, [r for _, r in sorted(unclear, key=lambda u: u[0])]


def _by_file(unread: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The rows that could not be read, by the file they are in (none: an entry of the exclusions item)."""

    out: dict[Any, dict[str, Any]] = {}
    for row in unread:
        file = out.setdefault(row["source"].get("document_id"), {"file_name": row["source"].get("file_name"), "count": 0, "rows": []})
        file["count"] += 1
        file["rows"] = [*file["rows"], row["text"]][:SHOWN_UNREAD]
    return list(out.values())


def _name_apart(facilities: Iterable[dict[str, Any]], given: Mapping[str, int]) -> None:
    """A name that more than one facility has shows the address its document gives it: the page does not show the address
    itself. One the reviewer typed stays as they wrote it. ``given``: how many sites the documents give each name."""

    named = [(f, _plain_name(f)) for f in facilities]
    count = Counter(key_of(name) for _, name in named)
    for facility, name in named:
        if not facility.get("added") and key_of(name) == _parts(facility.get("listKey"))[0]:
            shared = facility.get("address") and max(count[key_of(name)], given[key_of(name)]) > 1
            facility["name"] = with_address(name, str(facility["address"])) if shared else name


def suggest(records: Sequence[dict[str, Any]], tables: Sequence[dict[str, Any]],
            existing: Sequence[Mapping[str, Any]] = (), unread_documents: Sequence[Mapping[str, Any]] = (), *,
            earlier: Sequence[Mapping[str, Any]] = (), accepted: Sequence[Mapping[str, Any]] = (),
            removed: Collection[str] = (), exclusions: str | None = None) -> dict[str, Any]:
    """``{signature, facilities, excluded, removed, repeated, unread, unread_rows, unread_documents, documents}``.

    ``existing``: the list as the reviewer has it. A suggested facility that matches one of it by name keeps its id
    (placements survive), a name the reviewer gave it, and what the document does not give (grid region, shares, numbers,
    codes); one the reviewer added is in the list whatever the documents say. ``earlier``: facilities that only lend their
    id and values. ``accepted``: facilities a reviewer accepted: one the documents no longer name stays until it is removed,
    so an Accept never drops its emissions unseen. ``removed``: the names (``listKey``) the reviewer took out, which stay
    out. ``exclusions``: see ``_said_excluded``. ``repeated``: how many rows name a facility another row gave. ``unread``: how
    many rows could not be read (``unread_rows``: their first ones by file); while there is one, nobody is left out.
    ``unread_documents``: the workbooks that could not be read (``{document_id, file_name, is_list}``); ``documents``: the
    ids of the documents that gave a facility."""

    aside = [r for r in tables if _only_suggests(r)]
    tables = [r for r in tables if not _only_suggests(r)]
    as_tables = {r["source"].get("document_id") for r in tables}  # their records are the same rows, read once more
    in_tables = {(r["source"].get("document_id"), key_of(r["name"])) for r in tables if not r.get("unread")}
    unread = [r for r in [*records, *tables] if r.get("unread") and not (r in records and r["source"].get("document_id") in as_tables)]
    listed_rows = []
    for row in (r for r in records if not r.get("unread")):
        again = (row["source"].get("document_id"), key_of(row["name"])) in in_tables
        if again:
            row = {**row, "address": "", "again": True}
        elif row["excluded"] is None:  # another document names it and does not leave it out
            row = {**row, "excluded": False}
        listed_rows.append({**row, "record": True})
    read = [r for r in tables if not r.get("unread")]
    differ = set(differing_repeats([r for r in read if "rest" in r]))
    unread += [unread_row(r["line"], r["source"]) for i, r in enumerate(r for r in read if "rest" in r) if i in differ]
    listed_rows += [r for r in read if "rest" not in r] + [
        r for i, r in enumerate(r for r in read if "rest" in r) if i not in differ]
    merged, repeated, unclear = _merged(listed_rows)
    unread += unclear
    said, not_read = _said_excluded([r for r in merged.values() if r["excluded"]], exclusions)
    unread += not_read
    for row in merged.values():
        row["excluded"] = row["excluded"] and not unread and not unread_documents and key_of(row["name"]) in said
    # Added after who is excluded is settled: an unreadable row of theirs switches off nothing.
    more, not_clear = _add_suggestions(merged, [r for r in aside if not r.get("unread")])
    repeated += more
    unread += [*(r for r in aside if r.get("unread")), *not_clear]
    # A report is not named beside a region of the reviewer's that it contradicts; naming one the reviewer added is then
    # nothing new.
    against = {key: f for key, row in merged.items() if row.get("suggested") for f in existing
               if _contradicts(f, _region_of(row))
               and any(_may_be(key, list_key(name, _address_of(f))) for name in _names(f))}
    for key, facility in against.items():
        if facility.get("added"):
            del merged[key]
    # What the documents say (never ids or reviewer values): a new signature means the list is suggested again.
    # A grid region is not part of it: a list already accepted stays accepted with what it was accepted with.
    says = sorted([k, r["address"], sorted(r["accounts"]), sorted(r["meters"]), r["jv"], r["excluded"]]
                  for k, r in merged.items())
    signature = hashlib.sha256(json.dumps(says).encode()).hexdigest()[:16]
    added = [list_key(name, _address_of(f)) for f in existing if f.get("added")
             for name in _names(f)]
    for key, row in merged.items():  # one the reviewer added is in, whatever a document says
        row["excluded"] = row["excluded"] and not any(_may_be(key, a) for a in added)
    left_out = [{"name": r["name"], "reason": r["reason"], "source": r["source"]} for r in merged.values() if r["excluded"]]

    listed = {k: r for k, r in merged.items() if not r["excluded"]}
    matched, gone = _match(listed, [*existing, *earlier], removed)
    listed = {k: r for k, r in listed.items() if k not in gone}
    # One that is in the list again is no longer removed.
    still = {key_of(r) for r in removed if not any(_may_be(r, k) and (_parts(k)[1] or not _parts(r)[1]) for k in listed)}
    ids_of = _ids(list(listed), matched, [*existing, *earlier], still)
    facilities: list[dict[str, Any]] = []
    for key, row in listed.items():
        old = matched.get(key) or {}
        entry: dict[str, Any] = {k: old[k] for k in ("gridRegion", "sharePct", "controlShare", "jointVenturePct", "codes", "added",
                                                     ids.KINDS[ids.ACCOUNT][0], ids.KINDS[ids.METER][0],
                                                     "address") if old.get(k) not in (None, "", [])}
        # A name that is not the one the document gave is the reviewer's.
        renamed = old.get("listKey") and _plain_name(old) and key_of(_plain_name(old)) != _parts(old["listKey"])[0]
        suggested = bool(row.get("suggested"))  # only a report lists it: what is there already stands
        fill = row.get("fill") or {}
        entry.update({"facilityId": ids_of[key], "name": old["name"] if renamed or (suggested and old.get("name")) else row["name"],
                      "listKey": key, "source": row["source"]})
        if row["address"] and not (suggested and entry.get("address")):
            entry["address"] = row["address"]
        elif entry.get("address"):  # a document that leaves the address out does not take it away
            entry["listKey"] = list_key(row["name"], entry["address"])
        elif fill.get("address"):
            entry["address"] = fill["address"]
        for kind, field in ((ids.ACCOUNT, "accounts"), (ids.METER, "meters")):
            stored = ids.KINDS[kind][0]
            numbers = row[field] or (fill.get(field) if not entry.get(stored) else None)
            if numbers and not (suggested and entry.get(stored)):
                entry[stored] = numbers[:ids.MAX_PER_FACILITY]
        shared = any(old.get(k) not in (None, "") for k in ("jointVenturePct", "controlShare", "sharePct"))
        if row["jv"] is None and (filled := fill.get("jv")) is not None and math.isfinite(filled) and not _contradicts(
                old, fill.get("region", "")):
            if not shared:
                entry["jointVenturePct"] = filled
            if entry.get("jointVenturePct") == filled:
                entry["source"] = fill["source"]
        if row["jv"] is not None and math.isfinite(row["jv"]) and not (suggested and (shared or key in against)):
            chosen = old.get("controlShare")
            if isinstance(chosen, dict) and chosen.get("pct") not in (None, 0, 100) and chosen["pct"] == old.get("jointVenturePct"):
                entry["controlShare"] = {**chosen, "pct": row["jv"]}  # it was the joint venture's %, which the document changes
            entry["jointVenturePct"] = row["jv"]
        # the reviewer's own stands; a document's only where that document is the one shown
        if not entry.get("gridRegion") and (region := _region_of(row)) and entry["source"].get("document_id") in row["region_from"]:
            entry["gridRegion"] = region
        if key in against:
            del entry["source"]
        facilities.append(entry)
    if facilities:  # with none from the documents there is no list to suggest, and the reviewer's stands
        used = {id(f) for f in matched.values()}
        facilities += [dict(f) for f in existing if f.get("added") and id(f) not in used]
        stay = _left([f for f in accepted if not f.get("added") and id(f) not in used], [k for k, r in merged.items() if r["excluded"]])
        if not listed_rows:  # only rows that suggest: nobody listed before goes
            stay = [f for f in existing if not f.get("added") and id(f) not in used]
        # With a ``listKey``, so that a removal is remembered for one typed in before the lists too.
        facilities += [{**f, "listKey": f.get("listKey") or list_key(_plain_name(f), f.get("address"))} for f in stay]
    _name_apart(facilities, Counter(_parts(k)[0] for k in merged))
    return {"signature": signature, "facilities": facilities, "excluded": left_out, "removed": sorted(still),
            "repeated": repeated, "unread": len(unread), "unread_rows": _by_file(unread), "unread_documents": [dict(d) for d in unread_documents],
            "documents": sorted({str(r["source"].get("document_id")) for r in [*listed_rows, *(a for a in aside if not a.get("unread"))]})}


def reviewer_of(settings: Mapping[str, Any] | None) -> dict[str, Any]:
    """``suggest``'s ``existing``, ``earlier``, ``accepted`` and ``removed``: the list as the reviewer last left it. The
    saved edits of a list that waits for Accept come before the facility list, whose other facilities then only lend their
    values, and stay when they were accepted. A facility with no grid region takes the one chosen for it earlier under
    Recalculation inputs (``facility_choices``)."""

    chosen = ((settings or {}).get("recalculation") or {}).get("grid_regions") or {}
    stored = [f for f in (settings or {}).get("facilities") or [] if isinstance(f, dict) and f.get("name")]
    current = [{**f, "gridRegion": region[0]} if not f.get("gridRegion") and (region := facility_region(
                   None, facility_choices.of(chosen, f, stored), default_emission_factor_reference())) else f
               for f in stored]
    shares = ((settings or {}).get(SHARES_KEY) or {}).get("shares") or {}
    agreed = [f for f in current if accepted_of(settings) or facility_anchor_id(f) in shares]
    draft = (settings or {}).get(DRAFT_KEY)
    if not isinstance(draft, Mapping):
        return {"existing": current, "earlier": [], "accepted": agreed,
                "removed": (accepted_of(settings) or {}).get("removed") or []}
    edited = [f for f in draft.get("facilities") or [] if isinstance(f, dict)]
    held = {facility_anchor_id(e) for e in edited}
    before = {key_of(r) for r in (accepted_of(settings) or {}).get("removed") or []}
    taken_out = [r for r in draft.get("removed") or [] if key_of(r) not in before]  # from the waiting list
    kept = {facility_anchor_id(f) for f in agreed} & held  # accepted, and in the edits: they stay when the documents change
    return {"existing": edited, "removed": draft.get("removed") or [],
            "earlier": [f for f in current if facility_anchor_id(f) not in held],
            "accepted": [*(e for e in edited if facility_anchor_id(e) in kept),
                         *_left([f for f in agreed if facility_anchor_id(f) not in held], taken_out)]}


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
            or accepted.get("signature") == suggestion["signature"]):
        return "accepted"
    return "pending" if suggestion.get("facilities") else "none"


# --- saves -----------------------------------------------------------------------------------------------------------
NOT_SAVED = "The facility list changed after you opened it, so your facility changes were not saved."


def rev_of(settings: Mapping[str, Any] | None) -> str:
    """The version of the facility box: the facility list, the edits of a waiting one and which one was accepted. After it,
    a mark for each input saved per facility (``facility_choices.marks_of``)."""

    return ".".join([_box_rev(settings), *facility_choices.marks_of(settings or {})])


def _box_rev(settings: Mapping[str, Any] | None) -> str:
    held = [(settings or {}).get(k) for k in ("facilities", DRAFT_KEY, ACCEPTED_KEY)]
    return hashlib.sha256(json.dumps(held, sort_keys=True).encode()).hexdigest()[:16]


def merge_save(sent: Mapping[str, Any], stored: Mapping[str, Any] | None,
               made_from: str | None) -> tuple[dict[str, Any], bool]:
    """``_merged_box``, with the inputs saved per facility (``facility_choices``) made to fit the list it leaves."""

    out, refused = _merged_box(sent, stored, made_from)
    before = stored or {}
    box, *shown = (made_from or "").split(".")
    out = facility_choices.merged(out, before, frozenset(shown), older=box != _box_rev(before))
    if "recalculation" in out:
        out["recalculation"] = facility_choices.as_saved(
            out["recalculation"], before.get("recalculation"), before.get("facilities") or [], out.get("facilities") or [])
    return out, refused


def _merged_box(sent: Mapping[str, Any], stored: Mapping[str, Any] | None,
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
    if (made_from or "").split(".")[0] != _box_rev(before):
        return out, True
    if "facilities" in changed:
        current = [f for f in before.get("facilities") or [] if isinstance(f, dict)]
        out["facilities"] = _with_keys(changed["facilities"], current)
        if accepted := accepted_of(before):
            known = {facility_anchor_id(f) for f in current}
            gone = {*(accepted.get("removed") or []), *(f["listKey"] for f in current if f.get("listKey"))}
            for f in out["facilities"]:  # one that is there, or typed in again
                again = facility_anchor_id(f) not in known
                gone -= {g for g in gone for name in _names(f) if _may_be(g, list_key(name, _address_of(f))) and (
                    again or bool(_parts(g)[1]) == bool(_address_of(f)))}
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
            list_key(_plain_name(old), old.get("address")) if key_of(facility.get("name")) != key_of(old.get("name")) and not old.get("added") else "")
        out.append({**facility, **({"listKey": key} if key else {})})
    return out
