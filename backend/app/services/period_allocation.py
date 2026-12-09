"""How much of a record's quantity counts in the engagement's reporting period (methodology decision, 9 Dec 2026).

A leaf module: the recalculation, the Evidence schedule (monthly coverage and its reconciliation), the data quality
checks and the Ask Sustentra data all read the share from here, so a number cannot differ between two screens.

The rules:

1. A record whose service period has no day inside the reporting period counts zero, always, even when a reviewer
   accepted it. This is not a setting.
2. A record whose service period crosses the start or the end of the reporting period counts the share of its
   quantity for the days inside the period: quantity x days inside / days in the service period (days inclusive).
   A single-date record (a fuel transaction, a refrigerant event) is one day: inside counts in full, outside zero.
3. A record with no usable service period (no dates, reversed dates) or an engagement with no reporting period is
   not judged here: it counts as it did before (in full once accepted).

The crossing rule is the one setting, ``period_allocation`` in the engagement's settings:

- ``"pro_rata"`` (default): rule 2 above.
- ``"full_in_end_year"``: a crossing record counts in full in the reporting period its service period ENDS in, and
  zero in the other.

Claire (methodology lead) has not confirmed the crossing rule yet (her question 11). To change the default for every
engagement, change ``DEFAULT_ALLOCATION``; to change one engagement, set ``settings.period_allocation``.

Shares are kept as whole numbers (``numerator`` / ``denominator``) and applied as ``quantity * numerator /
denominator``, so nothing is rounded before the end.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

PRO_RATA = "pro_rata"
FULL_IN_END_YEAR = "full_in_end_year"
ALLOCATIONS = (PRO_RATA, FULL_IN_END_YEAR)
DEFAULT_ALLOCATION = PRO_RATA  # Claire's question 11: change here (or per engagement) when she decides


def allocation_of(settings: Any) -> str:
    """The engagement's crossing rule from its settings JSON (the default when absent or not a known rule)."""

    raw = settings.get("period_allocation") if isinstance(settings, dict) else None
    return raw if raw in ALLOCATIONS else DEFAULT_ALLOCATION


def validate_allocation(value: Any) -> None:
    if value not in ALLOCATIONS:
        raise ValueError(f"period_allocation must be one of: {', '.join(ALLOCATIONS)}")


@dataclass(frozen=True)
class PeriodShare:
    """Where a service period sits against the reporting period, and what share of its quantity counts."""

    days_in: int  # days of the service period inside the reporting period (inclusive)
    days_total: int  # days of the service period (inclusive)
    numerator: int  # the counted share is numerator / denominator
    denominator: int

    @property
    def fraction(self) -> float:
        return self.numerator / self.denominator

    @property
    def outside(self) -> bool:
        return self.days_in <= 0

    @property
    def crosses(self) -> bool:
        return 0 < self.days_in < self.days_total

    def counted(self, quantity: float) -> float:
        """The part of ``quantity`` that counts (exact: ``quantity * numerator / denominator``)."""

        if self.numerator == self.denominator:
            return quantity
        return quantity * self.numerator / self.denominator

    def spread(self, quantity: float, days: int) -> float:
        """The counted quantity's part for ``days`` of the days inside the reporting period (months of coverage)."""

        if self.days_in <= 0:
            return 0.0
        return quantity * self.numerator * days / (self.denominator * self.days_in)

    def to_dict(self) -> dict[str, Any]:
        return {"days_in": self.days_in, "days_total": self.days_total, "fraction": self.fraction}


def share_of(start: Any, end: Any, period: tuple[date | None, date | None],
             allocation: str = DEFAULT_ALLOCATION) -> PeriodShare | None:
    """The share for a service period (a single date: ``start == end``; one side missing: that day), or None when
    it is not judged: no reporting period, no usable dates, or a reversed service period."""

    if period[0] is None or period[1] is None:
        return None
    first = start if isinstance(start, date) else None
    last = end if isinstance(end, date) else None
    if first is None and last is None:
        return None
    first, last = first or last, last or first
    assert first is not None and last is not None
    days = (last - first).days + 1
    if days <= 0:
        return None
    inside = max(0, (min(last, period[1]) - max(first, period[0])).days + 1)
    if inside <= 0:
        return PeriodShare(0, days, 0, 1)
    if inside >= days or allocation != FULL_IN_END_YEAR:
        return PeriodShare(inside, days, inside, days)
    # crossing, counted in the period the service period ends in (the end is inside this one: all or nothing)
    return PeriodShare(inside, days, 1 if period[0] <= last <= period[1] else 0, 1)
