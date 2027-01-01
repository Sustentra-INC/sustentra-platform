"""The heat content (HHV) Eq. 2 can use for a stationary line besides one a reviewer enters for it (BE-15f, BE-11i).

Two sources, in the unit Step 2 leaves the line's fuel in (``MMBtu/<unit>``):

* ``bill``: the heat content a bill prints, read by the rules or by Sustentra's AI and then **accepted** by a reviewer
  on the record. Per record. A heat content nobody has accepted never counts. When the bills of a line differ, the line's
  HHV is Σ(quantity × HHV) ÷ Σ quantity, so Eq. 2 gives exactly Σ quantity × HHV × EF₂. It is usable only when every
  counted record of the line has one (else it says how many do not).
* ``default``: the typical heat content of the line's emission factor source (Hub Table 1 or Subpart C C-1).

Which one a line uses: the company's method (``company_method.hhv_basis``) or the reviewer's choice (``hhv_source``);
without either, each bill's accepted, in-band one for its own quantity, the source's typical one for a bill without,
and the typical one for the line when no bill has one (E4). A company's own accepted heat content comes before both. An HHV a reviewer enters for the line wins over both. This module only builds the offer; the
equation and the HHV it works with are chosen in ``stationary`` and ``decisions``.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from typing import Any

from backend.app.domain import fuel_units
from backend.app.services import ef_source
from backend.app.services.calc_trace.company_method import BILL, DEFAULT, CompanyHeat
from backend.app.services.calc_trace.model import SourceRef
from backend.app.services.reviewed_evidence import to_number

CHOICE_ID = "hhv_source"
COMPANY = "company"  # the heat content in the company's workbook: a basis only a company on Eq. 2 gives, not an option
FIELD = "heat_content"
BAND = (0.5, 2.0)  # a bill's heat content is taken within this factor of the source's typical one (Btu is not MMBtu)
# E4: the bills' heat contents become the line's DEFAULT only within this tighter factor of the source's typical one; a
# reviewer can still choose a bill value that is outside it (but inside BAND).
AUTO_BAND = (0.85, 1.20)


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
    gaps: list[tuple[str, float, bool]] = field(default_factory=list)  # (record, quantity, refused) with no usable bill HHV

    company: CompanyHeat | None = None  # the company's own heat content, when the line is on it
    company_value: float | None = None  # the same, in ``unit``

    def company_in_unit(self, heat: CompanyHeat, fuel: str) -> float | None:
        """The company's heat content in the line's unit, or None where it cannot be used: a unit that does not fit, or a
        value outside the check every heat content passes (Btu for MMBtu)."""

        to_unit = self.unit.split("/", 1)[1]
        parts = _parts(heat.unit)  # as printed; kBtu is read here, while on a bill "MBtu" and "kBtu" are not
        energy = fuel_units.canonical_unit(parts[0], thermal=True) if parts else None
        per = fuel_units.canonical_unit(parts[1]) if parts else None
        if energy is None or per is None:
            return None
        try:
            value = fuel_units.heat_content_mmbtu_per(heat.value, energy, per, to_unit)
        except fuel_units.UnitError:
            return None
        if not (math.isfinite(value) and value > 0) or ef_source.hhv_problem(fuel, to_unit, value) is not None:
            return None
        if self.default is not None and not self.default * BAND[0] <= value <= self.default * BAND[1]:
            return None
        return value

    @property
    def complete(self) -> bool:
        """Every counted record of the line has a usable accepted heat content."""

        return self.records > 0 and len(self.bills) == self.records

    @property
    def bill_usable(self) -> bool:
        """The bills' basis can be worked: at least one record has an accepted heat content, and a record without one
        has the source's typical one to use in its place."""

        return bool(self.bills) and (not self.gaps or self.default is not None)

    def out_of_auto_band(self) -> list[BillHHV]:
        """The accepted bill heat contents too far from the source's typical one to be the default (E4)."""

        if self.default is None:
            return []
        return [b for b in self.bills if not self.default * AUTO_BAND[0] <= b.value <= self.default * AUTO_BAND[1]]

    @property
    def auto_usable(self) -> bool:
        """The bills' heat contents are the line's default: every counted record has an accepted, in-band one, all
        within ``AUTO_BAND`` of the source's typical one (E4)."""

        return self.complete and not self.out_of_auto_band()

    def in_auto_band(self) -> Offer:
        """The offer the bills' DEFAULT is worked from (E4): each bill stands alone, so one outside ``AUTO_BAND`` takes the
        source's typical heat content for its own quantity and the others keep theirs."""

        far = self.out_of_auto_band()
        if not far or self.default is None:
            return self
        return replace(self, bills=[b for b in self.bills if b not in far],
                       gaps=[*self.gaps, *((b.record, b.quantity, True) for b in far)],
                       refused=[*self.refused, self._outside(far)])

    def _outside(self, far: list[BillHHV]) -> str:
        shown = ", ".join(f"{b.file_name or b.document_id}: {b.value:g}" for b in far)
        return (f"{len(far)} accepted heat content(s) ({shown} {self.unit}) are outside "
                f"{AUTO_BAND[0]:g} to {AUTO_BAND[1]:g} times the source's typical {self.default:g}.")

    def why_not_auto(self) -> str | None:
        """Why the bills' heat contents are not the line's default, in words (none accepted, partial, out of band, or
        both), or None when they are."""

        if self.auto_usable or self.records == 0:
            return None
        parts = []
        if not self.bills and not self.refused:
            parts.append("No bill on this line has an accepted heat content.")
        elif self.gaps:
            parts.append(f"{len(self.gaps)} of {self.records} bills have no usable accepted heat content"
                         + (" (see below)." if self.refused else "."))
        far = self.out_of_auto_band()
        if far and self.default is not None:
            parts.append(self._outside(far))
        if not parts:
            return None
        return " ".join(parts) + " The source's typical heat content is the default; choose the bills' to use them."

    @property
    def has_bills(self) -> bool:
        return bool(self.bills or self.refused)

    @property
    def usable(self) -> bool:
        """Eq. 2 has a heat content to work with, with none entered for the line."""

        return self.default is not None or self.bill_usable

    def bill_value(self) -> float:
        """Σ(quantity × HHV) ÷ Σ quantity over the line's records, exact (``fsum``). A record with no accepted heat
        content counts with the source's typical one."""

        fill = self.default or 0.0
        return (math.fsum([b.quantity * b.value for b in self.bills] + [g[1] * fill for g in self.gaps])
                / math.fsum([b.quantity for b in self.bills] + [g[1] for g in self.gaps]))

    def gap_note(self) -> str | None:
        """Which records use the source's typical heat content, and why: none accepted, or one refused (named)."""

        if not self.gaps:
            return None
        parts = []
        none = [g[0] for g in self.gaps if not g[2]]
        if none and self.bills:
            parts.append("These records have no accepted heat content and use the source's typical one: "
                         + ", ".join(none) + ".")
        if self.refused:
            parts.append(" ".join(self.refused) + " These records use the source's typical heat content.")
        return " ".join(parts) or None

    def why_no_bill(self) -> str | None:
        if self.bill_usable:
            return None
        if not self.bills:
            return " ".join(["No bill on this line has a usable accepted heat content.", *self.refused])
        return (f"{len(self.gaps)} of {self.records} bills have no usable heat content and the emission factor "
                "source has no typical one to use for them. " + " ".join(self.refused)).strip()

    def value_of(self, basis: str) -> float | None:
        if basis == COMPANY:
            return self.company_value
        return self.bill_value() if basis == BILL and self.bill_usable else self.default if basis == DEFAULT else None

    def source_of(self, basis: str) -> SourceRef:
        if basis == COMPANY and self.company is not None:
            return SourceRef(**dict(self.company.source))
        if basis == DEFAULT:
            return SourceRef("reference", dataset="Heat content of the line's emission factor source",
                             citation=self.default_cite or "emission factor source")
        if len(self.bills) == 1 and not self.gaps:
            only = self.bills[0]
            return SourceRef("document", document_id=only.document_id, candidate_id=only.candidate_id,
                             file_name=only.file_name, page=only.page, quote=only.quote)
        shown = "; ".join([f"{b.file_name or b.document_id}: {b.value:g}" for b in self.bills]
                          + [f"{g[0]}: {self.default:g} (source default)" for g in self.gaps])
        return SourceRef("derived", label=f"Σ(quantity × heat content) ÷ Σ quantity over "
                                          f"{len(self.bills) + len(self.gaps)} bills ({shown} {self.unit})",
                         from_=sorted({b.document_id for b in self.bills}))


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


def build(contribs: Iterable[Any], to_unit: str, default: float | None, default_cite: str | None,
          fuel: str | None = None) -> Offer:
    """The offer for a line's counted records (``Contribution``s of one run): each record's accepted heat content,
    checked against the source's typical one (``default``) when there is one."""

    offer = Offer(f"MMBtu/{to_unit}", default, default_cite)
    for c in contribs:
        offer.records += 1
        item = c.record.fields.get(FIELD)
        number = to_number(c.record.reviewed(FIELD))
        label = f"{c.record.label}"
        try:
            quantity_any = fuel_units.convert_exact(c.counted, c.unit, to_unit)
        except fuel_units.UnitError:
            quantity_any = 0.0
        if item is None or number is None:  # nothing accepted on this record: a reading nobody accepted never counts
            offer.gaps.append((label, quantity_any, False))
            continue
        try:
            value = to_mmbtu_per(number, c.record.unit_of(FIELD), to_unit)
            quantity = fuel_units.convert_exact(c.counted, c.unit, to_unit)
        except (ValueError, fuel_units.UnitError) as exc:
            offer.refused.append(f"{label}: the heat content {number:g} {c.record.unit_of(FIELD) or ''} is not used, "
                                 f"{exc}.".replace("  ", " "))
            offer.gaps.append((label, quantity_any, True))
            continue
        if not (math.isfinite(quantity) and quantity > 0):
            offer.refused.append(f"{label}: the quantity is zero or negative (a credit or correction), so a heat content "
                                 "weighted by quantity cannot be worked from the bills for this line.")
            offer.gaps.append((label, quantity_any, True))
            continue
        if not (math.isfinite(value) and value > 0):
            offer.refused.append(f"{label}: the heat content is not used, it must be a number above 0.")
            offer.gaps.append((label, quantity_any, True))
            continue
        shared = ef_source.hhv_problem(fuel, to_unit, value) if fuel else None  # the check every line HHV passes
        if shared is not None:
            offer.refused.append(f"{label}: the heat content is not used. {shared}")
            offer.gaps.append((label, quantity_any, True))
            continue
        if default is not None and not default * BAND[0] <= value <= default * BAND[1]:
            offer.refused.append(
                f"{label}: a heat content of {value:g} MMBtu per {to_unit} is outside {default * BAND[0]:g} to "
                f"{default * BAND[1]:g}, around the {default:g} of the emission factor source. Check the unit.")
            offer.gaps.append((label, quantity_any, True))
            continue
        ref = item.source_reference or {}
        page = ref.get("page_number")
        offer.bills.append(BillHHV(
            label, c.record.document_id, c.record.file_name, item.candidate_id,
            int(page) if isinstance(page, int) and not isinstance(page, bool) else None,
            str(ref["text_snippet"]) if ref.get("text_snippet") else None, quantity, value,
            f"{number:g} {c.record.unit_of(FIELD) or ''}".strip()))
    return offer
