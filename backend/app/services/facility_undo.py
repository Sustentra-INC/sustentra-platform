"""What the facility list's Accept changed in the settings, and how "Undo accept" gives it back.

The Accept can replace the list, drop the saved edits of a waiting one, record which list was accepted, drop shares chosen
under another approach and drop the recalculation inputs of facilities that left. ``changes`` keeps each of those, before
and after, with the Accept (``facilityShares.changed``). ``restore`` puts one back only while it is still as the Accept left
it: what a person saved since stays. An Accept made before this was kept has nothing here, so its Undo leaves the list, its
saved edits and its inputs as they are.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from backend.app.services import consolidation_basis, facility_choices, facility_list
from backend.app.services.calculation_lines import facility_anchor_id

LIST_KEYS = (facility_list.DRAFT_KEY, facility_list.ACCEPTED_KEY)


def _by_id(settings: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return {facility_anchor_id(dict(f)): dict(f) for f in settings.get("facilities") or [] if isinstance(f, Mapping)}


def _cell(holder: Mapping[str, Any], key: str) -> dict[str, Any]:
    """A value that may be absent, as something that can be stored and compared."""

    return {"value": holder[key]} if key in holder else {}


def _put(holder: dict[str, Any], key: str, cell: Mapping[str, Any]) -> None:
    if "value" in cell:
        holder[key] = cell["value"]
    else:
        holder.pop(key, None)


def _inputs(settings: Mapping[str, Any], field: str) -> dict[str, Any]:
    given = settings.get("recalculation")
    found = given.get(field) if isinstance(given, Mapping) else None
    return dict(found) if isinstance(found, Mapping) else {}


def changes(before: Mapping[str, Any], after: Mapping[str, Any]) -> dict[str, Any]:
    """What differs between the settings an Accept found and the ones it left."""

    was, is_ = _by_id(before), _by_id(after)
    out: dict[str, Any] = {}
    if list(was.items()) != list(is_.items()):
        out["order"] = {"before": list(was), "after": list(is_)}
        out["facilities"] = {i: {"before": was.get(i), "after": is_.get(i)}
                             for i in {**was, **is_} if was.get(i) != is_.get(i)}
    for key in LIST_KEYS:
        if before.get(key) != after.get(key):
            out[key] = {"before": _cell(before, key), "after": _cell(after, key)}
    old = [f for f in before.get("facilities") or [] if isinstance(f, Mapping) and f.get("name")]
    for field in facility_choices.BY_FACILITY:
        had, has = _inputs(before, field), _inputs(after, field)
        for key in {**had, **has}:
            if _cell(had, key) == _cell(has, key):
                continue
            # one saved by a facility's name goes by its id after the Accept
            to = next((facility_anchor_id(dict(f)) for f in old
                       if key not in has and str(f["name"]) == key and facility_anchor_id(dict(f)) in has), None)
            out.setdefault("inputs", {}).setdefault(field, {})[key] = {
                "before": _cell(had, key), "after": _cell(has, key), **({"to": to} if to else {})}
    return out


def taken_out(settings: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The facilities the Accept kept on record (the latest one and the one before it) as taken out of the list."""

    record = settings.get(consolidation_basis.ACCEPTED_KEY) or {}
    out: dict[str, dict[str, Any]] = {}
    for accept in (record, record.get("previous") or {}):
        for facility_id, entry in ((accept.get("changed") or {}).get("facilities") or {}).items():
            if entry.get("after") is None and entry.get("before"):
                out.setdefault(facility_id, dict(entry["before"]))
    return list(out.values())


def _restore_facilities(settings: dict[str, Any], changed: Mapping[str, Any]) -> None:
    kept = changed.get("facilities")
    if kept is None:
        return
    now = _by_id(settings)
    names = {facility_list.key_of(f.get("name")) for f in now.values()}
    for facility_id, entry in kept.items():
        was, left, held = entry["before"], entry["after"], now.get(facility_id)
        if held is None:
            # the Accept took it out; one a person has typed in again since is theirs
            if left is None and was is not None and facility_list.key_of(was.get("name")) not in names:
                now[facility_id] = dict(was)
        elif was is None:
            if held == left:
                del now[facility_id]
        elif left is not None:
            for field in {**was, **left}:
                if _cell(was, field) != _cell(left, field) and _cell(held, field) == _cell(left, field):
                    _put(held, field, _cell(was, field))
    order = changed["order"]["before"]
    at = {facility_id: n for n, facility_id in enumerate(order)}
    settings["facilities"] = sorted(now.values(), key=lambda f: at.get(facility_anchor_id(f), len(at)))


def _edits_since(settings: Mapping[str, Any], changed: Mapping[str, Any]) -> list[dict[str, Any]] | None:
    """The accepted list as a person has saved it since the Accept, or None when they saved no change to it."""

    order = changed.get("order")
    if order is None:
        return None
    kept = changed["facilities"]
    now = _by_id(settings)
    left = set(order["after"])
    touched = (left - set(now)) or (set(now) - left - set(order["before"])) or any(
        i in now and i in left and now[i] != entry["after"] for i, entry in kept.items())
    if not touched:
        return None
    return [f for i, f in now.items() if i in left or i not in order["before"]]


def restore(settings: Mapping[str, Any], changed: Mapping[str, Any] | None) -> dict[str, Any]:
    """The settings with what that Accept changed given back, wherever it is still as the Accept left it."""

    out = dict(settings)
    if not changed:
        return out
    edited = _edits_since(out, changed)  # read before the facilities are put back
    list_entry = changed.get(facility_list.ACCEPTED_KEY)
    list_back = list_entry is not None and _cell(out, facility_list.ACCEPTED_KEY) == list_entry["after"]
    _restore_facilities(out, changed)
    if list_back and list_entry is not None:
        _put(out, facility_list.ACCEPTED_KEY, list_entry["before"])
        draft = changed.get(facility_list.DRAFT_KEY)
        if facility_list.DRAFT_KEY not in out:
            if edited is not None:  # the list waits again: what was saved since is part of it
                accepted = list_entry["after"]["value"]
                out[facility_list.DRAFT_KEY] = {"signature": accepted["signature"], "facilities": edited,
                                                "removed": list(accepted.get("removed") or [])}
            elif draft is not None:
                _put(out, facility_list.DRAFT_KEY, draft["before"])
    elif list_entry is not None:  # removals saved since keep the record: the sites it left out still go back
        now, after = facility_list.accepted_of(out), list_entry["after"].get("value") or {}
        if now is not None and now.get("excluded") == after.get("excluded"):
            before = (list_entry["before"].get("value") or {}).get("excluded")
            kept = {k: v for k, v in now.items() if k != "excluded"}
            out[facility_list.ACCEPTED_KEY] = {**kept, **({"excluded": before} if before else {})}
    for field, entries in (changed.get("inputs") or {}).items():
        values = _inputs(out, field)
        found = dict(values)
        for key, entry in entries.items():
            moved = entries.get(entry.get("to") or "")
            if moved is not None and _cell(found, entry["to"]) != moved["after"]:
                continue  # entered again under the facility's id since: that one stays
            if _cell(found, key) == entry["after"]:
                _put(values, key, entry["before"])
        out["recalculation"] = {**(out.get("recalculation") or {}), field: values}
    return out
