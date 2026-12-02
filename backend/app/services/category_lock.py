"""BE-14 - per-engagement emission category lock.

``settings.enabledCategories`` is a list of category keys (the Evidence tree's own: ``calculation_lines.CATEGORIES``).
Absent or null: every category is enabled, so an engagement that never set it is unchanged. A category not in the
list is *locked*: it stays visible and documents can still be filed, read, commented and requested, but nothing may
create numbers in it (value accepts and edits, calculation-line decisions, placing a document into its lines), and its
records feed no total (``engagement_recalculation_service`` leaves them out and reports the category as ``locked``).

Pure: no database, no I/O. Routes call ``require_unlocked`` / ``locked_in_slots``; the tree builders call
``category_flags``; the recalculation calls ``locked_set`` and ``annotate``.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from fastapi import HTTPException

from backend.app.services import calculation_lines as cl

SETTING = "enabledCategories"
CODE_LOCKED = "category_locked"
MAX_LISTED = 200  # a list longer than any real one (7 keys) is refused before it is looked at

KEYS: tuple[str, ...] = tuple(key for key, _, _ in cl.CATEGORIES)
_KEY_SET = frozenset(KEYS)
LABELS: dict[str, str] = {key: label for key, label, _ in cl.CATEGORIES}
NAMES_FIELD = "excludes_locked_names"


def _with_names(target: dict[str, Any], keys: Iterable[str]) -> None:
    """Set ``excludes_locked`` (keys) and ``excludes_locked_names`` (display labels, same order, same length)."""

    listed = list(keys)
    target["excludes_locked"] = listed
    target[NAMES_FIELD] = [LABELS.get(k, k) for k in listed]


class EnabledCategoriesError(ValueError):
    """``code`` is the 422 ``detail`` the route answers with."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def normalize(value: Any, stored: Any = None) -> list[str] | None:
    """The list as it is stored (known keys, no repeats, in the tree's order); None for "all enabled".

    Strict on what the user changed, lenient on what they did not: a value equal to the stored one passes as it is.
    Not a list, or a non-string item -> ``invalid_enabled_categories``; an unknown key -> ``unknown_category``;
    an empty list -> ``no_category_enabled``."""

    if value is None:
        return None
    if isinstance(stored, list) and value == stored:
        return _all_means_none(list(value))
    if not isinstance(value, list) or len(value) > MAX_LISTED:
        raise EnabledCategoriesError("invalid_enabled_categories")
    if not all(isinstance(item, str) for item in value):
        raise EnabledCategoriesError("invalid_enabled_categories")
    if any(item not in _KEY_SET for item in value):
        raise EnabledCategoriesError("unknown_category")
    if not value:
        raise EnabledCategoriesError("no_category_enabled")
    return _all_means_none([key for key in KEYS if key in set(value)])


def _all_means_none(keys: list[str]) -> list[str] | None:
    """Every category listed is the same as no lock: store null, so the sign-off hash does not move."""

    return None if {k for k in keys if isinstance(k, str)} == _KEY_SET else keys


def enabled_categories(settings: Mapping[str, Any] | None) -> list[str] | None:
    """The stored list (known keys only), None for all enabled. Stored data that is not a list at all (never written
    by the API) reads as all enabled; a list holding no known key fails closed: nothing is enabled."""

    raw = (settings or {}).get(SETTING)
    if not isinstance(raw, list):
        return None
    return _all_means_none([key for key in KEYS if key in {k for k in raw if isinstance(k, str)}])


def locked_set(settings: Mapping[str, Any] | None) -> frozenset[str]:
    enabled = enabled_categories(settings)
    return frozenset() if enabled is None else frozenset(_KEY_SET - set(enabled))


def is_locked(settings: Mapping[str, Any] | None, category: str | None) -> bool:
    return category is not None and category in locked_set(settings)


def categories_view(settings: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """``[{key, label, enabled}]`` for every category, in the tree's order."""

    locked = locked_set(settings)
    return [{"key": key, "label": label, "enabled": key not in locked} for key, label, _ in cl.CATEGORIES]


def category_of_target(target: Any) -> str | None:
    """The emission category a place belongs to: a line key (``<scope>:<category>:...``) or a category's General
    (``<category>:general``); None for Block 1, Unassigned and anything else."""

    if not isinstance(target, str) or target in cl.FIXED_TARGETS - cl.GENERAL_TARGETS:
        return None
    if target in cl.GENERAL_TARGETS:
        return target.removesuffix(cl.GENERAL_SUFFIX)
    parts = target.split(":")
    if len(parts) >= 3 and parts[1] in _KEY_SET and cl.CATEGORY_SCOPE[parts[1]] == parts[0]:
        return parts[1]
    return None


def locked_in_slots(settings: Mapping[str, Any] | None, targets: Iterable[Any]) -> str | None:
    """The first locked category a document's places are in, else None."""

    locked = locked_set(settings)
    if not locked:
        return None
    for target in targets:
        category = category_of_target(target)
        if category in locked:
            return category
    return None


def locked_error() -> HTTPException:
    return HTTPException(status_code=409, detail=CODE_LOCKED)


def require_unlocked(settings: Mapping[str, Any] | None, category: str | None) -> None:
    """409 ``category_locked`` when ``category`` is locked."""

    if is_locked(settings, category):
        raise locked_error()


def require_targets_unlocked(settings: Mapping[str, Any] | None, targets: Iterable[Any]) -> None:
    if locked_in_slots(settings, targets) is not None:
        raise locked_error()


# --- the engine's categories -----------------------------------------------------------------------------------
# Which tree category each recalculation figure belongs to (the rollup's sources, the comparisons' data points).
SOURCE_CATEGORY = {
    "stationary_combustion": "stationary", "mobile_combustion": "mobile", "fugitive_refrigerants": "fugitive",
    "process_sources": "process", "purchased_electricity": "purchased_energy", "purchased_steam": "purchased_energy",
    "purchased_heating": "purchased_energy", "purchased_cooling": "purchased_energy",
}
POINT_CATEGORY = {
    "stationary_combustion_total": "stationary", "mobile_combustion_total": "mobile", "fugitive_total": "fugitive",
    "process_total": "process", "purchased_electricity_total": "purchased_energy",
    "purchased_steam_total": "purchased_energy", "purchased_heating_total": "purchased_energy",
    "purchased_cooling_total": "purchased_energy", "biogenic_co2": "biogenic",
}
# What a total adds up, by key prefix (longest first): the categories a lock takes out of it.
_TOTAL_PARTS = (
    ("inventory_market", ("stationary", "mobile", "fugitive", "process", "purchased_energy", "contractual")),
    ("inventory", ("stationary", "mobile", "fugitive", "process", "purchased_energy")),
    ("scope2_market", ("purchased_energy", "contractual")),
    ("scope2", ("purchased_energy",)),
    ("scope1", ("stationary", "mobile", "fugitive", "process")),
)
JUDGED = frozenset({"within_tolerance", "exceeds_tolerance"})


def _excluded_from_total(key: str, locked: frozenset[str]) -> list[str]:
    for prefix, parts in _TOTAL_PARTS:
        if key.startswith(prefix):
            return [c for c in parts if c in locked]
    return []


def annotate(response: dict[str, Any], locked: frozenset[str]) -> None:
    """Mark a recalculation's lines, sources and figures with the lock (in place). A locked category's figures are
    ``locked`` (status ``locked``, no value), never 0; a total that would have added a locked category says so
    (``excludes_locked``) and is never judged within tolerance."""

    response["locked_categories"] = sorted(locked, key=KEYS.index)
    for name in ("calculation_lines", "calculation_unplaced"):
        for line in response.get(name) or []:
            category = line.get("category")
            line["locked"] = category in locked
    for key, source in ((response.get("rollup") or {}).get("categories") or {}).items():
        if SOURCE_CATEGORY.get(key) in locked:
            source["status"], source["locked"] = "locked", True
        else:
            source["locked"] = False
    for name, items in (("comparisons", response.get("comparisons")),
                        ("final_outputs", (response.get("rollup") or {}).get("final_outputs"))):
        for item in items or []:
            key = str(item.get("key"))
            if POINT_CATEGORY.get(key) in locked:
                item["status"], item["reason"], item["locked"] = "locked", CODE_LOCKED, True
                item["recalculated"] = item["difference"] = item["difference_pct"] = None
                continue
            item["locked"] = False
            left_out = _excluded_from_total(key, locked)
            if left_out:
                _with_names(item, left_out)
                if item.get("status") in JUDGED:
                    item["status"], item["reason"] = "incomplete", "locked_categories_excluded"
    totals = response.get("scope_totals") or {}
    for key, part in totals.items():
        if isinstance(part, dict):
            _with_names(part, _excluded_from_total(
                "scope2_market" if key == "scope2_market" else key.replace("_location", ""), locked))
    rollup_part = response.get("rollup") or {}
    nodes = rollup_part.get("nodes") or {}
    _annotate_nodes(nodes, locked)
    _annotate_outputs(rollup_part.get("final_outputs") or [], nodes)
    _annotate_terms(nodes, locked)


_LEAF_CATEGORY = {**SOURCE_CATEGORY, "fugitive_purchased_gases": "fugitive"}
_MARKET_SCOPES = frozenset({"scope2_market", "inventory_market"})


def _node_deps(nodes: Mapping[str, Any], key: str, memo: dict[str, tuple[frozenset[str], frozenset[str]]]
               ) -> tuple[frozenset[str], frozenset[str]]:
    """(the categories a node's figure is made of, the extra locked-able parts: contractual instruments on a
    market-based figure that holds electricity)."""

    if key in memo:
        return memo[key]
    memo[key] = (frozenset(), frozenset())  # a cycle adds nothing
    node = nodes.get(key) or {}
    own = POINT_CATEGORY.get(key)
    primary: set[str] = {own} if own in KEYS else set()
    extra: set[str] = set()
    for term in node.get("terms") or []:
        ref = str(term.get("ref") if isinstance(term, Mapping) else "")
        kind, _, name = ref.partition(":")
        if kind == "node":
            sub_primary, sub_extra = _node_deps(nodes, name, memo)
            primary |= sub_primary
            extra |= sub_extra
        elif kind == "category":
            category = _LEAF_CATEGORY.get(name)
            if category is not None:
                primary.add(category)
                if name == "purchased_electricity" and node.get("scope") in _MARKET_SCOPES:
                    extra.add("contractual")
    memo[key] = (frozenset(primary), frozenset(extra))
    return memo[key]


def _annotate_nodes(nodes: dict[str, Any], locked: frozenset[str]) -> None:
    """A rollup node made only of locked categories reads ``locked`` (no figure); one that left a locked category
    out reads ``partial`` with ``excludes_locked``. Never a complete 0.0 for what was not counted."""

    memo: dict[str, tuple[frozenset[str], frozenset[str]]] = {}
    for key, node in nodes.items():
        primary, extra = _node_deps(nodes, key, memo)
        left_out = [c for c in KEYS if c in locked and (c in primary or c in extra)]
        node["locked"] = False
        if not left_out:
            continue
        if primary and primary <= locked:
            node["status"], node["locked"], node["co2e_t"] = "locked", True, None
            node["gases"] = node["lower_bound"] = None
            if "mass_t" in node:
                node["mass_t"] = None
            node["reason"] = CODE_LOCKED
        else:
            _with_names(node, left_out)
            if node.get("status") == "complete":
                node["status"] = "partial"


def _annotate_outputs(outputs: list[Any], nodes: Mapping[str, Any]) -> None:
    """A final output reads what its node reads: locked (no figure, no difference) or partial (never complete)."""

    for item in outputs:
        node = nodes.get(str(item.get("node")))
        if not node:
            continue
        if node.get("locked"):
            item["status"], item["reason"], item["locked"] = "locked", CODE_LOCKED, True
            item["completeness"] = "locked"
            item["recalculated"] = item["difference"] = item["difference_pct"] = item["within_threshold"] = None
            if "candidates" in item:
                item["candidates"] = {k: None for k in item["candidates"]}
        elif node.get("excludes_locked"):
            _with_names(item, node["excludes_locked"])
            if item.get("completeness") == "complete":
                item["completeness"] = "partial"
            if item.get("status") in JUDGED:
                item["status"], item["reason"] = "incomplete", "locked_categories_excluded"
        item.setdefault("locked", False)


def _annotate_terms(nodes: Mapping[str, Any], locked: frozenset[str]) -> None:
    """A node's terms that refer to a locked (or partial) part say so instead of showing a figure."""

    for node in nodes.values():
        for term in node.get("terms") or []:
            if not isinstance(term, dict):
                continue
            kind, _, name = str(term.get("ref") or "").partition(":")
            if kind == "node":
                target = nodes.get(name) or {}
                if target.get("locked"):
                    term["status"], term["co2e_t"] = "locked", None
                elif target.get("excludes_locked"):
                    _with_names(term, target["excludes_locked"])
                    if term.get("status") == "complete":
                        term["status"] = "partial"
            elif kind == "category" and _LEAF_CATEGORY.get(name) in locked:
                term["status"], term["co2e_t"] = "locked", None


def locked_line_stubs(lines: Iterable[Any], locked: frozenset[str], records: Mapping[str, int]) -> list[dict[str, Any]]:
    """A calculation line in a locked category stays in the list, with no figures: ``locked: true``,
    status ``locked``. ``records``: how many records are filed on each line."""

    stubs: list[dict[str, Any]] = []
    for line in lines:
        if line.category not in locked:
            continue
        stubs.append({
            "key": line.key, "scope": line.scope, "category": line.category, "level2": line.level2_label,
            "level2_key": line.level2, "label": line.label, "facility_id": line.facility_id,
            "locked": True, "status": "locked", "reason": CODE_LOCKED, "results": None,
            "flags": [CODE_LOCKED], "records": int(records.get(line.key, 0)), "inputs_incomplete": False})
    return sorted(stubs, key=lambda x: (str(x["level2"]).lower(), str(x["label"]).lower(), str(x["key"])))
