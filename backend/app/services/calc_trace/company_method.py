"""The company's own method for a stationary line: the equation it used for each gas, and where its heat content
came from. The line's default follows it (``stationary.company_defaults``); a reviewer's explicit choice always wins.

* ``known`` is False until the company's workbook is read. Then every gas defaults to Eq. 1, as it always has.
* A company that gave no heat content (HHV) used Eq. 1 (Claire, 30 Nov): known, with no equation but Eq. 1.
* ``hhv_basis``: ``"bill"`` (the company used the heat content printed on the bills), ``"default"`` (the source's
  typical one) or None (not known, or the company used none).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

EQ1, EQ2, EQ3 = "eq_1", "eq_2", "eq_3"
EQUATIONS = (EQ1, EQ2, EQ3)
BILL, DEFAULT = "bill", "default"
BASES = (BILL, DEFAULT)


@dataclass(frozen=True)
class CompanyMethod:
    known: bool = False
    equations: Mapping[str, str] = field(default_factory=dict)  # gas -> eq_1 | eq_2 | eq_3, where the company's is known
    hhv_basis: str | None = None
    # BE-11g: the id of the Step 2 unit conversion the company used (``stationary_unit``), where known
    unit_conversion: str | None = None

    def conversion(self) -> str | None:
        """The company's Step 2 conversion; None when the method is unknown or names none."""

        return self.unit_conversion if self.known else None

    def equation(self, gas: str) -> str:
        """The company's equation for ``gas``; Eq. 1 when the method is unknown or the company named none (no HHV)."""

        chosen = self.equations.get(gas) if self.known else None
        return chosen if chosen in EQUATIONS else EQ1

    def basis(self) -> str | None:
        """Where the company's HHV came from; None when unknown or the company used none."""

        return self.hhv_basis if self.known and self.hhv_basis in BASES else None


UNKNOWN = CompanyMethod()


def company_method(line: Mapping[str, Any]) -> CompanyMethod:
    """The company's method for the calculation line ``line`` (a stationary line of the recalculation).

    Today it is unknown: no equation and no HHV of the company's is stored on a line (its company side holds its
    activity and reported total only), so every line defaults to Eq. 1 and the numbers are as they were.
    TODO(BE-11c): read the company's equation per gas and its HHV basis from the accepted workbook cells, and return
    ``CompanyMethod(known=True, equations={...}, hhv_basis=..., unit_conversion=...)``; with no HHV in the workbook, known with no equations.
    """

    return UNKNOWN


def company_method_of_line(key: str | None) -> CompanyMethod:
    """The company's method for the line with this key. The category, the line and the trace all ask it this way, with
    the same line object (its key), so they cannot disagree about a line's method (and so about "on the bills")."""

    return company_method({"key": key})
