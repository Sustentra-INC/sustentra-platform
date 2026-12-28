"""Which record of an earlier read of a document each record of the latest one is (PRO-135). A reviewer's decision is
made on one stored read; a later read may number the records differently, and only the file's own cells tell which is
which. Worked out from the stored reads, which are only ever added to; nothing here is stored."""

from __future__ import annotations

from typing import Any

from backend.app.services.reviewed_evidence import READ_TRAIL, place_of_value, record_identity, record_key_of

Records = dict[Any, dict[tuple[str, bool], dict[str, Any]]]  # record index -> (field, AI's alternative) -> item


def _records(items: list[Any]) -> Records:
    out: Records = {}
    for item in items:
        if isinstance(item, dict):
            alternative = "::ai" in str(item.get("candidate_id"))
            out.setdefault(item.get("record_index"), {})[str(item.get("field_name")), alternative] = item
    return out


def _own_places(records: Records) -> dict[Any, dict[tuple[str, bool], tuple[Any, ...]]]:
    """Each record's cells that no other record shares (a header's fuel or unit is shared)."""

    places = {index: {name: place for name, item in fields.items() if (place := place_of_value(item)) is not None}
              for index, fields in records.items()}
    owners: dict[tuple[Any, ...], set[Any]] = {}
    for index, found in places.items():
        for place in found.values():
            owners.setdefault(place, set()).add(index)
    return {index: {name: p for name, p in found.items() if len(owners[p]) == 1} for index, found in places.items()}


def _apart(one: tuple[Any, ...], other: tuple[Any, ...]) -> float | None:
    """0 for the same place; for a box that moved a little, how far within its own row; None for another place."""

    if one == other:
        return 0.0
    a, b = one[3], other[3]
    if a is None or b is None or one[:2] != other[:2] or abs(a[1] - b[1]) >= min(a[3], b[3]) / 2:
        return None
    return float(abs(a[0] - b[0]) + abs(a[1] - b[1]))


def _identities(records: Records) -> dict[str, list[Any]]:
    out: dict[str, list[Any]] = {}
    for index, fields in records.items():
        key = next((k for item in fields.values() if (k := record_key_of(item))), None)
        if identity := record_identity(key):
            out.setdefault(identity, []).append(index)
    return out


def _content(records: Records) -> dict[Any, list[str]]:
    return {index: sorted(repr((name, place_of_value(i), i.get("normalized_value"), i.get("unit")))
                          for name, i in fields.items()) for index, fields in records.items()}


def _same_figures(one: dict[tuple[str, bool], Any], other: dict[tuple[str, bool], Any]) -> bool:
    """For a record with no cell to go by: every value both reads found agrees, a quantity among them."""

    both = [name for name, item in one.items() if item.get("normalized_value") is not None
            and name in other and other[name].get("normalized_value") is not None]
    return any("quantity" in name for name, _ in both) and all(
        one[n].get("normalized_value") == other[n].get("normalized_value") and one[n].get("unit") == other[n].get("unit")
        for n in both)


def _parts(records: Records) -> dict[Any, tuple[str | None, str | None]]:
    """Each record's hint and period, from its record key."""

    out: dict[Any, tuple[str | None, str | None]] = {}
    for index, fields in records.items():
        key = next((k for item in fields.values() if (k := record_key_of(item))), None)
        rest = (record_identity(key) or "").split(":")
        period = rest.pop() if rest and ".." in rest[-1] else None
        out[index] = (":".join(rest) or None, period)
    return out


def _disagree(one: tuple[str | None, str | None], other: tuple[str | None, str | None]) -> bool:
    """Whether nothing the two records are both named by agrees: a cell that moved by a row now holds another one's."""

    both = [a == b for a, b in zip(one, other) if a is not None and b is not None]
    return bool(both) and not any(both)


def match_records(old: Records, new: Records) -> dict[Any, Any]:
    """Old record index -> the index the same record has now. A record that cannot be told is left out."""

    if _content(old) == _content(new):
        return {index: index for index in old}  # the same read over again
    mine, theirs = _own_places(old), _own_places(new)
    at: dict[tuple[str, bool], list[Any]] = {}  # which new records own a cell for a field
    for index, places in theirs.items():
        for name in places:
            at.setdefault(name, []).append(index)
    where = {(name, p): index for index, places in theirs.items() for name, p in places.items()}
    was, now = _parts(old), _parts(new)
    found: dict[Any, Any] = {}
    for index, places in mine.items():
        near = {where[name, p] for name, p in places.items() if (name, p) in where}
        if len(near) == 0:  # no cell stands exactly where it did: a box may have moved a little
            near = {j for name, p in places.items() for j in at.get(name, ()) if _apart(p, theirs[j][name]) is not None}
        scored = []
        for j in near:
            if _disagree(was[index], now[j]):
                continue
            # a value the newer read found elsewhere on the page says nothing: the places that agree decide
            distances = [d for name, p in places.items() if name in theirs[j]
                         if (d := _apart(p, theirs[j][name])) is not None]
            if distances:
                scored.append((-len(distances), sum(distances), j))
        if scored:
            best = min(s[:2] for s in scored)
            chosen = [j for matched, distance, j in scored if (matched, distance) == best]
            if len(chosen) == 1:
                found[index] = chosen[0]
    claimed = list(found.values())
    found = {index: j for index, j in found.items() if claimed.count(j) == 1}
    # The rest, by what they say. A record matched by its cell keeps its match.
    taken = set(found.values())
    old_named, new_named = _identities(old), _identities(new)
    named_now = {i: values[0] for values in new_named.values() if len(values) == 1 for i in values}
    told: dict[Any, Any] = {}
    for index in old:
        if index in found:
            continue
        key = next((k for item in old[index].values() if (k := record_key_of(item))), None)
        identity = record_identity(key)
        if identity and len(old_named[identity]) == 1 and len(new_named.get(identity, ())) == 1:
            told[index] = named_now[new_named[identity][0]]
        elif len(old) == 1 and len(new) == 1 and not _disagree(was[index], now[next(iter(new))]):
            told[index] = next(iter(new))  # unless the file now names another meter or account, for another period
        elif len(same := [j for j in new if j not in taken and _same_figures(old[index], new[j])]) == 1:
            told[index] = same[0]
    claimed = list(told.values())
    return {**found, **{index: j for index, j in told.items() if j not in taken and claimed.count(j) == 1}}


class _Trail(dict):
    """Shared by every item of a read and never changed, so copying an item does not copy the earlier reads."""

    def __deepcopy__(self, memo: dict) -> "_Trail":
        return self


def record_map(trail: dict[str, Any], read: dict[str, Any]) -> dict[Any, Any]:
    """``match_records`` from one earlier read to the latest, worked out when first asked and kept with the trail."""

    if "map" not in read:
        read["map"] = match_records(_records(read["items"]), _records(trail["now"]))
    return read["map"]


def shown_in(read: dict[str, Any], field: str, index: Any) -> tuple[Any, ...] | None:
    """Where an earlier read had a record's value of a field."""

    return next((place_of_value(i) for i in read["items"] if isinstance(i, dict)
                 and i.get("field_name") == field and i.get("record_index") == index), None)


def with_read_trail(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """``results`` (one document's, oldest first) with the latest read's items carrying the earlier reads. The stored
    results are not changed."""

    if not results:
        return results
    latest = results[-1]
    if not latest.get("created_at") or not latest.get("items"):
        return results
    trail = _Trail({"at": latest["created_at"], "now": latest["items"], "earlier": [
        {"at": r["created_at"], "items": r.get("items") or []} for r in results[:-1]
        if r.get("created_at")]})
    items = [{**i, READ_TRAIL: trail} if isinstance(i, dict) else i for i in latest["items"]]
    return [*results[:-1], {**latest, "items": items}]


def without_read_trail(items: list[Any]) -> list[Any]:
    """Items as they are stored or sent: the trail is the server's own."""

    return [{k: v for k, v in i.items() if k != READ_TRAIL} if isinstance(i, dict) else i for i in items]
