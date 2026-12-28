"""PRO-97 golden snapshots: what a user sees of the calculation lines and their figures, and a comparison that says
which figure moved, from what to what.

The files under ``fixtures/pro97_golden`` were written before PRO-97 changed any code. Rewrite one only for a change
that is meant to move a line or a figure: run the test with ``PRO97_WRITE_GOLDEN=1`` and read the diff.
"""

from __future__ import annotations

import json
import math
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "pro97_golden"
# The consolidation approaches every scenario is worked under (None: none accepted).
def with_chosen_shares(settings: dict, approach: str | None) -> dict:
    """PRO-121: under a control approach a facility counts 100% until a share is chosen for it under that approach and
    the list is accepted with it. The shares these scenarios enter, chosen and accepted."""

    if approach not in ("Operational Control", "Financial Control"):
        return settings
    facilities = [f if f.get("sharePct") is None else {**f, "controlShare": {"approach": approach, "pct": f["sharePct"]}}
                  for f in settings.get("facilities") or []]
    accepted = {str(f.get("facilityId")): f["sharePct"] for f in facilities if f.get("sharePct") is not None}
    return {**settings, "facilities": facilities, "facilityShares": {"approach": approach, "shares": accepted}}


APPROACHES: tuple[tuple[str, str | None], ...] = (
    ("none", None), ("operational", "Operational Control"), ("financial", "Financial Control"),
    ("equity", "Equity Share"))
_GASES = ("CO2", "CH4", "N2O")
_MOVES_SHOWN = 60


def _numbers(value: Any) -> Any:
    """The numbers of a response part (with None and yes/no), everything else dropped. A list entry is named by its
    ``key``, ``name`` or ``gas``, so a line that appears or goes is named and never shifts the others."""

    if isinstance(value, Mapping):
        out = {str(k): _numbers(v) for k, v in value.items()}
        return {k: v for k, v in out.items() if v is not _SKIP}
    if isinstance(value, list):
        named: dict[str, Any] = {}
        for index, entry in enumerate(value):
            name = str(index)
            if isinstance(entry, Mapping):
                name = str(entry.get("key") or entry.get("name") or entry.get("gas") or index)
            while name in named:
                name += "+"
            found = _numbers(entry)
            if found is not _SKIP:
                named[name] = found
        return named
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return _SKIP


_SKIP = object()


def _line(line: Mapping[str, Any]) -> dict[str, Any]:
    results = line.get("results") or {}
    step1 = (line.get("step1") or {}).get("total")
    return {
        "label": line.get("label"), "level2": line.get("level2"), "category": line.get("category"),
        "counts_toward": line.get("counts_toward"), "facility_id": line.get("facility_id"),
        "share_pct": line.get("consolidated_share_pct"), "activity": step1,
        "mass_t": {g: (results.get("mass_t") or {}).get(g) for g in _GASES},
        "gas_co2e_t": {g: (results.get("gas_co2e_t") or {}).get(g) for g in _GASES},
        "sum_co2e_t": results.get("sum_co2e_t"), "total_co2e_t": results.get("total_co2e_t"),
        "biogenic_co2_t": results.get("biogenic_co2_t"),
        "share_adjusted": _numbers(results.get("share_adjusted")),
    }


def figures(response: Mapping[str, Any]) -> dict[str, Any]:
    """A recalculation response: each line's key and figures (pre-share and share-adjusted), the category and scope
    totals per gas, and the values that count nowhere."""

    return {
        "approach": response.get("consolidation_approach"),
        "lines": {line["key"]: _line(line) for line in response.get("calculation_lines") or []},
        "unplaced": {f"{line['counts_toward']}:{line['level2']}:{line.get('reason')}": _line(line)
                     for line in response.get("calculation_unplaced") or []},
        "categories": _numbers(response.get("categories")),
        "scope_totals": _numbers(response.get("scope_totals")),
        "uncounted": sorted(f"{d['file_name']}: {d['reason']}"
                            for d in (response.get("uncounted_values") or {}).get("documents") or []),
    }


def tree_lines(tree: Mapping[str, Any]) -> dict[str, Any]:
    """The Evidence tree: every line it lists, with the files on it, and the files on no line."""

    on: dict[str, list[str]] = {}
    for scope in tree["blocks"]["supporting"]["scopes"]:
        for category in scope["categories"]:
            general = category["general"]
            if general["documents"]:
                on[general["key"]] = sorted(d["file_name"] for d in general["documents"])
            for level2 in category["level2s"]:
                for entry in level2["lines"]:
                    on[entry["line"]["key"]] = sorted(d["file_name"] for d in entry["documents"])
    fields = ("label", "level2", "level2_label", "category", "scope", "anchor_kind", "anchor_id", "facility_id",
              "family", "created_by_user")
    lines = {line["key"]: {**{f: line.get(f) for f in fields}, "documents": on.pop(line["key"], [])}
             for line in tree["lines"]}
    return {"lines": lines, "general": on,
            "unassigned": sorted(d["file_name"] for d in tree["blocks"]["supporting"]["unassigned"])}


def with_group_names(snapshot: Mapping[str, Any], groups: list[Mapping[str, Any]]) -> dict[str, Any]:
    """``snapshot`` with each server-made (random) vehicle group id written as the group's name, so that two builds
    of the same world compare equal."""

    text = json.dumps(snapshot, ensure_ascii=False)
    for group in groups:
        text = text.replace(str(group["anchor_id"]), "vgid-of-" + str(group["label"]).lower().replace(" ", "-"))
    return dict(json.loads(text))


def _flat(value: Any, path: str, out: dict[str, Any]) -> None:
    if isinstance(value, Mapping) and value:
        for key, item in value.items():
            _flat(item, f"{path} > {key}" if path else str(key), out)
    else:
        out[path] = value


def _same(old: Any, new: Any) -> bool:
    numbers = (int, float)
    if isinstance(old, numbers) and isinstance(new, numbers) and not isinstance(old, bool):
        if math.isnan(old):
            return math.isnan(new)
        return math.isclose(old, new, rel_tol=1e-12, abs_tol=1e-12)
    return bool(old == new)


def check(name: str, actual: Mapping[str, Any]) -> None:
    """``actual`` against the stored snapshot ``name``."""

    path = FIXTURES / f"{name}.json"
    text = json.dumps(actual, indent=1, sort_keys=True, ensure_ascii=False) + "\n"
    if os.environ.get("PRO97_WRITE_GOLDEN") == "1":
        path.write_text(text, encoding="utf-8")
        return
    was: dict[str, Any] = {}
    now: dict[str, Any] = {}
    _flat(json.loads(path.read_text(encoding="utf-8")), "", was)
    _flat(json.loads(text), "", now)
    moved = [f"{key}: was {was[key]!r}, now {now[key]!r}" for key in was if key in now and not _same(was[key], now[key])]
    moved += [f"{key}: was {was[key]!r}, now gone" for key in was if key not in now]
    moved += [f"{key}: new, {now[key]!r}" for key in now if key not in was]
    if moved:
        shown = "\n".join(sorted(moved)[:_MOVES_SHOWN])
        more = f"\n... and {len(moved) - _MOVES_SHOWN} more" if len(moved) > _MOVES_SHOWN else ""
        raise AssertionError(f"{name}: {len(moved)} figure(s) or line(s) moved from the snapshot:\n{shown}{more}")


def words(response: Mapping[str, Any]) -> dict[str, Any]:
    """What a response says rather than counts: each line's flags, each category's status, flags and open items, each
    comparison's status and why, and what still needs a person."""

    def said(item: Any) -> str:
        if not isinstance(item, Mapping):
            return str(item)
        return " | ".join(str(item[k]) for k in ("kind", "key", "status", "reason", "message") if item.get(k) is not None)

    lines = [*(response.get("calculation_lines") or []), *(response.get("calculation_unplaced") or [])]
    return {
        "lines": {str(line.get("key") or f"{line.get('level2')}:{line.get('reason')}"): {
            "flags": sorted(line.get("flags") or []), "inputs_incomplete": bool(line.get("inputs_incomplete"))}
            for line in lines},
        "categories": {name: {"status": value.get("status"), "flags": sorted(value.get("flags") or []),
                              "open_items": value.get("open_items")}
                       for name, value in ((response.get("rollup") or {}).get("categories") or {}).items()},
        "comparisons": {str(row.get("key")): said({k: v for k, v in row.items() if k != "key"})
                        for row in response.get("comparisons") or []},
        "needs_input": sorted(said(i) for i in response.get("needs_input") or []),
    }
