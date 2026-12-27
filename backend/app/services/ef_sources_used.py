"""R-3: the emission factor sources a recalculation actually used, per category and per scope.

Read off what was calculated, never off what was chosen: a category with no result lists none, a category whose
numbers read no emission factor table (refrigerants: the GWP set, not a factor table) lists none, and a source that no
counted line read is not listed. Each entry is ``{id, label, edition}`` (``edition`` is deprecated), the same shape as ``ef_sources.options``.
Entries come in the order the sources are loaded.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from backend.app.services import ef_source

# Categories whose numbers read no emission factor table.
NO_FACTOR_TABLE = frozenset({"fugitive_refrigerants"})
SCOPE_CATEGORIES: dict[str, tuple[str, ...]] = {
    "scope1": ("stationary_combustion", "mobile_combustion", "fugitive_refrigerants"),
    "scope2_location": ("purchased_electricity_location_based", "purchased_steam_location_based",
                        "purchased_heating_location_based"),
    "scope2_market": ("purchased_electricity_market_based", "purchased_steam_market_based",
                      "purchased_heating_market_based"),
}


def entries(source_ids: Iterable[str]) -> list[dict[str, str]]:
    found = set(source_ids)
    ordered = [s for s in ef_source.SOURCE_IDS if s in found]
    # ``edition`` is deprecated (the Year column is dropped): the source's year, never empty, so a client that still
    # prints "label (edition)" renders cleanly until it stops. The backend removes it once the frontend has.
    return [{"id": s, "label": ef_source.label_of(s), "edition": ef_source.SHORT_EDITION.get(s, "")} for s in ordered]


def build(categories: Mapping[str, Any], used: Mapping[str, Iterable[str]]) -> dict[str, Any]:
    """``categories``: the recalculation's category results (None where nothing was calculated).
    ``used``: category -> the sources its counted figures were calculated on."""

    per_category: dict[str, set[str]] = {
        name: set() if result is None or name in NO_FACTOR_TABLE else set(used.get(name, ()))
        for name, result in categories.items()}
    return {
        "scopes": {scope: entries(set().union(*(per_category.get(c, set()) for c in names)))
                   for scope, names in SCOPE_CATEGORIES.items()},
        "categories": {name: entries(ids) for name, ids in per_category.items()},
    }
