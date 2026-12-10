"""Test helper: give a facility a consolidated share the way production does, through an accepted Equity Share
approach (the share typed in Setup, ``consolidated_shares``, is deprecated and no longer read)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from backend.app.services import consolidation_basis as cb


def equity_basis(shares: Mapping[str, float], facilities: list[Mapping[str, Any]]) -> dict[str, Any]:
    """An accepted Equity Share basis: each facility is its own entity at its share in ``shares`` (100 if absent)."""

    entities = [{"field_id": f"entity:{f['facilityId']}", "name": str(f["name"]), "facilities": [str(f["name"])],
                 "equity_share_pct": float(shares.get(f["facilityId"], 100.0)), "included": None,
                 "financial_control": None} for f in facilities]
    return {"approach": "Equity Share", "entities": entities}


def with_equity_shares(engagement: dict[str, Any], shares: Mapping[str, float]) -> dict[str, Any]:
    """The engagement with ``shares`` (facility id to %) applied as an accepted Equity Share approach."""

    out = dict(engagement)
    out[cb.ATTACHED] = equity_basis(shares, engagement["settings"]["facilities"])
    return out


def move_typed_shares(engagement: dict[str, Any]) -> dict[str, Any]:
    """For tests of the share arithmetic that still say their shares as a ``consolidated_shares`` dict: take that
    dict out of the settings and apply it as an accepted Equity Share approach."""

    recalculation = dict(engagement["settings"].get("recalculation") or {})
    shares = recalculation.pop("consolidated_shares", None)
    if not shares:
        return engagement
    out = {**engagement, "settings": {**engagement["settings"], "recalculation": recalculation}}
    return with_equity_shares(out, shares)
