"""Where a facility's consolidated share comes from (BE-11b; facility shares, PRO-20).

Claire (24 Dec, Methodology review row 6): the shares a facility can have follow the approach. Operational Control:
0 or 100%. Financial Control: 0, 100% or the joint venture's % (``settings.facilities[].jointVenturePct``, from the
company's documents or entered by the reviewer). Equity Share: any percentage. The rule lives in ``resolve`` and
``effective``. The share is applied at each facility and fuel calculation line; the category and scope totals add those
lines up.

Per facility, in this order:

1. **Approach.** Methodology review's accepted ``consolidation_approach``.
   * Operational Control, Financial Control: 100, unless the reviewer chose another share for the facility under this
     approach (``settings.facilities[].controlShare``, ``{approach, pct}``) and accepted the list with it. The Equity
     Share % (``sharePct``) is never read. No entity is needed.
   * Equity Share: the share entered on the facility's row (``settings.facilities[].sharePct``, 0 to 100). With none
     entered, the equity % of an entity row accepted earlier carries over (``carried_share``: the reviewer's mapping,
     else the one entity naming it; read time, nothing rewritten). A facility with neither is **unmapped**: never 0 or 100 silently. Its line has no share-adjusted figure, counts 0 in
     the totals, and an open item (``consolidated_share_unmapped``, reason ``facility_has_no_share``) says so until a
     reviewer enters the share.
   A facility at 0 is *outside the boundary*: its lines are kept, marked, and counted nowhere.
2. **Default.** Only when no approach is accepted at all: 100, labelled ``default`` (unchanged). The share typed in
   Setup (``settings.recalculation.consolidated_shares``, deprecated, still accepted on input) is not read.

No screen draws the entity rows and none can be accepted (PRO-4). Rows accepted before still feed the carry-over
above, the reviewer's facility-to-entity mapping (``consolidation_mapping``) first. Only an accepted approach counts;
an edited one waits for Accept.

The share list's Accept (``settings.facilityShares``, written only by the Accept route) records the shares a reviewer
accepted, under which approach, and the first accepted share of each facility under that approach. ``list_view`` reads
the page's labels from it: "Changed from" (the approach changed the share since the last Accept) and "Corrected from"
(a reviewer changed a share accepted earlier under the same approach). Under Equity Share the recalculation does not wait
for that Accept: an entered share counts as soon as it is saved. Nothing is rounded.
"""

from __future__ import annotations

import hashlib
import json
import math
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.services import workpaper_item_service
from backend.app.services.calculation_lines import facility_anchor_id
from backend.app.services.methodology_review import CONSOLIDATION_APPROACHES, upgrade_entity_value
from backend.app.services.reviewed_evidence import without_address

KIND = "methodology"
APPROACH_FIELD = "consolidation_approach"
ENTITY_PREFIX = "entity:"
EXCLUSION_FIELD = "exclusion:boundary"  # Methodology review's item that names the sites left out
ATTACHED = "methodology_consolidation"  # the key the engagement dict carries the basis under
ACCEPTED_KEY = "facilityShares"  # the settings key the share list's Accept writes (an action-owned setting)
EQUITY, FINANCIAL, OPERATIONAL = CONSOLIDATION_APPROACHES
CONTROL = (FINANCIAL, OPERATIONAL)

# Why a facility has no share under the accepted approach (the source then says ``unmapped`` and why).
NO_FACILITY_SHARE = "facility_has_no_share"


@dataclass(frozen=True)
class Share:
    """A facility's consolidated share and where it came from. ``excluded``: outside the consolidation boundary."""

    pct: float
    source: dict[str, Any]
    excluded: bool = False
    unmapped: bool = False  # Equity Share is accepted and this facility has no share entered: no share yet


def _confirmed(record: Mapping[str, Any] | None) -> Any | None:
    """The value of a record's decision when the reviewer accepted it, else None. An edited value waits for Accept and counts as nothing."""

    if not isinstance(record, Mapping) or record.get("removed"):
        return None
    decision = record.get("decision")
    if isinstance(decision, Mapping) and decision.get("status") == "accepted":
        return decision.get("value")
    return None


def share_pct(value: Any) -> float | None:
    """A share as entered on a facility row: a number from 0 to 100, else None (not entered)."""

    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value) if 0.0 <= value <= 100.0 else None


def allowed(approach: str | None, pct: float, jv: float | None = None) -> bool:
    """Whether a facility can have this share under the approach (``jv``: its joint venture %, if it is one)."""

    if approach == OPERATIONAL:
        return pct in (0.0, 100.0)
    if approach == FINANCIAL:
        return pct in (0.0, 100.0) or (jv is not None and pct == jv)
    return True


def joint_ventures(settings: Mapping[str, Any] | None) -> dict[str, float | None]:
    """``{facility id: its joint venture %, or None}`` for every named facility of the boundary list."""

    raw = (settings or {}).get("facilities") if isinstance(settings, Mapping) else None
    return {facility_anchor_id(f): share_pct(f.get("jointVenturePct"))
            for f in (raw if isinstance(raw, list) else []) if isinstance(f, dict) and f.get("name")}


def control_choices(approach: str | None, settings: Mapping[str, Any] | None) -> dict[str, float | None]:
    """``{facility id: the share chosen for it under this control approach, or None}`` for every named facility."""

    raw = (settings or {}).get("facilities") if isinstance(settings, Mapping) else None
    return {facility_anchor_id(f): share_pct(chosen.get("pct")) if isinstance(chosen := f.get("controlShare"), Mapping)
            and chosen.get("approach") == approach else None
            for f in (raw if isinstance(raw, list) else []) if isinstance(f, dict) and f.get("name")}


def control_shares(approach: str | None, settings: Mapping[str, Any] | None) -> dict[str, float]:
    """``{facility id: the share it counts at}`` under a control approach: 100, or the one chosen when the list was accepted
    with it under this approach."""

    stored = _stored((settings or {}).get(ACCEPTED_KEY) if isinstance(settings, Mapping) else None)
    accepted = stored["shares"] if stored is not None and stored["approach"] == approach else {}
    ventures = joint_ventures(settings)
    chosen = {k: effective(approach, v, ventures.get(k)) for k, v in control_choices(approach, settings).items()}
    return {k: v if v is not None and share_pct(accepted.get(k)) == v else 100.0 for k, v in chosen.items()}


def facility_shares(settings: Mapping[str, Any] | None) -> dict[str, float | None]:
    """``{facility id: the share entered on its row, or None}`` for every named facility of the boundary list."""

    raw = (settings or {}).get("facilities") if isinstance(settings, Mapping) else None
    return {facility_anchor_id(f): share_pct(f.get("sharePct"))
            for f in (raw if isinstance(raw, list) else []) if isinstance(f, dict) and f.get("name")}


def basis_from_records(records: Mapping[str, Mapping[str, Any]]) -> dict[str, Any] | None:
    """The accepted approach (and the entity rows accepted before PRO-4, for the carry-over and the mapping route), or None when no approach has been accepted (then every share is 100)."""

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


async def accepted_approach(db: AsyncSession, engagement_id: uuid.UUID | str) -> str | None:
    """The accepted organizational boundary approach, else None (PRO-125: the header and Sustentra's AI read this)."""

    rows = await workpaper_item_service.get_items(db, engagement_id, KIND, [APPROACH_FIELD])  # type: ignore[arg-type]
    found = basis_from_records({str(r["item_key"]): r["payload"] for r in rows})
    return found["approach"] if found else None


async def load_basis(db: AsyncSession, engagement_id: uuid.UUID | str,
                     settings: Mapping[str, Any] | None = None) -> dict[str, Any] | None:
    from backend.app.services import consolidation_mapping  # a leaf of this module: imported here to keep it so

    rows = await workpaper_item_service.list_items(db, engagement_id, KIND)  # type: ignore[arg-type]
    found = basis_from_records({str(r["item_key"]): r["payload"] for r in rows
                                if r["item_key"] == APPROACH_FIELD or str(r["item_key"]).startswith(ENTITY_PREFIX)})
    if found is None:
        return None  # no approach: every share is 100
    facilities = (settings or {}).get("facilities") or []
    return {**found, "facility_shares": facility_shares(settings), "control_shares": control_shares(found["approach"], settings),
            "facility_names": _plain_names(facilities),
            "mapping": await consolidation_mapping.current(db, engagement_id)}


async def attach_basis(db: AsyncSession, engagement: dict[str, Any]) -> dict[str, Any]:
    """The engagement with the consolidation basis the recalculation reads (every caller of the recalculation attaches
    it, as it does the GWP choice): the accepted approach and each facility's entered share."""

    return {**engagement, ATTACHED: await load_basis(db, engagement["id"], engagement.get("settings"))}


def default_share() -> Share:
    """100: the share while no approach is accepted. (The share typed in Setup is deprecated and not read.)"""

    return Share(100.0, {"kind": "default", "field": APPROACH_FIELD})


def left_out() -> Share:
    """A site the accepted facility list left out: outside the boundary, under any approach or none."""

    return Share(0.0, {"kind": "excluded_site", "field": EXCLUSION_FIELD}, excluded=True)


def resolve(basis: Mapping[str, Any] | None, facility_name: str | None, facility_id: str | None = None) -> Share:
    """One facility's share under the accepted approach: under either control approach the one chosen and accepted for it
    (``control_shares``), else 100; under Equity Share the share entered (none entered: unmapped); 100 when no
    approach is accepted."""

    if not basis:
        return default_share()
    approach = str(basis["approach"])
    source: dict[str, Any] = {"kind": "methodology", "field": APPROACH_FIELD, "approach": approach,
                              "facility": facility_name}
    if approach in CONTROL:
        counted = float((basis.get("control_shares") or {}).get(facility_id, 100.0))
        return Share(counted, {**source, "basis": "control" if counted == 100.0 else "facility_share"},
                     excluded=counted == 0.0)
    pct = (basis.get("facility_shares") or {}).get(facility_id) if facility_id else None
    if pct is None:  # read-time carry-over for engagements saved before PRO-20: the facility's entity's equity %
        pct = carried_share(basis, facility_name, facility_id)
    if pct is None:
        return Share(0.0, {"kind": "unmapped", "field": APPROACH_FIELD, "approach": approach,
                           "unresolved": NO_FACILITY_SHARE, "candidates": []}, unmapped=True)
    return Share(float(pct), {**source, "basis": "facility_share"}, excluded=pct == 0.0)


def _same(name: Any) -> str:
    return " ".join(str(name or "").split()).casefold()


def _plain_names(facilities: Any) -> list[str]:
    """Each facility's name without its own address in brackets, so two of one name read as one name. Any other
    bracket ("Warehouse (Annex)") is part of the name."""

    return [without_address(f.get("name"), f.get("address")) for f in facilities or []
            if isinstance(f, dict) and f.get("name")]


def carried_share(basis: Mapping[str, Any] | None, facility_name: str | None,
                  facility_id: str | None) -> float | None:
    """PRO-20 carry-over (read time, nothing rewritten): a facility with no share entered on its row takes the equity %
    of the accepted entity it was tied to before, the reviewer's mapping first (``basis["mapping"]``), else the one
    entity whose facility list names it (case and spacing aside). None when neither gives a 0 to 100 equity %. A name
    that is more than once in ``basis["facility_names"]`` (``_plain_names``) picks none of them."""

    entities = (basis or {}).get("entities") or []
    mapped = ((basis or {}).get("mapping") or {}).get(facility_id) if facility_id else None
    found = [e for e in entities if e.get("field_id") == mapped] if mapped else []
    if not found:
        wanted = _same(facility_name)
        names = [_same(n) for n in (basis or {}).get("facility_names") or []]
        if names.count(wanted) > 1:
            return None
        found = [e for e in entities if wanted and any(_same(f) == wanted for f in e.get("facilities") or [])]
    return share_pct(found[0].get("equity_share_pct")) if len(found) == 1 else None


# --- the share list on Methodology review: its labels and its one Accept -------------------------------------------
def _entered(approach: str | None, settings: Mapping[str, Any] | None,
             basis: Mapping[str, Any] | None) -> dict[str, float | None]:
    """Each facility's share as entered under this approach: under a control approach the one chosen for it, under Equity
    Share its row's, or the carried-over entity equity % when none is entered."""

    if approach in CONTROL:
        return control_choices(approach, settings)
    carried = carried_shares(approach, (settings or {}).get("facilities"), basis)
    return {k: v if v is not None else carried.get(k) for k, v in facility_shares(settings).items()}


def carried_shares(approach: str | None, facilities: Any, basis: Mapping[str, Any] | None) -> dict[str, float]:
    """``{facility id: %}`` each of these facilities counts at while it has no share entered: the carried-over share,
    under Equity Share only."""

    if approach != EQUITY:
        return {}
    named = {facility_anchor_id(f): f.get("name") for f in facilities or [] if isinstance(f, dict) and f.get("name")}
    known = {**(basis or {}), "facility_names": _plain_names(facilities)}
    found = {k: carried_share(known, name, k) for k, name in named.items()}
    return {k: v for k, v in found.items() if v is not None}


def effective(approach: str | None, entered: float | None, jv: float | None = None) -> float | None:
    """The share a facility has with this one entered, as the list shows it and its Accept records it (None: Equity Share
    with none entered). Under a control approach a share the approach does not allow is not read: 100."""

    if approach is None:
        return 100.0
    if approach in CONTROL:
        return entered if entered is not None and allowed(approach, entered, jv) else 100.0
    return entered


def _stored(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping) or raw.get("approach") not in CONSOLIDATION_APPROACHES:
        return None
    shares, original = raw.get("shares"), raw.get("original")
    return {**raw, "shares": dict(shares) if isinstance(shares, Mapping) else {},
            "original": dict(original) if isinstance(original, Mapping) else {}}


def list_view(approach: str | None, settings: Mapping[str, Any] | None,
              basis: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """The Organizational boundary box's share column: one row per facility, and the list's state.

    ``changed_from_pct``: the approach changed since the last Accept and moved this share (before any Accept the shares
    in force were the default 100). ``corrected_from_pct``: under the approach of the last Accept, a reviewer changed a
    share from the first value accepted for it. ``state``: ``no_approach``, ``pending`` (Accept shown) or ``accepted``.
    """

    stored = _stored((settings or {}).get(ACCEPTED_KEY) if isinstance(settings, Mapping) else None)
    same = stored is not None and stored["approach"] == approach
    rows: list[dict[str, Any]] = []
    ventures = joint_ventures(settings)
    counted: Mapping[str, float | None] = control_shares(approach, settings) if approach in CONTROL else {}
    chosen: dict[str, float | None] = {}
    for facility_id, entered in _entered(approach, settings, basis).items():
        pct = effective(approach, entered, ventures.get(facility_id))
        chosen[facility_id] = pct
        row: dict[str, Any] = {"facility_id": facility_id, "share_pct": counted.get(facility_id, pct),
                               "entered_pct": entered,  # entered, chosen (it waits for Accept while it differs) or carried
                               "changed_from_pct": None, "corrected_from_pct": None}
        if approach is not None and not same:
            before = share_pct(stored["shares"].get(facility_id)) if stored and facility_id in stored["shares"] else (
                None if stored else 100.0)
            if before is not None and pct is not None and pct != before:  # an empty share shows no "Changed from"
                row["changed_from_pct"] = before
        if same and stored is not None:
            original = share_pct(stored["original"].get(facility_id))
            if original is not None and pct != original:
                row["corrected_from_pct"] = original
        rows.append(row)
    if approach is None:
        state = "no_approach"
    elif same and stored is not None and {k: share_pct(v) for k, v in stored["shares"].items()} == chosen and (
            stored.get("listed") in (None, _listed(settings))):  # none on an Accept from before it was recorded
        state = "accepted"
    else:
        state = "pending"
    return {"approach": approach, "state": state, "rows": rows,
            "emptied": state == "pending" and not rows and bool(stored and stored["shares"]),
            "accepted_by": stored.get("by") if state == "accepted" and stored else None,
            "accepted_at": stored.get("at") if state == "accepted" and stored else None,
            # who, by name, for the page (PRO-172); an Accept recorded before names were kept sends neither key
            **({"accepted_by_name": stored["by_name"], "accepted_by_login": stored.get("by_login")}
               if state == "accepted" and stored and stored.get("by_name") else {})}


def _listed(settings: Mapping[str, Any] | None) -> dict[str, str]:
    """What the list's Accept covers of each facility besides its share, as a fingerprint: any edit of it clears the
    Accept. Facilities added and removed show in the shares."""

    fields = ("name", "address", "gridRegion", "accountNumbers", "meterNumbers")
    return {facility_anchor_id(f): hashlib.sha256(json.dumps([f.get(k) or None for k in fields]).encode()).hexdigest()[:12]
            for f in (settings or {}).get("facilities") or [] if isinstance(f, dict) and f.get("name")}


class AcceptRefused(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


def accept_record(approach: str | None, settings: Mapping[str, Any] | None, by: str, at: str,
                  basis: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """What the list's one Accept stores. Refused with no approach accepted, with no facility, or under Equity Share
    while a facility has no share entered."""

    if approach is None:
        raise AcceptRefused("no_approach_confirmed", "Accept the organizational boundary approach first.")
    names = {facility_anchor_id(f): str(f.get("name")) for f in (settings or {}).get("facilities") or []
             if isinstance(f, dict) and f.get("name")}
    ventures = joint_ventures(settings)
    shares = {k: effective(approach, v, ventures.get(k)) for k, v in _entered(approach, settings, basis).items()}
    if not shares:
        raise AcceptRefused("no_facilities", "Add a facility to the organizational boundary first.")
    missing = [names[k] for k, v in shares.items() if v is None]
    if missing:
        raise AcceptRefused("facility_share_missing",
                            f"Enter a share for every facility before accepting: {', '.join(missing[:10])}.")
    stored = _stored((settings or {}).get(ACCEPTED_KEY))
    kept = stored["original"] if stored is not None and stored["approach"] == approach else {}
    original = {k: share_pct(kept.get(k)) if share_pct(kept.get(k)) is not None else v for k, v in shares.items()}
    return {"approach": approach, "shares": shares, "original": original, "listed": _listed(settings), "by": by,
            "at": at}
