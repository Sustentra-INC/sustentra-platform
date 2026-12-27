"""A response without its market-based figures, for comparisons with outputs recorded before PRO-117 (market-based
reads the residual mix and supplier factors only; its behaviour is tested in ``test_market_based_residual``)."""

from __future__ import annotations

from typing import Any


def without_market(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: without_market(v) for k, v in value.items() if "market" not in k}
    if isinstance(value, list):
        return [without_market(v) for v in value
                if not (isinstance(v, dict) and "market" in str(v.get("key", "")))]
    return value
