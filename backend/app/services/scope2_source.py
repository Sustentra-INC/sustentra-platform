"""R-4: the emission factor source of Scope 2 (purchased electricity, steam and heat).

The Methodology review picks a source for Scope 2 as it does for Scope 1 (``ef_source``). Scope 2 reads two tables
of it: the eGRID subregion rates (electricity, Hub Table 6) and steam and heat (Hub Table 7). ``Scope2Reference`` is
the engagement's default reference with those two lookups taken from the chosen source and nothing else changed: GWPs,
Scope 1 fuels and mobile factors still read the default, so no Scope 1 number moves.

A source that has no such table (40 CFR 98 Subpart C holds Tables C-1 and C-2 only) is never replaced by another one:
the lookup raises, and the recalculation reports it for the reviewer (``lacks``, ``missing_message``)."""

from __future__ import annotations

from typing import Any

from backend.app.reference.emission_factor_loader import (
    DEFAULT_SOURCE_ID, EmissionFactorNotFoundError, EmissionFactorReference, Factor, emission_factor_source,
)
from backend.app.services import ef_source

ELECTRICITY, THERMAL = "electricity", "steam_heat"  # the two tables of a source Scope 2 reads
WHAT = {ELECTRICITY: "electricity (eGRID subregion) factors", THERMAL: "steam and heat factors"}


def lacks(source_id: str, table: str) -> bool:
    """True when ``source_id`` holds no ``table`` ("electricity" or "steam_heat") at all."""

    return not emission_factor_source(source_id).data.get(table)


def sources_with(table: str) -> list[str]:
    return [s for s in ef_source.OFFERED_IDS if not lacks(s, table)]  # offered sources only (not retired)


def missing_message(source_id: str, table: str) -> str:
    name = ef_source.label_of(source_id)
    options = " or ".join(ef_source.label_of(s) for s in sources_with(table))
    return (f"{name} has no {WHAT[table]}, so purchased {'electricity' if table == ELECTRICITY else 'steam and heat'} "
            f"is not calculated on it and not on another source in its place. Choose {options} for Scope 2 under "
            f"Factors on the Methodology review.")


class Scope2Reference(EmissionFactorReference):
    """The default reference with Scope 2's tables read from ``source_id``."""

    def __init__(self, base: EmissionFactorReference, source_id: str) -> None:
        super().__init__(base.data)
        self.source_id = source_id
        self._scope2 = emission_factor_source(source_id)

    def electricity(self, subregion: str) -> dict[str, Factor]:
        if lacks(self.source_id, ELECTRICITY):
            raise EmissionFactorNotFoundError(missing_message(self.source_id, ELECTRICITY))
        return self._scope2.electricity(subregion)

    def steam_heat(self) -> dict[str, Factor]:
        if lacks(self.source_id, THERMAL):
            raise EmissionFactorNotFoundError(missing_message(self.source_id, THERMAL))
        return self._scope2.steam_heat()

    def egrid_subregions(self) -> list[dict[str, Any]]:
        return self._scope2.egrid_subregions()


def view(base: EmissionFactorReference, source_id: str) -> EmissionFactorReference:
    """``base`` itself for the default source (every number as before), else the Scope 2 view of ``source_id``."""

    return base if source_id == DEFAULT_SOURCE_ID else Scope2Reference(base, source_id)
