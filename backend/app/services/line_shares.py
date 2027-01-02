"""PRO-97: the consolidated share on a line that holds several facilities' bills (a Company-wide line, or a group the
documents or the user named: ``calculation_lines.spans_facilities``). The line adds up quantities; each bill keeps its
own facility's share and grid region. A facility line has one share and never comes here.

A run's share is its bills' shares weighted by their quantity, so ``mass x share`` on the run is the sum of each bill's
``mass x share``. The line's share is the runs' shares weighted by their CO2e.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from typing import Any

from backend.app.services import calculation_lines as cl
from backend.app.services import consolidation_basis as basis
from backend.app.services.reviewed_evidence import EXCLUDED_SITE

SOURCE_KIND = "per_bill"


def bill_share(accepted: Mapping[str, Any] | None, placement: cl.RecordPlacement | None) -> basis.Share:
    """One bill's share: its facility's under the accepted approach. A bill with no known facility counts 100 with no
    approach and under either control approach, and has no share (0, with an open item) under Equity Share."""

    facility = placement.facility if placement is not None else None
    if facility is None:
        return basis.resolve(accepted, None, None)
    if facility.get(EXCLUDED_SITE):
        return basis.left_out()
    return basis.resolve(accepted, str(facility.get("name")), cl.facility_anchor_id(facility))


def line_source(accepted: Mapping[str, Any] | None) -> dict[str, Any]:
    """Where a shared line's share comes from."""

    if not accepted:
        return basis.default_share().source
    return {"kind": SOURCE_KIND, "field": basis.APPROACH_FIELD, "approach": str(accepted["approach"])}


def weighted(pairs: Iterable[tuple[float, float]]) -> float | None:
    """The share of ``(quantity, share)`` pairs, in percent. One share for all of them is that share exactly. None when
    the shares differ and the quantities add up to 0: there is no share that gives the bills' own figures."""

    found = list(pairs)
    shares = {share for _, share in found}
    if len(shares) <= 1:
        return next(iter(shares), 100.0)
    if all(quantity == 0.0 for quantity, _ in found):
        return max(shares)  # nothing at any share is nothing: the share changes no figure
    total = sum(quantity for quantity, _ in found)
    if math.isclose(total, 0.0, abs_tol=1e-12):
        return None
    return sum(quantity * share for quantity, share in found) / total
