"""What a reviewer entered for a facility under ``settings.recalculation`` (PRO-121): its grid region and the heat content
of the steam it buys. Each goes by the facility's id, so it stays with its site whatever the site is called and wherever it
is in the list. Before, they went by the facility's name; one of those counts only while a single facility can be meant.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from typing import Any

from backend.app.services.calculation_lines import facility_anchor_id

BY_FACILITY = ("grid_regions", "steam_heat_content")
# The ids the app gives a facility, as against a name on a bill: a removed one can be told by its form alone.
_OUR_ID = re.compile(r"^(?:facility|fac|name)-[a-z0-9-]+$")


def _called(facility: Mapping[str, Any], name: str) -> bool:
    """Whether a facility goes by a name, or by that name with something in brackets after it (its address)."""

    its, said = (" ".join(str(text or "").split()).casefold() for text in (facility.get("name"), name))
    return its == said or its.startswith(f"{said} (")


def _named(facilities: Sequence[Mapping[str, Any]], name: str) -> list[Mapping[str, Any]]:
    return [f for f in facilities if _called(f, name)]


def of(saved: Mapping[str, Any], facility: Mapping[str, Any], facilities: Sequence[Mapping[str, Any]]) -> Any:
    """What is saved for one facility of the list, or None."""

    own = facility_anchor_id(dict(facility))
    if own in saved:
        return saved[own]
    name = str(facility.get("name") or "")
    if name in saved and len(_named(facilities, name)) == 1 and not any(facility_anchor_id(dict(f)) == name for f in facilities):
        return saved[name]
    return None


def by_label(saved: Mapping[str, Any], facilities: Sequence[Mapping[str, Any]], labels: Mapping[str, str]) -> dict[str, Any]:
    """The same values under the label each facility's bills are added up by, and those of bills whose facility is not in the
    list, which go by the name on the bill. ``labels``: facility id -> its label."""

    taken = {*labels, *labels.values()}
    out = {key: value for key, value in saved.items() if key not in taken}
    for facility in facilities:
        if (value := of(saved, facility, facilities)) is not None:
            out[labels[facility_anchor_id(dict(facility))]] = value
    return out


def keep_with_sites(recalculation: Any, before: Iterable[Any], after: Iterable[Any]) -> Any:
    """The settings' recalculation inputs when the facility list changes from ``before`` to ``after``: what was saved by the
    name of one facility goes by its id from here on. A name that several had could be any of them, so it is dropped (and
    asked again), as is what was saved for a facility that is no longer there."""

    if not isinstance(recalculation, Mapping):
        return recalculation
    old = [f for f in before if isinstance(f, Mapping) and f.get("name")]
    ids = {facility_anchor_id(dict(f)) for f in old}
    gone = ids - {facility_anchor_id(dict(f)) for f in after if isinstance(f, Mapping)}
    out = dict(recalculation)
    for field in BY_FACILITY:
        if not isinstance(saved := recalculation.get(field), Mapping):
            continue
        kept = {k: v for k, v in saved.items() if k in ids or not any(str(f["name"]) == k for f in old)}
        kept.update({facility_anchor_id(dict(f)): value for f in old if (value := of(saved, f, old)) is not None})
        out[field] = {k: v for k, v in kept.items() if k not in gone}
    return out


def as_saved(sent: Any, stored: Any, before: Sequence[Any], after: Sequence[Any]) -> Any:
    """The recalculation inputs of a save that leaves the list at ``after`` (``before``: as stored). The page may have been
    opened before the list changed, so a facility's name counts only while the stored inputs still go by it, and an id only
    while its facility is in the list. What is dropped is asked again; a name on a bill, of no facility listed, stays."""

    if not isinstance(sent, Mapping):
        return sent
    listed = [f for f in (*before, *after) if isinstance(f, Mapping) and f.get("name")]
    ids = {facility_anchor_id(dict(f)) for f in listed}
    now = {facility_anchor_id(dict(f)) for f in after if isinstance(f, Mapping)}
    out = dict(sent)
    for field in BY_FACILITY:
        if isinstance(given := sent.get(field), Mapping):
            held = (stored.get(field) if isinstance(stored, Mapping) else None) or {}
            out[field] = {k: v for k, v in given.items() if k in ids or k in held or not _named(listed, k)}
    if list(before) != list(after):
        out = keep_with_sites(out, before, after)
    for field in BY_FACILITY:
        if isinstance(kept := out.get(field), Mapping):
            out[field] = {k: v for k, v in kept.items() if k in now or not _OUR_ID.match(k)}
    return out


def _mark(field: str, key: str, value: Any) -> str:
    said = float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else value  # 1170 is 1170.0
    return hashlib.sha256(json.dumps([field, key, said], sort_keys=True, default=str).encode()).hexdigest()[:10]


def _inputs(settings: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    given = settings.get("recalculation")
    return {field: dict(given[field]) for field in BY_FACILITY if isinstance(given, Mapping) and isinstance(given.get(field), Mapping)}


def marks_of(settings: Mapping[str, Any]) -> list[str]:
    """One mark for each stored value. They travel in ``facilities_rev``, so a save says which values its page was shown."""

    return sorted({_mark(field, key, value) for field, values in _inputs(settings).items() for key, value in values.items()})


def merged(settings: Mapping[str, Any], stored: Mapping[str, Any], shown: Collection[str], older: bool) -> dict[str, Any]:
    """The settings of a save with the inputs per facility it leaves. ``shown``: the marks of the values the page was given;
    ``older``: the facility list has changed since then, or the page does not say.

    A value the page was shown and sends back is not a choice: the stored one stays, whoever changed it since. Any other is
    what someone entered here and is taken, from an older page only under the id of a facility still in the list: a name may
    be another site by now. One left out was cleared here, and is removed while it is still the one the page
    was shown: a colleague's newer value stays, and so does one that moved to the facility's id since."""

    sent, held = _inputs(settings), _inputs(stored)
    ids = {facility_anchor_id(dict(f)) for f in stored.get("facilities") or [] if isinstance(f, Mapping) and f.get("name")}
    out = dict(settings)
    given = out.get("recalculation")
    if not isinstance(given, Mapping) and not held:
        return out
    inputs = {k: v for k, v in given.items() if k not in BY_FACILITY or k not in sent} if isinstance(given, Mapping) else {}
    for field in BY_FACILITY:
        if field not in sent and field not in held:
            continue
        mine, theirs = sent.get(field, {}), held.get(field, {})
        kept = {k: v for k, v in theirs.items() if k in mine or _mark(field, k, v) not in shown}
        # A page that shows no marks at all cannot be told from one that sends an old value back: only a gap is filled.
        kept.update({k: v for k, v in mine.items() if _mark(field, k, v) not in shown
                     and (not older or (k in ids and (shown or k not in theirs)))})
        inputs[field] = kept
    out["recalculation"] = inputs
    return out
