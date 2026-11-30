"""The heat content (HHV) Eq. 2 can use for a stationary line besides one a reviewer enters for it (BE-15f, BE-11i).

Two sources, in the unit Step 2 leaves the line's fuel in (``MMBtu/<unit>``):

* ``bill``: the heat content a bill prints, read by the rules or by Sustentra's AI and then **accepted** by a reviewer
  on the record. Per record. A heat content nobody has accepted never counts. When the bills of a line differ, the line's
  HHV is Σ(quantity × HHV) ÷ Σ quantity, so Eq. 2 gives exactly Σ quantity × HHV × EF₂. It is usable only when every
  counted record of the line has one (else it says how many do not).
* ``default``: the typical heat content of the line's emission factor source (Hub Table 1 or Subpart C C-1).

Which one a line uses: the company's method (``company_method.hhv_basis``) or the reviewer's choice (``hhv_source``);
without either, the source's. An HHV a reviewer enters for the line wins over both. This module only builds the offer; the
equation and the HHV it works with are chosen in ``stationary`` and ``decisions``.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from backend.app.domain import fuel_units
from backend.app.services.calc_trace.company_method import BILL, DEFAULT
from backend.app.services.calc_trace.model import SourceRef
from backend.app.services.reviewed_evidence import to_number

CHOICE_ID = "hhv_source"
FIELD = "heat_content"
BAND = (0.5, 2.0)  # a bill's heat content is taken within this factor of the source's typical one (Btu is not MMBtu)


@dataclass(frozen=True)
class BillHHV:
    """One counted record's accepted heat content, as MMBtu per the line's unit."""

    record: str
    document_id: str
    file_name: str | None
    candidate_id: str | None
    page: int | None
    quote: str | None
    quantity: float  # the record's counted quantity, in the line's unit
    value: float  # MMBtu per the line's unit
    as_read: str  # "1.03 therm/ccf"


@dataclass
class Offer:
    unit: str  # MMBtu/<line unit>
    default: float | None
    default_cite: str | None
    bills: list[BillHHV] = field(default_factory=list)
    records: int = 0  # the line's counted records
    refused: list[str] = field(default_factory=list)  # an accepted bill heat content that cannot be used, and why

    @property
    def complete(self) -> bool:
        """Every counted record of the line has a usable accepted heat content."""

        return self.records > 0 and len(self.bills) == self.records

    @property
    def has_bills(self) -> bool:
        return bool(self.bills or self.refused)

    @property
    def usable(self) -> bool:
        """Eq. 2 has a heat content to work with, with none entered for the line."""

        return self.default is not None or self.complete

    def bill_value(self) -> float:
        """Σ(quantity × HHV) ÷ Σ quantity over the line's records, exact (``fsum``)."""

        return math.fsum(b.quantity * b.value for b in self.bills) / math.fsum(b.quantity for b in self.bills)

    def why_no_bill(self) -> str | None:
        if self.complete:
            return None
        if not self.has_bills:
            return "No bill on this line has an accepted heat content."
        missing = self.records - len(self.bills)
        text = f"{missing} of {self.records} bills have no accepted heat content."
        return " ".join([text, *self.refused]) if self.refused else text

    def value_of(self, basis: str) -> float | None:
        return self.bill_value() if basis == BILL and self.complete else self.default if basis == DEFAULT else None

    def source_of(self, basis: str) -> SourceRef:
        if basis == DEFAULT:
            return SourceRef("reference", dataset="Heat content of the line's emission factor source",
                             citation=self.default_cite or "emission factor source")
        if len(self.bills) == 1:
            only = self.bills[0]
            return SourceRef("document", document_id=only.document_id, candidate_id=only.candidate_id,
                             file_name=only.file_name, page=only.page, quote=only.quote)
        shown = "; ".join(f"{b.file_name or b.document_id}: {b.value:g}" for b in self.bills)
        return SourceRef("derived", label=f"Σ(quantity × heat content) ÷ Σ quantity over {len(self.bills)} bills "
                                          f"({shown} {self.unit})", from_=sorted({b.document_id for b in self.bills}))


def _parts(unit_text: str) -> tuple[str, str] | None:
    parts = re.split(r"\s*/\s*|\s+per\s+", unit_text.strip(), maxsplit=1, flags=re.IGNORECASE)
    return (parts[0], parts[1]) if len(parts) == 2 else None


def to_mmbtu_per(value: float, unit_text: str | None, to_unit: str) -> float:
    """A heat content as read ("1.03", "therm/ccf") as MMBtu per ``to_unit``. ``ValueError`` says why it cannot be."""

    parts = _parts(unit_text or "")
    if parts is None:
        raise ValueError(f"its unit ({unit_text or 'none'}) does not read '<energy>/<unit>'")
    energy = fuel_units.canonical_unit(parts[0]) or fuel_units.find_unit(parts[0])
    per = fuel_units.canonical_unit(parts[1]) or fuel_units.find_unit(parts[1])
    if energy is None or per is None:
        raise ValueError(f"its unit ({unit_text}) is not one Sustentra reads")
    try:
        return fuel_units.heat_content_mmbtu_per(value, energy, per, to_unit)
    except fuel_units.UnitError as exc:
        raise ValueError(f"its unit ({unit_text}) cannot be taken per {to_unit}") from exc


def build(contribs: Iterable[Any], to_unit: str, default: float | None, default_cite: str | None) -> Offer:
    """The offer for a line's counted records (``Contribution``s of one run): each record's accepted heat content,
    checked against the source's typical one (``default``) when there is one."""

    offer = Offer(f"MMBtu/{to_unit}", default, default_cite)
    for c in contribs:
        offer.records += 1
        item = c.record.fields.get(FIELD)
        number = to_number(c.record.reviewed(FIELD))
        if item is None or number is None:  # nothing accepted on this record: a reading nobody accepted never counts
            continue
        label = f"{c.record.label}"
        try:
            value = to_mmbtu_per(number, c.record.unit_of(FIELD), to_unit)
            quantity = fuel_units.convert_exact(c.counted, c.unit, to_unit)
        except (ValueError, fuel_units.UnitError) as exc:
            offer.refused.append(f"{label}: the heat content {number:g} {c.record.unit_of(FIELD) or ''} is not used, "
                                 f"{exc}.".replace("  ", " "))
            continue
        if not (math.isfinite(value) and value > 0 and math.isfinite(quantity) and quantity > 0):
            offer.refused.append(f"{label}: the heat content is not used, it must be a number above 0.")
            continue
        if default is not None and not default * BAND[0] <= value <= default * BAND[1]:
            offer.refused.append(
                f"{label}: a heat content of {value:g} MMBtu per {to_unit} is outside {default * BAND[0]:g} to "
                f"{default * BAND[1]:g}, around the {default:g} of the emission factor source. Check the unit.")
            continue
        ref = item.source_reference or {}
        page = ref.get("page_number")
        offer.bills.append(BillHHV(
            label, c.record.document_id, c.record.file_name, item.candidate_id,
            int(page) if isinstance(page, int) and not isinstance(page, bool) else None,
            str(ref["text_snippet"]) if ref.get("text_snippet") else None, quantity, value,
            f"{number:g} {c.record.unit_of(FIELD) or ''}".strip()))
    return offer
