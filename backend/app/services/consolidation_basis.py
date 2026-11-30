"""Where a facility's consolidated share comes from (BE-11b).

Product ruling (Claire, 30 Nov): the share comes from the consolidation approach the reviewer confirmed on Methodology
review, and is applied at each facility and fuel calculation line. The category and scope totals add those lines up.

Per facility, in this order:

1. **Approach.** Methodology review's confirmed ``consolidation_approach`` and its confirmed entity rows (the
   "Entities and facilities in the boundary" table). A facility is matched to its entity by name: the entity's
   ``facilities`` list names it, as Setup does (case and spacing aside).
   * Equity Share: the entity's ``equity_share_pct``.
   * Financial Control or Operational Control: 100 when the entity is ``included`` (Yes), 0 when it is not (No). A
     facility at 0 is *outside the boundary*: its lines are kept, marked, and counted nowhere.
2. **Fallback.** Nothing confirmed yet, or the entity table cannot decide this facility (the facility is in no
   entity or in several, or the entity does not state what the approach needs): the share typed in Setup
   (``settings.recalculation.consolidated_shares``), 100 when none was typed. Never a guess, and the source says so.

Only confirmed values count (a reviewer accepted or edited them); a suggestion decides nothing. Nothing is rounded.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.services import workpaper_item_service
from backend.app.services.methodology_review import CONSOLIDATION_APPROACHES, upgrade_entity_value

KIND = "methodology"
APPROACH_FIELD = "consolidation_approach"
ENTITY_PREFIX = "entity:"
ATTACHED = "methodology_consolidation"  # the key the engagement dict carries the basis under
SETUP_FIELD = "settings.recalculation.consolidated_shares"
EQUITY, FINANCIAL, OPERATIONAL = CONSOLIDATION_APPROACHES

# Why the confirmed approach could not decide a facility (the source then says ``setup`` and why).
NOT_IN_ANY_ENTITY = "facility_in_no_entity"
IN_SEVERAL_ENTITIES = "facility_in_several_entities"
NO_EQUITY_SHARE = "entity_has_no_equity_share"
NOT_INCLUDED_CONFIRMED = "entity_inclusion_not_stated"


@dataclass(frozen=True)
class Share:
    """A facility's consolidated share and where it came from. ``excluded``: outside the consolidation boundary."""

    pct: float
    source: dict[str, Any]
    excluded: bool = False


def _confirmed(record: Mapping[str, Any] | None) -> Any | None:
    """The value of a record's decision when the reviewer accepted or edited it, else None."""

    if not isinstance(record, Mapping) or record.get("removed"):
        return None
    decision = record.get("decision")
    if isinstance(decision, Mapping) and decision.get("status") in ("accepted", "edited"):
        return decision.get("value")
    return None


def basis_from_records(records: Mapping[str, Mapping[str, Any]]) -> dict[str, Any] | None:
    """The confirmed approach and the confirmed entity rows of Methodology review, or None when no approach has been
    confirmed (then every share is Setup's)."""

    approach = _confirmed(records.get(APPROACH_FIELD))
    if approach not in CONSOLIDATION_APPROACHES:
        return None
    entities: list[dict[str, Any]] = []
    for key, record in records.items():
        if not str(key).startswith(ENTITY_PREFIX):
            continue
        value = _confirmed(record)
        if not isinstance(value, Mapping):
            continue
        value = upgrade_entity_value(dict(value))
        entities.append({
            "field_id": str(key), "name": str(value.get("name") or ""),
            "facilities": [str(f) for f in value.get("facilities") or [] if isinstance(f, str)],
            "equity_share_pct": value.get("equity_share_pct"), "included": value.get("included"),
        })
    return {"approach": approach, "entities": entities}


async def load_basis(db: AsyncSession, engagement_id: uuid.UUID | str) -> dict[str, Any] | None:
    rows = await workpaper_item_service.list_items(db, engagement_id, KIND)  # type: ignore[arg-type]
    return basis_from_records({str(r["item_key"]): r["payload"] for r in rows
                               if r["item_key"] == APPROACH_FIELD or str(r["item_key"]).startswith(ENTITY_PREFIX)})


async def attach_basis(db: AsyncSession, engagement: dict[str, Any]) -> dict[str, Any]:
    """The engagement with the Methodology consolidation basis the recalculation reads (every caller of the
    recalculation attaches it, as it does the GWP choice)."""

    return {**engagement, ATTACHED: await load_basis(db, engagement["id"])}


def _same(name: Any) -> str:
    return " ".join(str(name or "").split()).casefold()


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def setup_share(setup_pct: float | None, approach: str | None = None, why: str | None = None) -> Share:
    """The share typed in Setup (100 when none was), as the fallback."""

    source: dict[str, Any] = {"kind": "setup", "field": SETUP_FIELD, "entered": setup_pct is not None}
    if approach is not None:
        source["approach"] = approach
        source["unresolved"] = why
    return Share(100.0 if setup_pct is None else float(setup_pct), source)


def resolve(basis: Mapping[str, Any] | None, facility_name: str | None, setup_pct: float | None) -> Share:
    """One facility's share: its entity's under the confirmed approach, else Setup's. ``setup_pct`` is the number
    typed in Setup for it (None: none typed)."""

    if not basis:
        return setup_share(setup_pct)
    approach = str(basis["approach"])
    wanted = _same(facility_name)
    found = [e for e in basis["entities"] if wanted and any(_same(f) == wanted for f in e["facilities"])]
    if not found:
        return setup_share(setup_pct, approach, NOT_IN_ANY_ENTITY)
    if len(found) > 1:
        return setup_share(setup_pct, approach, IN_SEVERAL_ENTITIES)
    entity = found[0]
    if approach == EQUITY:
        pct, field_ = _number(entity["equity_share_pct"]), "equity_share_pct"
        if pct is None:
            return setup_share(setup_pct, approach, NO_EQUITY_SHARE)
    else:  # financial or operational control: the entity is in the boundary (100) or it is not (0)
        included, field_ = entity["included"], "included"
        if included not in ("Yes", "No"):
            return setup_share(setup_pct, approach, NOT_INCLUDED_CONFIRMED)
        pct = 100.0 if included == "Yes" else 0.0
    return Share(pct, {"kind": "methodology", "field": APPROACH_FIELD, "approach": approach, "entity": entity["name"],
                       "entity_field": entity["field_id"], "basis": field_}, excluded=pct == 0.0)
