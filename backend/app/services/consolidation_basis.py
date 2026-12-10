"""Where a facility's consolidated share comes from (BE-11b).

Product ruling (Claire, 30 Nov): the share comes from the consolidation approach the reviewer confirmed on Methodology
review, and is applied at each facility and fuel calculation line. The category and scope totals add those lines up.

Per facility, in this order:

1. **Approach.** Methodology review's confirmed ``consolidation_approach`` and its confirmed entity rows (the
   "Entities and facilities in the boundary" table). A facility is matched to its entity by name: the entity's
   ``facilities`` list names it, as Setup does (case and spacing aside).
   * Equity Share: the entity's ``equity_share_pct``.
   * Financial Control: the entity's ``financial_control`` when it is a number from 0 to 100 (the % the company
     discloses for it, a joint venture's share); otherwise 100 when the entity is ``included`` (Yes), 0 when it is
     not (No). An entity listed outside the boundary (No) that also discloses a % contradicts itself: unmapped.
   * Operational Control: 100 when the entity is ``included`` (Yes), 0 when it is not (No).
   A facility at 0 is *outside the boundary*: its lines are kept, marked, and counted nowhere.
2. **Default.** Only when no approach is confirmed at all: 100, labelled ``default``. The share typed in Setup
   (``settings.recalculation.consolidated_shares``, deprecated, still accepted on input) is no longer read.

With an approach confirmed, a facility that does not map to exactly one entity (a near-miss name, two matches, none, or
an entity that does not state what the approach needs) is **unmapped**: never 100. Its line has no
share-adjusted figure, counts 0 in the totals, and an open item (``consolidated_share_unmapped``) says so until a
reviewer maps the facility to an entity (``consolidation_mapping``: add-only decisions, which win over the name).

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
EQUITY, FINANCIAL, OPERATIONAL = CONSOLIDATION_APPROACHES

# Why the confirmed approach could not decide a facility (the source then says ``setup`` and why).
NOT_IN_ANY_ENTITY = "facility_in_no_entity"
IN_SEVERAL_ENTITIES = "facility_in_several_entities"
NO_EQUITY_SHARE = "entity_has_no_equity_share"
NOT_INCLUDED_CONFIRMED = "entity_inclusion_not_stated"
FINANCIAL_CONTROL_OUT_OF_RANGE = "entity_financial_control_not_0_to_100"
OUTSIDE_BUT_PCT_DISCLOSED = "entity_outside_boundary_but_financial_control_disclosed"


@dataclass(frozen=True)
class Share:
    """A facility's consolidated share and where it came from. ``excluded``: outside the consolidation boundary."""

    pct: float
    source: dict[str, Any]
    excluded: bool = False
    unmapped: bool = False  # an approach is confirmed and this facility cannot be tied to one entity: no share yet


def _confirmed(record: Mapping[str, Any] | None) -> Any | None:
    """The value of a record's decision when the reviewer accepted it, else None. An edited value waits for Accept and counts as nothing."""

    if not isinstance(record, Mapping) or record.get("removed"):
        return None
    decision = record.get("decision")
    if isinstance(decision, Mapping) and decision.get("status") == "accepted":
        return decision.get("value")
    return None


def basis_from_records(records: Mapping[str, Mapping[str, Any]]) -> dict[str, Any] | None:
    """The confirmed approach and the confirmed entity rows of Methodology review, or None when no approach has been
    confirmed (then every share is 100)."""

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
            "financial_control": value.get("financial_control"),
        })
    return {"approach": approach, "entities": entities}


async def load_basis(db: AsyncSession, engagement_id: uuid.UUID | str) -> dict[str, Any] | None:
    from backend.app.services import consolidation_mapping  # a leaf of this module: imported here to keep it so

    rows = await workpaper_item_service.list_items(db, engagement_id, KIND)  # type: ignore[arg-type]
    found = basis_from_records({str(r["item_key"]): r["payload"] for r in rows
                                if r["item_key"] == APPROACH_FIELD or str(r["item_key"]).startswith(ENTITY_PREFIX)})
    if found is None:
        return None  # no approach: no mapping applies
    return {**found, "mapping": await consolidation_mapping.current(db, engagement_id)}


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


def default_share() -> Share:
    """100: the share while no approach is confirmed. (The share typed in Setup is deprecated and not read.)"""

    return Share(100.0, {"kind": "default", "field": APPROACH_FIELD})


def _unmapped(approach: str, why: str, candidates: list[dict[str, Any]]) -> Share:
    return Share(0.0, {"kind": "unmapped", "field": APPROACH_FIELD, "approach": approach, "unresolved": why,
                       "candidates": [{"entity_field": e["field_id"], "entity": e["name"]} for e in candidates[:50]]},
                 unmapped=True)


def resolve(basis: Mapping[str, Any] | None, facility_name: str | None, facility_id: str | None = None) -> Share:
    """One facility's share: its entity's under the confirmed approach, else 100 when no approach is confirmed. A
    reviewer's mapping of the facility to an entity (``basis["mapping"]``, by ``facility_id``) wins over the name."""

    if not basis:
        return default_share()
    approach = str(basis["approach"])
    entities = basis["entities"]
    mapped = (basis.get("mapping") or {}).get(facility_id) if facility_id else None
    chosen = next((e for e in entities if e["field_id"] == mapped), None) if mapped else None
    by = "reviewer" if chosen is not None else "name"
    if chosen is None:
        wanted = _same(facility_name)
        found = [e for e in entities if wanted and any(_same(f) == wanted for f in e["facilities"])]
        if not found:
            return _unmapped(approach, NOT_IN_ANY_ENTITY, entities)
        if len(found) > 1:
            return _unmapped(approach, IN_SEVERAL_ENTITIES, found)
        chosen = found[0]
    entity = chosen
    if approach == EQUITY:
        pct, field_ = _number(entity["equity_share_pct"]), "equity_share_pct"
        if pct is None:
            return _unmapped(approach, NO_EQUITY_SHARE, [entity])
    else:  # financial or operational control: the entity is in the boundary (100) or it is not (0)
        jv = _number(entity.get("financial_control")) if approach == FINANCIAL else None
        if jv is not None:  # Financial Control: the joint venture % the company discloses for the entity
            if not 0.0 <= jv <= 100.0:
                return _unmapped(approach, FINANCIAL_CONTROL_OUT_OF_RANGE, [entity])
            if entity.get("included") == "No" and jv > 0:  # out of scope yet a % above 0: a contradiction, never a guess
                return _unmapped(approach, OUTSIDE_BUT_PCT_DISCLOSED, [entity])
            pct, field_ = jv, "financial_control"
        else:
            included, field_ = entity["included"], "included"
            if included not in ("Yes", "No"):
                return _unmapped(approach, NOT_INCLUDED_CONFIRMED, [entity])
            pct = 100.0 if included == "Yes" else 0.0
    return Share(pct, {"kind": "methodology", "field": APPROACH_FIELD, "approach": approach, "entity": entity["name"],
                       "entity_field": entity["field_id"], "basis": field_, "matched_by": by}, excluded=pct == 0.0)
