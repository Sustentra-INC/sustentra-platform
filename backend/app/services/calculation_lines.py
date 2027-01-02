"""Calculation lines: the unit the Evidence page files documents into and Verification calculates.

A line is one row of the Evidence tree's last level: Scope > Category > fuel or energy type
(level 2) > one facility (one vehicle group for mobile, the company for contractual
instruments), or whatever group the company's documents show it calculates by (PRO-97, ``line_plan``).
Its key comes from ``line_key`` and nowhere else.

Pure functions, no I/O: the caller passes in reviewed records, Setup facilities, the
engagement's settings and the reference tables. Placement reuses the recalculation
service's own fuel mapping, facility matching and vehicle groups, so a record lands on the
line the recalculation will count it in.

Where a document is filed
    default placement   ``place_record`` (one per record), then ``document_slots``
    reviewer's moves    ``apply_placements`` over the document's workpaper item payload
                        ``placements: [{"from": <key or block>, "to": <key or block>}]``
    anything unknown    ``resolve_target`` sends it to "Unassigned supporting evidence"
"""

from __future__ import annotations

import hashlib
import re
from functools import lru_cache
import unicodedata
import uuid
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field, replace
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from backend.app.domain import fuel_units
from backend.app.domain.refrigerants import read_refrigerant
from backend.app.reference.emission_factor_loader import EmissionFactorReference
from backend.app.services import emissions_calculator as calc
from backend.app.services import facility_identifiers
from backend.app.services.facility_tables import key_of
from backend.app.services.reviewed_evidence import (
    ELECTRICITY,
    MOBILE,
    NOT_FOR_PLACEMENT,
    REFRIGERANT,
    REVIEWED,
    STATIONARY,
    THERMAL,
    FacilityPlacement,
    ReviewedRecord,
    place_on_facility,
    resolve_fuel_name,
    to_date,
    to_number,
)
from backend.app.services.refrigerant_extractor import DISPOSAL, service_type_of
from backend.app.services.thermal_extractor import thermal_kind

if TYPE_CHECKING:  # ``line_plan`` imports this module
    from backend.app.services.line_plan import LinePlan, PlannedLine

# --- fixed levels (Global Constraint 4) ---------------------------------------------------
BLOCK_SUMMARY = "block:summary"  # Block 1: Summary documents and workbook
BLOCK_UNASSIGNED = "block:unassigned"  # Block 2: Unassigned documents
SUPPORTING_UNASSIGNED = "supporting:unassigned"  # Block 3: Unassigned supporting evidence
CLIENT_UPLOADS = "supporting:client_uploads"  # BE-8: "Uploaded by client" (Supporting documents), like a General folder
CLIENT_UPLOADS_LABEL = "Uploaded by client"
ALL_PLACES = "*"  # a move's ``from`` that means every place the document is in (see ``apply_placements``)

SCOPES: tuple[tuple[str, str], ...] = (("s1", "Scope 1"), ("s2", "Scope 2"), ("biogenic", "Biogenic"))
CATEGORIES: tuple[tuple[str, str, str], ...] = (  # (key, label, scope)
    ("stationary", "Stationary combustion", "s1"),
    ("mobile", "Mobile combustion", "s1"),
    ("fugitive", "Fugitive emissions", "s1"),
    ("process", "Process emissions", "s1"),
    ("purchased_energy", "Purchased energy", "s2"),
    ("contractual", "Contractual instruments", "s2"),
    ("biogenic", "Biogenic CO₂", "biogenic"),
)
# The Unassigned folder of each emission category (no specific fuel or gas; keys keep ":general", saved placements use
# them): a fixed place under the category, listed last, shown on the page only while it holds documents. A document filed there is a supporting document like any other (its values are reviewed), but it is not a
# calculation line: nothing in it feeds a calculation until it is moved onto a line. A value counts only when its document
# is on a line, so a document moved from a line into it stops counting in its category until it is moved back. The
# recalculation says so (an open item naming the folder and the documents) and reports its records under ``unplaced``
# ("moved_to_another_place"): nothing is dropped without a trace.
GENERAL_LABEL = "Unassigned"
RESERVED_NAMES = ("general", "unassigned")  # no new fuel or line may take these (``is_reserved_name``)
GENERAL_SUFFIX = ":general"


def general_target(category: str) -> str:
    return f"{category}{GENERAL_SUFFIX}"


GENERAL_TARGETS = frozenset(general_target(key) for key, _, _ in CATEGORIES)
FIXED_TARGETS = frozenset({BLOCK_SUMMARY, BLOCK_UNASSIGNED, SUPPORTING_UNASSIGNED, CLIENT_UPLOADS}) | GENERAL_TARGETS
CATEGORY_LABEL = {key: label for key, label, _ in CATEGORIES}
CATEGORY_SCOPE = {key: scope for key, _, scope in CATEGORIES}
ANCHOR_KINDS = ("facility", "company", "vehicle_group", "country", "entity", "grid_region", "custom")
# The prefix of a named group's anchor id (``named_anchor_id``). A vehicle group the documents name is ``vgrp-``,
# which no Setup vehicle group's id can be (``GROUP_ID``).
ANCHOR_PREFIX = {"country": "country", "entity": "entity", "grid_region": "grid", "vehicle_group": "vgrp",
                 "custom": "custom"}
USER_PREFIX = "own"  # a line a reviewer names: never a key the plan's lines can take
RETIRED_KEYS = "retiredLineKeys"  # settings: the keys of deleted named lines, never given out again
COMPANY_ANCHOR = "company"
COMPANY_LABEL = "Company-wide"
MAX_EVIDENCE_LINES = 200
MAX_LABEL = 120
LINE_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:._\-]{0,199}$")  # the workpaper-item key rule

# Documents the client prepared for its own inventory (Block 1), by canonical type. The
# frontend's CLIENT_PREPARED_TYPES are these types' display names: one list, here.
SUMMARY_TYPES: dict[str, str] = {
    "CT-GHG-WORKBOOK": "Inventory workbook",
    "CT-GHG-ORGBOUND": "Organizational boundary statement",
    "CT-S1-METHODDOC": "Inventory methodology statement",
    "CT-GHG-FACSRCLIST": "Facility list",
    "CT-S1-EFREF": "Emission factor source list",
    "CT-GHG-BASEYEAR": "Prior-year inventory or report",
}
# Display names of the source-evidence types that have a default line.
LINE_TYPE_NAMES: dict[str, str] = {
    STATIONARY: "Stationary fuel consumption record",
    MOBILE: "Mobile fuel consumption record",
    REFRIGERANT: "Refrigerant service record",
    ELECTRICITY: "Purchased electricity record",
    THERMAL: "Purchased steam, heat or cooling record",
}
THERMAL_LEVEL2 = {"steam": ("steam", "Steam"), "hot_water": ("heating", "Heating"), "chilled_water": ("cooling", "Cooling")}


def line_type_id(line: CalculationLine) -> str | None:
    """The document type whose records a line holds, so a document of another type moved onto it is
    read again as this one; None when no extractor feeds that line (process, contractual)."""

    if line.category in ("stationary", "biogenic"):
        return MOBILE if line.family == "mobile" else STATIONARY
    return {"mobile": MOBILE, "fugitive": REFRIGERANT,
            "purchased_energy": ELECTRICITY if line.level2 == "electricity" else THERMAL}.get(line.category)


def reread_pending(decision: dict[str, Any] | None, canonical_type_id: str | None) -> dict[str, Any] | None:
    """The re-read a move asked for that has not produced its values yet: the decision's ``rereadPending``
    (``canonical_type_id``, ``type_name``, ``requested_at``, ``error``), while the document's latest extraction
    is still not of that type. Once a read of that type is stored it no longer applies. A failed read keeps
    it (``error`` is the reason), so the document stays out of the calculation until it is read or moved."""

    pending = (decision or {}).get("rereadPending")
    if not isinstance(pending, dict) or not isinstance(pending.get("canonical_type_id"), str):
        return None
    return None if pending["canonical_type_id"] == canonical_type_id else pending


def type_name(canonical_type_id: str | None) -> str | None:
    """Display name for a canonical type id (the id itself when it has no friendlier name)."""

    if not canonical_type_id:
        return None
    return SUMMARY_TYPES.get(canonical_type_id) or LINE_TYPE_NAMES.get(canonical_type_id) or canonical_type_id


# --- keys ---------------------------------------------------------------------------------
def slug(text: Any) -> str:
    """Lowercase ``[a-z0-9-]``, at most 60 characters; "none" for text with nothing usable."""

    return _slug_str(str(text or ""))


_KEPT = frozenset("abcdefghijklmnopqrstuvwxyz0123456789-.,_")
_MINUS = re.compile(r"(?:^|[\s(])-[0-9]")


@lru_cache(maxsize=32768)
def _slug_str(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60].strip("-") or "none"


def named_anchor_id(kind: str, name: str) -> str:
    """The anchor id of a named group (``grid-camx``), fixed when the line is made. A short hash of the name is added
    when the slug does not hold the whole of it (cut, or a character other than a space, hyphen, dot, comma or
    underscore dropped, or a minus sign), so two printed names never share a key; names that differ only in case, spacing or those
    marks may share one."""

    return _named(ANCHOR_PREFIX[kind], name)


def _named(prefix: str, name: str) -> str:
    name = unicodedata.normalize("NFC", name)
    short, lower = slug(name), name.lower()
    body = re.sub(r"[^a-z0-9]+", "-", lower).strip("-")
    whole = bool(body) and len(body) <= 60 and all(c.isspace() or c in _KEPT for c in lower) \
        and not _MINUS.search(lower)  # "Region -1": that hyphen is a sign, so dropping it loses something
    if whole and len(prefix) + 1 + len(short) <= 60:
        return f"{prefix}-{short}"
    same = " ".join(name.casefold().split())
    return slug(f"{prefix}-{hashlib.sha256(same.encode('utf-8', 'surrogatepass')).hexdigest()[:8]}-{short}")


def user_anchor_id(label: str, number: int = 1) -> str:
    """The anchor id of a line a reviewer names; ``number`` 2 and up when the key of the plain one is taken."""

    base = _named(USER_PREFIX, label)
    if number < 2:
        return base
    suffix = f"-{number}"
    return base[:60 - len(suffix)].rstrip("-") + suffix


def _is_user_anchor(anchor: str, label: str) -> bool:
    numbered = re.search(r"-([1-9][0-9]{0,5})$", anchor)
    return anchor == user_anchor_id(label) or (numbered is not None and anchor == user_anchor_id(label, int(numbered[1])))


def retired_keys(settings: Any) -> list[str]:
    raw = settings.get(RETIRED_KEYS) if isinstance(settings, dict) else None
    return [key for key in raw if isinstance(key, str)] if isinstance(raw, list) else []


def line_key(scope: str, category: str, level2: str, anchor_kind: str, anchor_id: str) -> str:
    """``<scope>:<category>:<level2-slug>:<anchor-slug>``, e.g. ``s1:stationary:natural-gas:fac-kc01``.
    The company anchor is always ``company``. The only place a line key is built."""

    anchor = COMPANY_ANCHOR if anchor_kind == "company" else slug(anchor_id)
    return f"{scope}:{category}:{slug(level2)}:{anchor}"


def fuel_of_key(key: str) -> str | None:
    """The fuel (Level 2) a line key names: "natural-gas" in "s1:stationary:natural-gas:fac-kc01"."""

    parts = key.split(":")
    return parts[2] if len(parts) > 3 else None


def is_steam_key(key: str) -> bool:
    """Whether a line key is of purchased steam, whose calculation also reads the district energy units."""

    return key.split(":")[1:3] == ["purchased_energy", "steam"]


# --- the line -----------------------------------------------------------------------------
@dataclass(frozen=True)
class CalculationLine:
    key: str
    scope: str
    category: str
    level2: str
    level2_label: str
    anchor_kind: str
    anchor_id: str
    label: str
    facility_id: str | None
    created_by_user: bool
    created_by: str | None = None  # the user id the server stamped on a reviewer's line (None on system lines)
    created_at: str | None = None  # when, ISO 8601 UTC

    @property
    def family(self) -> str | None:
        """The calculation this line feeds: "stationary", "mobile", "electricity", "fugitive" or "steam"; None for a
        line no calculation reads (process, heating and the like). Same rule as the recalculation."""

        if self.category == "fugitive":
            return "fugitive"
        if self.category == "purchased_energy":
            return {"electricity": "electricity", "steam": "steam"}.get(self.level2)
        if self.category == "mobile" or self.anchor_kind == "vehicle_group":
            return "mobile"
        if self.category == "biogenic" and self.anchor_kind == "company":
            return "mobile"  # biomass burned on site is listed per facility: the company-wide one is vehicle biofuel
        if self.category in ("stationary", "biogenic"):
            return "stationary"
        return None

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "family": self.family}


def record_family(canonical_type_id: str | None) -> str | None:
    """The calculation a record's value belongs to, from its document type; None when none reads it."""

    return {STATIONARY: "stationary", MOBILE: "mobile", ELECTRICITY: "electricity",
            REFRIGERANT: "fugitive"}.get(canonical_type_id or "")


def make_line(category: str, level2: str, level2_label: str, anchor_kind: str, anchor_id: str, label: str,
              *, created_by_user: bool, created_by: str | None = None,
              created_at: str | None = None) -> CalculationLine:
    scope = CATEGORY_SCOPE[category]
    return CalculationLine(
        key=line_key(scope, category, level2, anchor_kind, anchor_id), scope=scope, category=category,
        level2=slug(level2), level2_label=level2_label, anchor_kind=anchor_kind,
        anchor_id=COMPANY_ANCHOR if anchor_kind == "company" else anchor_id, label=label,
        facility_id=anchor_id if anchor_kind == "facility" else None, created_by_user=created_by_user,
        created_by=created_by, created_at=created_at)


def facility_anchor_id(facility: dict[str, Any]) -> str:
    return str(facility.get("facilityId") or f"name-{slug(facility.get('name'))}")


def planned_facility_anchor(facility: dict[str, Any]) -> str:
    """A facility's anchor in the plan: its id as a key holds it. A facility with no id and no Latin letter in its
    name gets a hash of the name, so two of them never share one (the default lines' keys stay as they are)."""

    name = unicodedata.normalize("NFC", str(facility.get("name") or ""))
    if not facility.get("facilityId") and not re.search(r"[a-z]", name.lower()):
        same = " ".join(name.casefold().split())
        return f"name-{hashlib.sha256(same.encode('utf-8', 'surrogatepass')).hexdigest()[:8]}"
    return slug(facility_anchor_id(facility))


def vehicle_group_label(group: dict[str, Any]) -> str:
    return str(group.get("label") or f"{group.get('vehicle_type')} ({group.get('factor_fuel_type')})")


# A vehicle group's id, which is also its line anchor. A new id is ``vgid-`` and 12 hex digits: the old anchors
# (``vg-<slug>``) always have a hyphen right after "vg", so a new id can never equal one of them, and it is its own
# slug, so the line key keeps it as it is. Groups migrated from the old anchors keep those as their ids.
GROUP_ID = re.compile(r"^vg(?:id)?-[a-z0-9](?:[a-z0-9-]{0,66}[a-z0-9])?$")


def new_group_id(taken: set[str]) -> str:
    """A fresh, opaque id for a vehicle group (``vgid-`` and 12 hex digits), unlike every id in ``taken``."""

    while True:
        candidate = f"vgid-{uuid.uuid4().hex[:12]}"
        if candidate not in taken:
            return candidate


def legacy_group_anchors(groups: list[dict[str, Any]]) -> list[str]:
    """The anchor a group had before groups carried an id: ``vg-<label slug>``, numbered by order among
    the groups whose labels give the same slug. Kept for groups with no ``group_id`` (older data, a demo)
    and by the migration that gave existing groups their ids (so no key, line or placement changed)."""

    seen: dict[str, int] = {}
    out: list[str] = []
    for group in groups:
        base = f"vg-{slug(vehicle_group_label(group))}"
        seen[base] = seen.get(base, 0) + 1
        out.append(base if seen[base] == 1 else f"{base}-{seen[base]}")
    return out


def vehicle_group_anchors(groups: list[dict[str, Any]]) -> list[tuple[str, dict[str, Any]]]:
    """(anchor id, group) for each vehicle group in settings: the group's own ``group_id``, which the
    server gave it when it was created and keeps through renames, removals and reordering. A group with no
    ``group_id`` (data from before ids) takes its legacy anchor, moved on if an id already uses it."""

    taken = {str(g["group_id"]) for g in groups if isinstance(g.get("group_id"), str) and GROUP_ID.match(g["group_id"])}
    legacy = legacy_group_anchors(groups)
    out: list[tuple[str, dict[str, Any]]] = []
    for group, old in zip(groups, legacy, strict=True):
        own = group.get("group_id")
        if isinstance(own, str) and GROUP_ID.match(own):
            out.append((own, group))
            continue
        anchor, n = old, 1
        while anchor in taken:
            n += 1
            anchor = f"{old}-x{n}"
        taken.add(anchor)
        out.append((anchor, group))
    return out


def assign_group_ids(groups: list[dict[str, Any]], stored: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """The vehicle groups of a save, each with a ``group_id`` the server chose or kept.

    A group keeps the id it already has when that id belongs to one of the engagement's stored groups
    (so a rename, a reorder or a removal of another group changes nothing). A group that sends no id is
    matched to a stored group that is the same in every field first, then (a changed name, or changed figures)
    to the one stored group that differs only there, and otherwise is new; a match is never made when another
    group of the save is as good a match, so a rename plus a reorder cannot swap ids. A group that sends an id the
    engagement never had is new too, whatever the id says. A new group gets a fresh id, never the id of
    a group that was removed.
    """

    stored = [g for g in stored or [] if isinstance(g, dict)]
    stored_anchors = vehicle_group_anchors(stored)  # a group saved before ids is known by its legacy anchor
    known = {anchor for anchor, _ in stored_anchors}
    used: set[str] = set()
    out: list[dict[str, Any]] = []
    waiting: list[int] = []  # groups that sent no id: matched below (a group that sent an unknown id is new)
    for group in groups:
        given = group.get("group_id")
        if isinstance(given, str) and given in known and given not in used:
            used.add(given)
            out.append(dict(group))
        else:
            out.append({k: v for k, v in group.items() if k != "group_id"})
            if "group_id" not in group:
                waiting.append(len(out) - 1)

    def free() -> list[tuple[str, dict[str, Any]]]:
        return [(a, g) for a, g in stored_anchors if a not in used]

    def body(g: dict[str, Any], *drop: str) -> dict[str, Any]:
        return {k: v for k, v in g.items() if k not in ("group_id", *drop)}

    def claim(i: int, anchor: str) -> None:
        used.add(anchor)
        out[i]["group_id"] = anchor
        waiting.remove(i)

    # 1. a group the client sent back unchanged: the same in every field. Equal groups take their ids in order.
    for i in list(waiting):
        match = next((a for a, g in free() if body(g) == body(out[i])), None)
        if match is not None:
            claim(i, match)
    # 2. a group whose name changed: the same in every other field as exactly one stored group, and no other group
    #    of this save has that stored group's name now (a rename plus a reorder must not hand one group the id of the
    #    group whose name it took).
    refused: set[int] = set()  # turned down in step 2 because another group of the save has the stored group's name
    for i in list(waiting):
        same = [(a, g) for a, g in free() if body(g, "label") == body(out[i], "label")]
        rivals = [j for j in waiting if body(out[j], "label") == body(out[i], "label")]
        if len(same) == 1 and rivals == [i]:
            anchor, stored_group = same[0]
            if any(j != i and out[j].get("label") == stored_group.get("label") for j in range(len(out))):
                refused.add(i)
            else:
                claim(i, anchor)
    # 3. a group whose figures changed (distance, model year): the same fuel, vehicle type, fuel type and name as
    #    exactly one stored group
    key = ("fuel", "vehicle_type", "factor_fuel_type", "on_road", "label")
    #    Not for a group step 2 refused, and not when the group's figures are another unmatched stored group's: two
    #    groups that swapped names would otherwise trade ids, and their documents would land on each other's lines.
    for i in list(waiting):
        same = [(a, g) for a, g in free() if all(g.get(k) == out[i].get(k) for k in key)]
        rivals = [j for j in waiting if all(out[j].get(k) == out[i].get(k) for k in key)]
        figures_of_another = any(body(g, "label") == body(out[i], "label") and a not in {x for x, _ in same}
                                 for a, g in free())
        if len(same) == 1 and rivals == [i] and i not in refused and not figures_of_another:
            claim(i, same[0][0])
    taken = known | used
    for group in out:
        if "group_id" not in group:
            group["group_id"] = new_group_id(taken)
            taken.add(group["group_id"])
    return out


# --- user-created lines: settings["evidenceLines"] ------------------------------------------
_LINE_FIELDS = {"key", "scope", "category", "level2", "level2_label", "anchor_kind", "anchor_id", "label",
                "created_by", "created_at"}
# Stamped by the server (``stamp_new_lines``); whatever a client sends for them is replaced, never trusted.
_STAMP_FIELDS = ("created_by", "created_at")


def _normalize_entry(entry: Any) -> dict[str, Any]:
    """One evidenceLines entry checked and completed; ValueError (a message for the user) otherwise."""

    if not isinstance(entry, dict) or set(entry) - _LINE_FIELDS:
        raise ValueError(f"each line takes only: {', '.join(sorted(_LINE_FIELDS))}")
    for name in ("category", "level2_label", "anchor_kind", "label"):
        if not isinstance(entry.get(name), str) or not entry[name].strip():
            raise ValueError(f"each line needs {name}")
    category, kind = entry["category"], entry["anchor_kind"]
    if category not in CATEGORY_SCOPE:
        raise ValueError(f"category must be one of: {', '.join(CATEGORY_SCOPE)}")
    scope = entry.get("scope", CATEGORY_SCOPE[category])
    if scope != CATEGORY_SCOPE[category]:
        raise ValueError(f"{category} belongs to scope {CATEGORY_SCOPE[category]}")
    if kind not in ANCHOR_KINDS:
        raise ValueError(f"anchor_kind must be one of: {', '.join(ANCHOR_KINDS)}")
    if len(entry["label"]) > MAX_LABEL or len(entry["level2_label"]) > MAX_LABEL:
        raise ValueError(f"labels must be at most {MAX_LABEL} characters")
    if any("\x00" in str(entry.get(name) or "") for name in ("label", "level2_label", "level2", "anchor_id")):
        raise ValueError("A name can't hold a null character.")
    anchor_id = entry.get("anchor_id") or (COMPANY_ANCHOR if kind == "company" else None)
    if anchor_id is None and kind == "custom":
        anchor_id = user_anchor_id(entry["label"].strip())
    if not isinstance(anchor_id, str) or not anchor_id.strip():
        raise ValueError("each facility or vehicle group line needs anchor_id")
    level2 = entry.get("level2") or slug(entry["level2_label"])
    if not isinstance(level2, str) or not level2.strip():
        raise ValueError("each line needs level2")
    key = line_key(scope, category, level2, kind, anchor_id)
    if entry.get("key") not in (None, key):
        raise ValueError(f"key must be {key}")
    normal = {"key": key, "scope": scope, "category": category, "level2": slug(level2),
              "level2_label": entry["level2_label"].strip(), "anchor_kind": kind,
              "anchor_id": COMPANY_ANCHOR if kind == "company" else anchor_id.strip(),
              "label": COMPANY_LABEL if kind == "company" else entry["label"].strip()}
    for name in _STAMP_FIELDS:
        if isinstance(entry.get(name), str) and entry[name]:
            normal[name] = entry[name][:64]
    return normal


def normalize_line(entry: Any) -> dict[str, Any]:
    """One line entry checked and completed (``normalize_evidence_lines`` for a single line)."""

    return _normalize_entry(entry)


def normalize_evidence_lines(value: Any) -> list[dict[str, Any]]:
    """settings["evidenceLines"] checked and completed; ValueError (a message for the user) otherwise.

    ``key`` may be left out and ``level2`` may be left out (it is then the slug of
    ``level2_label``): the server fills them in, so no client builds a key. A key that is
    given must equal ``line_key`` of the line's parts.
    """

    if not isinstance(value, list) or len(value) > MAX_EVIDENCE_LINES:
        raise ValueError(f"evidenceLines must be a list of at most {MAX_EVIDENCE_LINES} lines")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in value:
        normal = _normalize_entry(entry)
        if normal["key"] in seen:
            raise ValueError(f"line {normal['key']} is listed twice")
        seen.add(normal["key"])
        out.append(normal)
    return out


def stamp_new_lines(lines: list[dict[str, Any]], stored: Any, *, user_id: str, now: str) -> list[dict[str, Any]]:
    """Who made each line, and when: set by the server, once. A line whose key is already stored keeps
    exactly what is stored (a rename or a re-save never changes it); a new key gets ``user_id`` and
    ``now``. Whatever the client sent for ``created_by`` and ``created_at`` is dropped first."""

    kept: dict[str, dict[str, Any]] = {}
    for entry in stored if isinstance(stored, list) else []:
        if isinstance(entry, dict) and isinstance(entry.get("key"), str):
            kept.setdefault(entry["key"], {n: entry[n] for n in _STAMP_FIELDS if isinstance(entry.get(n), str)})
    out: list[dict[str, Any]] = []
    for line in lines:
        clean = {k: v for k, v in line.items() if k not in _STAMP_FIELDS}
        stamp = kept[line["key"]] if line["key"] in kept else {"created_by": user_id, "created_at": now}
        out.append({**clean, **stamp})
    return out


def check_new_lines(lines: list[dict[str, Any]], *, stored_keys: set[str], facilities: list[dict[str, Any]],
                    vehicle_groups: list[dict[str, Any]]) -> None:
    """The lines a request adds (keys not already stored) must sit on a facility, a Setup vehicle group, the
    company (not for biogenic, steam, heat or cooling, which are per facility) or a name the user typed
    (``custom``). ValueError with a sentence for the user otherwise. Lines already stored are never re-checked, so saving other
    settings never fails over an old line whose facility was later removed from Setup.

    ``lines`` are normalized (``normalize_evidence_lines``). The read path (``user_lines``) does
    not use this: a stored line with an orphan anchor stays visible with its documents.
    """

    added = [line for line in lines if line["key"] not in stored_keys]
    if not added:
        return
    facility_ids = {facility_anchor_id(f) for f in facilities}
    group_ids = {anchor for anchor, _ in vehicle_group_anchors(vehicle_groups)}
    for line in added:
        if line["level2"] == "none" and not re.search(r"[A-Za-z0-9]", line["level2_label"]):
            raise ValueError("Use letters or numbers in the name of the fuel or energy type.")
        kind, anchor = line["anchor_kind"], line["anchor_id"]
        if kind == "company" and line["category"] != "contractual" and not split_by_documents(
                line["category"], line["level2"]):
            raise ValueError("A biogenic, steam, heat or cooling line sits on a facility, not the whole company.")
        if kind in ("country", "entity", "grid_region"):
            raise ValueError("Pick the whole company or a facility, or type a name for the line.")
        if kind == "custom" and not split_by_documents(line["category"], line["level2"]):
            raise ValueError("Contractual instruments apply to the whole company." if line["category"] == "contractual"
                             else "A biogenic, steam, heat or cooling line sits on a facility, not a name you type.")
        if kind == "custom" and not _is_user_anchor(anchor, line["label"]):
            raise ValueError("Leave out anchor_id for a line you name.")
        if kind == "facility" and not facilities:
            raise ValueError("Accept the company's facility list in Methodology review first, then add the line.")
        if kind == "facility" and anchor not in facility_ids:
            raise ValueError("Pick a facility from the list on Methodology review.")
        if kind == "vehicle_group" and anchor not in group_ids:
            raise ValueError("That vehicle group isn't on this engagement. Pick one from the list.")


def user_lines(settings: dict[str, Any] | None) -> list[CalculationLine]:
    """The lines reviewers created. Stored data is trusted less than a request: an entry that
    fails the check (or repeats a key) is skipped, the others stay."""

    raw = (settings or {}).get("evidenceLines")
    lines: dict[str, CalculationLine] = {}
    for entry in raw[:MAX_EVIDENCE_LINES] if isinstance(raw, list) else []:
        try:
            e = _normalize_entry(entry)
        except ValueError:
            continue
        lines.setdefault(e["key"], make_line(e["category"], e["level2"], e["level2_label"], e["anchor_kind"],
                                             e["anchor_id"], e["label"], created_by_user=True,
                                             created_by=e.get("created_by"), created_at=e.get("created_at")))
    return list(lines.values())


# --- Block 1 folders: settings["evidenceFolders"] ---------------------------------------------
MAX_FOLDERS = 50
MAX_FOLDER_NAME = 120


def clean_folder_name(raw: Any) -> str:
    """A folder name as stored: Unicode NFC, inner whitespace collapsed, trimmed. ValueError (a message for
    the user) when it is empty, has control characters or is too long. Any script is fine."""

    if not isinstance(raw, str):
        raise ValueError("Give the folder a name.")
    name = " ".join(unicodedata.normalize("NFC", raw).split())
    if not name:
        raise ValueError("Give the folder a name.")
    if any(unicodedata.category(ch).startswith("C") for ch in name):
        raise ValueError("A folder name can't contain control characters.")
    if len(name) > MAX_FOLDER_NAME:
        raise ValueError(f"A folder name can be at most {MAX_FOLDER_NAME} characters.")
    return name


def folder_name_key(name: str) -> str:
    """Two names are the same folder when they match ignoring case and Unicode form."""

    return unicodedata.normalize("NFC", name).casefold()


def is_reserved_name(name: str) -> bool:
    return folder_name_key(name).strip() in RESERVED_NAMES


def stored_folders(settings: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The folders in settings, trusting stored data less than a request: an entry without a text id and name
    or repeating an id is skipped."""

    raw = (settings or {}).get("evidenceFolders")
    out: dict[str, dict[str, Any]] = {}
    for entry in raw[:MAX_FOLDERS] if isinstance(raw, list) else []:
        if isinstance(entry, dict) and isinstance(entry.get("id"), str) and isinstance(entry.get("name"), str):
            out.setdefault(entry["id"], entry)
    return list(out.values())


def document_folder(decision: dict[str, Any] | None, folder_ids: set[str]) -> str | None:
    """The folder a summary document sits in, or None (top of Block 1): a decision naming a folder that
    does not exist (deleted, or never there) counts as no folder."""

    folder = (decision or {}).get("folderId")
    return folder if isinstance(folder, str) and folder in folder_ids else None


# --- Level 2 (fuel, substance or process) renames: settings["evidenceLevel2Names"] -------------
# A Level 2 is not a stored thing: it is the lines that share a category and a ``level2`` slug. The slug is its
# stable id (it is in every line key, so documents, placements and reviewer decisions follow it). A rename
# therefore changes only the label shown, kept here as ``{"<category>:<level2>": {label, renamed_by, renamed_at}}``.
LEVEL2_NAMES_KEY = "evidenceLevel2Names"
MAX_LEVEL2_NAME = 80
MAX_LEVEL2_NAMES = 400


# The built-in Level 2 name of a fuel whose EPA name reads oddly as a folder ("Natural Gas": the sheet's title case).
# Only the name shown changes: the id (``natural-gas``) and so every line key stay, and a reviewer can still rename it.
FUEL_FOLDER_NAMES = {"natural gas": "Natural gas"}


def fuel_folder_name(fuel: str) -> str:
    """The Level 2 folder name of a system fuel: the EPA name, except where the built-in name is set above. Never
    numbered: a number is only ever added by ``_distinct_level2_labels`` when two folders of a category clash."""

    return FUEL_FOLDER_NAMES.get(folder_name_key(fuel.strip()), fuel)


def level2_id(category: str, level2: str) -> str:
    return f"{category}:{level2}"


def clean_level2_name(raw: Any) -> str:
    """A Level 2 name as stored: Unicode NFC, inner whitespace collapsed, trimmed. ValueError (a message for the
    user) when it is empty, has control characters or is too long. Any script is fine."""

    if not isinstance(raw, str):
        raise ValueError("Give the fuel a name.")
    name = " ".join(unicodedata.normalize("NFC", raw).split())
    if not name:
        raise ValueError("Give the fuel a name.")
    if any(unicodedata.category(ch).startswith("C") for ch in name):
        raise ValueError("A fuel name can't contain control characters.")
    if len(name) > MAX_LEVEL2_NAME:
        raise ValueError(f"A fuel name can be at most {MAX_LEVEL2_NAME} characters.")
    return name


def stored_level2_names(settings: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """The renames in settings, trusting stored data less than a request: an entry without a text name is skipped."""

    raw = (settings or {}).get(LEVEL2_NAMES_KEY)
    out: dict[str, dict[str, Any]] = {}
    for key, entry in list(raw.items())[:MAX_LEVEL2_NAMES] if isinstance(raw, dict) else []:
        if isinstance(key, str) and isinstance(entry, dict) and isinstance(entry.get("label"), str) and entry["label"].strip():
            out[key] = entry
    return out


def apply_level2_names(lines: list[CalculationLine], names: dict[str, dict[str, Any]]) -> list[CalculationLine]:
    """The lines with each renamed Level 2's new label. A line named after its fuel ("Natural gas, Kent") takes the
    new name in front too; a line the reviewer named in their own words keeps its label."""

    if not names:
        return lines
    out: list[CalculationLine] = []
    for line in lines:
        entry = names.get(level2_id(line.category, line.level2))
        if entry is None or entry["label"] == line.level2_label:
            out.append(line)
            continue
        old, new = line.level2_label, entry["label"]
        label = new + line.label[len(old):] if line.label == old or line.label.startswith(f"{old}, ") else line.label
        out.append(replace(line, level2_label=new, label=label))
    return out


# --- where a record belongs by default ------------------------------------------------------
@dataclass(frozen=True)
class RecordPlacement:
    """Where one record belongs by default. ``line_key`` is None when it has a category but
    no level 2 or no anchor: it goes to "Unassigned supporting evidence"."""

    category: str | None
    level2: str | None = None
    level2_label: str | None = None
    anchor_kind: str | None = None
    anchor_id: str | None = None
    facility: dict[str, Any] | None = None
    # How the facility was decided (by, reason, the note, the facilities an ambiguous number points at): the one
    # decision, so nobody places the record a second time to ask.
    facility_placement: FacilityPlacement | None = None

    @property
    def line_key(self) -> str | None:
        if not (self.category and self.level2 and self.anchor_kind and self.anchor_id):
            return None
        return line_key(CATEGORY_SCOPE[self.category], self.category, self.level2, self.anchor_kind, self.anchor_id)


def place_record(record: ReviewedRecord, *, ref: EmissionFactorReference, facilities: list[dict[str, Any]],
                 decisions: dict[str, dict[str, Any]], vehicle_groups: list[dict[str, Any]],
                 fuel_choices: dict[str, str], company: str | None = None,
                 plan: LinePlan | None = None) -> RecordPlacement:
    """The line a record belongs on by default (the reviewer's moves come after, ``file_documents``): its Level 2's
    line of the plan, else the Company-wide line, else (biogenic burned on site, steam, heat, cooling) its facility's.
    A vehicle fuel a Setup vehicle group uses still goes to that group's line, while Setup has vehicle groups."""

    placement = place_on_facility(facilities, decisions, record.document_id, record, company)
    read = _read_record(record, ref, placement.facility, vehicle_groups, fuel_choices)
    return replace(_on_line(read, record, plan, facilities, vehicle_groups), facility_placement=placement)


def _on_line(read: RecordPlacement, record: ReviewedRecord, plan: LinePlan | None, facilities: list[dict[str, Any]],
             vehicle_groups: list[dict[str, Any]]) -> RecordPlacement:
    """``read`` on its line. A facility line takes the records placed on its facility; another line of the plan those
    naming one of its members. None, or several, is no line (``anchor_id`` None): never a guess."""

    category, level2, label = read.category, read.level2, read.level2_label
    if not (category and level2 and label and read.anchor_kind):
        return read
    split = planned_lines(category, level2, label, plan, facilities)
    if not split:
        if _has_group(label, read.anchor_kind, vehicle_groups) \
                or not _company_wide(category, level2, read.anchor_kind, plan):
            return read
        return replace(read, anchor_kind="company", anchor_id=COMPANY_ANCHOR)
    matches = [line for _, line in split if line.anchor_kind == "company"]
    if not matches and read.facility is not None:
        own = facility_anchor_id(read.facility)
        # ("name-none" is shared by facilities with no id and no Latin letter: their planned anchor tells them apart)
        matches = [line for _, line in split if line.facility_id == own
                   and (own != "name-none" or line.anchor_id == planned_facility_anchor(read.facility))]
    if not matches:
        matches = [line for entry, line in split if (line.anchor_kind != "facility" or line.facility_id is None)
                   and _is_member(record, read.facility, entry)]
    if len(matches) == 1:
        return replace(read, anchor_kind=matches[0].anchor_kind, anchor_id=matches[0].anchor_id)
    by_facility = all(line.anchor_kind == "facility" for _, line in split)
    return replace(read, anchor_kind="facility" if by_facility else "custom", anchor_id=None)


def _is_member(record: ReviewedRecord, facility: dict[str, Any] | None, planned: PlannedLine) -> bool:
    """Whether the record names one of a planned line's identifiers."""

    from backend.app.services.ai_first_extraction import vehicle_code  # the reader imports this module

    def words(value: Any) -> str:
        return " ".join(re.sub(r"[\W_]+", " ", unicodedata.normalize("NFKC", str(value or ""))).casefold().split())

    def number(value: Any) -> str:
        return facility_identifiers.normalise(facility_identifiers.clean_account(value))

    names = {_same_name(record.for_placement("facility_name")), _same_name((facility or {}).get("name"))} - {""}
    for member in planned.members:
        if member.kind == "facility":
            if _same_name(member.value) in names:
                return True
            continue
        field_name, compared = {
            "account": ("account_number", number), "meter": ("meter_number", number),
            "address": ("service_address", words), "vehicle": ("vehicle_or_equipment_id", vehicle_code)}[member.kind]
        value = record.for_placement(field_name)
        if value is not None and compared(value) and compared(value) == compared(member.value):
            return True
    return False


def _read_record(record: ReviewedRecord, ref: EmissionFactorReference, facility: dict[str, Any] | None,
                 vehicle_groups: list[dict[str, Any]], fuel_choices: dict[str, str]) -> RecordPlacement:
    """What the record itself says about its line: category, Level 2 and facility (a vehicle's: the group).

    The fuel is the EPA name the recalculation resolves (``fuel_choices`` included); a biomass
    fuel goes under Biogenic. The facility is the document decision's, else the name/address
    match. A mobile record takes the vehicle group when exactly one group uses its fuel.
    """

    kind = record.canonical_type_id
    facility_anchor = facility_anchor_id(facility) if facility else None
    if kind in (STATIONARY, MOBILE):
        source = "stationary" if kind == STATIONARY else "mobile"
        code = str(record.best("fuel_type") or "").strip()
        unit = record.unit_of("activity_quantity") or record.best("activity_unit")
        quantity_unit = (fuel_units.canonical_unit(str(unit)) if unit else None)
        fuel = resolve_fuel_name(ref, source, code, quantity_unit, fuel_choices)[0] if code else None
        category = "biogenic" if fuel and fuel.lower() in calc.biogenic_fuel_names(ref) else source
        if source == "stationary":
            return RecordPlacement(category, slug(fuel) if fuel else None, fuel_folder_name(fuel) if fuel else None,
                                   "facility", facility_anchor, facility)
        anchor = None
        if fuel:
            using = [anchor_id for anchor_id, group in vehicle_group_anchors(vehicle_groups)
                     if str(group.get("fuel", "")).strip().lower() == fuel.lower()]
            anchor = using[0] if len(using) == 1 else None
        return RecordPlacement(category, slug(fuel) if fuel else None, fuel, "vehicle_group", anchor, facility)
    if kind == ELECTRICITY:
        return RecordPlacement("purchased_energy", "electricity", "Electricity", "facility", facility_anchor, facility)
    if kind == THERMAL:
        found = THERMAL_LEVEL2.get(thermal_kind(record.best("energy_type")) or "")
        level2, label = found if found else (None, None)
        return RecordPlacement("purchased_energy", level2, label, "facility", facility_anchor, facility)
    if kind == REFRIGERANT:
        text = str(record.best("refrigerant_type") or "").strip()
        found_gas = read_refrigerant(text) if text else None
        gas = found_gas.name if found_gas is not None else text
        return RecordPlacement("fugitive", slug(gas) if gas else None, gas or None, "facility", facility_anchor,
                               facility)
    return RecordPlacement(None)


def vehicle_group_line(category: str, level2: str, level2_label: str, anchor_id: str,
                       group: dict[str, Any]) -> CalculationLine:
    """The system line of one vehicle group for one fuel: the one constructor ``default_lines``
    and the recalculation both use, so their keys are the same. Its name is the group's own: the fuel is the
    Level 2 folder above it (Scope › Category › Fuel › Group), so it is not said twice."""

    return make_line(category, level2, level2_label, "vehicle_group", anchor_id,
                     vehicle_group_label(group), created_by_user=False)


def facility_line(category: str, level2: str, level2_label: str, facility: dict[str, Any]) -> CalculationLine:
    """The system line of one facility for one fuel, named by the facility ("Halvorsen Boise Depot"); the fuel is the
    Level 2 folder above it. The key never depends on the name."""
    return make_line(category, level2, level2_label, "facility", facility_anchor_id(facility),
                     str(facility.get("name") or facility_anchor_id(facility)), created_by_user=False)


def spans_facilities(line: CalculationLine) -> bool:
    """Whether a line can hold several facilities' records: company-wide (never contractual instruments) or a group
    the documents or the user named. A Setup vehicle group's line is not one."""

    if line.category == "contractual":
        return False
    if line.anchor_kind == "vehicle_group":
        return line.anchor_id.startswith(f"{ANCHOR_PREFIX['vehicle_group']}-")
    return line.anchor_kind != "facility"


def split_by_documents(category: str, level2: str) -> bool:
    """Whether a Level 2's lines follow how the company's documents calculate it. Contractual instruments stay with
    the company, biogenic and steam, heat or cooling stay per facility."""

    return category not in ("biogenic", "contractual") and (category != "purchased_energy" or level2 == "electricity")


def _same_name(name: Any) -> str:
    return " ".join(unicodedata.normalize("NFKC", str(name or "")).split()).casefold()


def planned_line(category: str, level2: str, level2_label: str, planned: PlannedLine,
                 facilities: list[dict[str, Any]]) -> CalculationLine:
    """The system line of one line of the plan. A facility line is linked to the facility with its id, else to the one
    facility a document gave its name (``listKey``: it may have been renamed since), else to the one with exactly its
    name; ``facility_id`` is None when none is there any more."""

    line = make_line(category, level2, level2_label, planned.anchor_kind, planned.anchor_id, planned.label,
                     created_by_user=False)
    if planned.anchor_kind != "facility":
        return line
    found = [f for f in facilities
             if planned.anchor_id in (facility_anchor_id(f), planned_facility_anchor(f))] \
        or [f for f in facilities if f.get("listKey") and key_of(f["listKey"]) == key_of(planned.label)] \
        or [f for f in facilities if _same_name(f.get("name")) == _same_name(planned.label)]
    if len(found) != 1:
        return replace(line, facility_id=None)
    facility_id = facility_anchor_id(found[0])
    return replace(line, facility_id=facility_id, label=str(found[0].get("name") or facility_id))


def planned_lines(category: str, level2: str, level2_label: str, plan: LinePlan | None,
                  facilities: list[dict[str, Any]]) -> list[tuple[PlannedLine, CalculationLine]]:
    """The lines the plan splits a Level 2 into, each with its plan entry; none when the plan does not split it."""

    if plan is None or not split_by_documents(category, level2):
        return []
    found = [(entry, planned_line(category, level2, level2_label, entry, facilities))
             for entry in plan.lines_for(category, level2)]
    # ("name-none" is what facilities with no id and no Latin letter share as an id: not one facility)
    linked = [line.facility_id for _, line in found if line.facility_id not in (None, "name-none")]
    # two lines of the plan that are one facility now: a split is taken whole or not at all
    return found if len(set(linked)) == len(linked) else []


def _company_wide(category: str, level2: str, anchor_kind: str, plan: LinePlan | None) -> bool:
    """Whether a Level 2 the plan does not split has one Company-wide line: all but those listed per facility
    (``split_by_documents``), plus vehicle biofuel, and never one that keeps the lines it had (``LinePlan.kept``)."""

    if plan is not None and plan.keeps(level2_id(category, level2)):
        return False
    return split_by_documents(category, level2) or (
        category == "biogenic" and anchor_kind in ("vehicle_group", "company"))


def _has_group(fuel: str, anchor_kind: str, vehicle_groups: list[dict[str, Any]]) -> bool:
    """Whether this is a vehicle fuel a Setup vehicle group uses (its lines stay the groups' until Setup has none)."""

    return anchor_kind == "vehicle_group" and any(
        str(group.get("fuel", "")).strip().lower() == fuel.lower() for group in vehicle_groups)


def default_lines(placements: Iterable[RecordPlacement], facilities: list[dict[str, Any]],
                  vehicle_groups: list[dict[str, Any]], plan: LinePlan | None = None) -> list[CalculationLine]:
    """The system lines: for each level 2 that has at least one record, the plan's lines, else one Company-wide line;
    biogenic burned on site, steam, heat and cooling have one line per facility instead, and a vehicle fuel a Setup
    vehicle group uses has one per such group."""

    groups = {(p.category, p.level2, p.level2_label, p.anchor_kind) for p in placements
              if p.category and p.level2 and p.level2_label and p.anchor_kind}
    lines: dict[str, CalculationLine] = {}
    for category, level2, level2_label, anchor_kind in sorted(groups, key=lambda g: tuple(str(x) for x in g)):
        assert category and level2 and level2_label and anchor_kind  # filtered above
        found = [line for _, line in planned_lines(category, level2, level2_label, plan, facilities)]
        if not found and _has_group(level2_label, anchor_kind, vehicle_groups):
            found = [vehicle_group_line(category, level2, level2_label, anchor_id, group)
                     for anchor_id, group in vehicle_group_anchors(vehicle_groups)
                     if str(group.get("fuel", "")).strip().lower() == level2_label.lower()]
        elif not found and _company_wide(category, level2, anchor_kind, plan):
            found = [make_line(category, level2, level2_label, "company", COMPANY_ANCHOR, COMPANY_LABEL,
                               created_by_user=False)]
        elif not found:
            found = [facility_line(category, level2, level2_label, facility) for facility in facilities]
        for line in found:
            lines.setdefault(line.key, line)
    return list(lines.values())


def _distinct_level2_labels(lines: list[CalculationLine]) -> list[CalculationLine]:
    """Two Level 2 folders of one category never show the same name: the later one's name gets a number ("Propane 2").
    Only the label shown changes; the id (and so every line key) stays. Without a clash nothing is numbered."""

    first_seen: dict[tuple[str, str], str] = {}  # (category, folder-name key) -> the level2 id that holds the name
    renumbered: dict[tuple[str, str], str] = {}
    for line in sorted(lines, key=lambda ln: (ln.category, ln.level2)):
        name_key = (line.category, folder_name_key(line.level2_label))
        if first_seen.setdefault(name_key, line.level2) != line.level2 and (line.category, line.level2) not in renumbered:
            taken = {folder_name_key(other.level2_label) for other in lines if other.category == line.category}
            number = 2
            while folder_name_key(f"{line.level2_label} {number}") in taken:
                number += 1
            renumbered[(line.category, line.level2)] = f"{line.level2_label} {number}"
    if not renumbered:
        return lines
    return [replace(line, level2_label=renumbered[(line.category, line.level2)])
            if (line.category, line.level2) in renumbered else line for line in lines]


def merge_lines(system: list[CalculationLine], created: list[CalculationLine],
                names: dict[str, dict[str, Any]] | None = None) -> list[CalculationLine]:
    """System lines plus the reviewers' own, in tree order. A reviewer's line that duplicates
    a system line is the system line (system lines are not the reviewer's to edit). ``names``: the
    fuel renames (``stored_level2_names``), shown instead of the label the line was made with."""

    merged = {line.key: line for line in _distinct_level2_labels(apply_level2_names([*created, *system], names or {}))}
    order = {key: i for i, (key, _, _) in enumerate(CATEGORIES)}
    return sorted(merged.values(), key=lambda ln: (order[ln.category], ln.level2_label.lower(), ln.label.lower(),
                                                   ln.key))


# --- a document's placements ----------------------------------------------------------------
@dataclass
class Slot:
    """One place a document sits: a line, a block, or unassigned supporting evidence, with the
    records (positions in the document's record list) shown there."""

    target: str
    records: set[int] = field(default_factory=set)
    flags: list[str] = field(default_factory=list)
    # BE-15h: Generals this slot stands in for. A record of a locked category is filed in unassigned, but a move the
    # reviewer saved from that category's General (before the lock) still applies to it: the lock stops new automatic
    # filing into the folder, never an existing move out of it.
    aliases: set[str] = field(default_factory=set)


PLACED_BY_CATEGORY = "placed_by_category"  # BE-15h: the record is in its category's General (no line yet)
NOT_EVIDENCE_FLAG = "not_evidence"  # the pipeline recognised the document as not evidence (a note, a contract, an index, a water bill)
CATEGORY_LOCKED_FLAG = "category_locked"  # BE-15h: the record's category is locked, so it is not filed in it


def document_slots(canonical_type_id: str | None, placements: list[RecordPlacement],
                   locked: frozenset[str] = frozenset(), not_evidence: bool = False) -> list[Slot]:
    """A document's default slots. No type yet: Block 2. A summary type: Block 1. Otherwise one
    slot per line its records map to, and the others at the deepest level known (BE-15h): a record
    with a category but no line goes to that category's General (``placed_by_category``: General
    feeds no calculation, so no number moves); a record whose category is in ``locked`` (BE-14) is
    never filed in it: it goes to unassigned supporting evidence, flagged ``category_locked``; one
    with no category at all goes to unassigned supporting evidence. A document with no type that the pipeline
    recognised as not evidence (``not_evidence``: a note, a contract, a cover sheet, a water bill) is not waiting
    for a type: it is unassigned supporting evidence, flagged ``not_evidence``."""

    everything = set(range(len(placements)))
    if not canonical_type_id:
        if not_evidence:
            return [Slot(SUPPORTING_UNASSIGNED, everything, [NOT_EVIDENCE_FLAG])]
        return [Slot(BLOCK_UNASSIGNED, everything)]
    if canonical_type_id in SUMMARY_TYPES:
        return [Slot(BLOCK_SUMMARY, everything)]
    slots: dict[str, Slot] = {}
    for index, placement in enumerate(placements):
        target, flags, alias = placement.line_key, [], None
        if target is None:
            if placement.category and placement.category in locked:
                target, flags, alias = SUPPORTING_UNASSIGNED, [CATEGORY_LOCKED_FLAG], general_target(placement.category)
            elif placement.category:
                target, flags = general_target(placement.category), [PLACED_BY_CATEGORY]
            else:
                target = SUPPORTING_UNASSIGNED
        slot = slots.setdefault(target, Slot(target, flags=flags))
        slot.records.add(index)
        if alias:
            slot.aliases.add(alias)
    return list(slots.values()) or [Slot(SUPPORTING_UNASSIGNED)]


def _effective(slot: Slot, known_lines: set[str]) -> str:
    """Where a slot shows: a slot on a line that does not exist shows as unassigned supporting evidence."""

    return slot.target if slot.target in FIXED_TARGETS or slot.target in known_lines else SUPPORTING_UNASSIGNED


def apply_placements(slots: list[Slot], overrides: Any, known_lines: set[str] | None = None) -> list[Slot]:
    """The reviewer's moves, in order: each ``{"from", "to"}`` moves the document's placement
    named ``from`` to ``to`` (its records with it). ``from`` is what the row showed
    (``DocRow.placement_from``): a line key, a block, or ``supporting:unassigned``, which also
    covers placements on a line that no longer exists (given ``known_lines``), or ``ALL_PLACES``: every
    place the document is in (saved when a move onto a line of another type has the document read
    again, so its new records are filed where the reviewer put it). A move whose
    ``from`` the document no longer has is ignored; a move onto a place the document already
    has merges the two."""

    known = known_lines if known_lines is not None else {s.target for s in slots} - FIXED_TARGETS
    out = [Slot(s.target, set(s.records), list(s.flags), set(s.aliases)) for s in slots]
    for move in overrides if isinstance(overrides, list) else []:
        if not isinstance(move, dict):
            continue
        source, target = move.get("from"), move.get("to")
        if not isinstance(source, str) or not isinstance(target, str) or source == target:
            continue
        moving = list(out) if source == ALL_PLACES else [
            s for s in out if s.target == source or _effective(s, known) == source or source in s.aliases]
        if not moving and source == SUPPORTING_UNASSIGNED:
            # BE-15h: a move saved before General became the default still moves a document the system now files
            # there, but only when the document has no unassigned record of its own (those it never pulls along)
            moving = [s for s in out if PLACED_BY_CATEGORY in s.flags]
        if not moving:
            continue
        stay = [s for s in out if s not in moving]
        records = {r for s in moving for r in s.records}
        existing = next((s for s in stay if s.target == target or _effective(s, known) == target), None)
        if existing is not None:
            existing.records |= records
            out = stay
        else:
            out = [*stay, Slot(target, records)]
    return out


MAX_PLACEMENT_MOVES = 200  # a document's saved chain of moves never grows past this


def raw_filing(slots: list[Slot]) -> dict[str, frozenset[int]]:
    """Where each place's records are, one entry per place, with no unknown line resolved to unassigned."""

    return {s.target: frozenset(s.records) for s in merge_slots(slots)}


def derive_placements(default: list[Slot], filing: list[Slot]) -> list[dict[str, str]] | None:
    """The saved chain for a document, derived from where it is filed now, not from its history.

    ``default`` is where the document's records go before any reviewer move, ``filing`` where they are
    now (``apply_placements`` over the full chain, nothing resolved: a record parked on a line that no
    longer exists is still on that line's key, so it returns there if the line comes back).
    Records of one default slot always travel together, so the filing is a map from each default slot
    to its current place. The chain is one move for each default slot that is not where it started, so
    it never has more moves than the document has default slots, however many times it was moved.

    The moves are ordered so a move out of a place runs before a move into it (``apply_placements``
    moves everything that is in a place). Slots that swap places (A to B and B to A, which a reviewer
    reaches through a third place) go through a free fixed place: A to the free place, B to A, the free
    place to B. ``None`` when a default slot's records ended up in different places, or when a swap needs
    a free place and all three fixed ones are taken: the caller then keeps the full chain.
    """

    where: dict[int, str] = {}
    for slot in filing:
        for record in slot.records:
            where[record] = slot.target
    pairs: list[tuple[str, str]] = []
    for slot in default:
        places = {where.get(record) for record in slot.records}
        if len(places) != 1 or None in places:
            return None
        (place,) = places
        if place != slot.target:
            pairs.append((slot.target, str(place)))
    used = {t for pair in pairs for t in pair} | {slot.target for slot in default} | set(where.values())
    available = [t for t in (BLOCK_SUMMARY, BLOCK_UNASSIGNED, SUPPORTING_UNASSIGNED) if t not in used]
    parked: set[str] = set()  # free places holding a parked slot until its last move runs
    ordered: list[dict[str, str]] = []
    while pairs:
        ready = next((p for p in pairs if not any(q is not p and q[0] == p[1] for q in pairs)), None)
        if ready is None:  # every pair waits on another: a cycle. Park one slot on a free place, finish it last.
            if not available:  # each cycle needs a place of its own while it is parked
                return None
            free = available.pop(0)
            parked.add(free)
            ready = pairs[0]
            pairs.remove(ready)
            ordered.append({"from": ready[0], "to": free})
            pairs.append((free, ready[1]))
            continue
        pairs.remove(ready)
        ordered.append({"from": ready[0], "to": ready[1]})
        if ready[0] in parked:  # the parked slot has landed: its place is free for the next cycle
            parked.discard(ready[0])
            available.append(ready[0])
    return ordered


def resolve_target(slot: Slot, known_lines: set[str]) -> Slot:
    """A slot that names a line that does not exist (deleted after documents moved to it, or
    never there) is filed under unassigned supporting evidence, flagged ``unknown_line``."""

    if slot.target in FIXED_TARGETS or slot.target in known_lines:
        return slot
    return Slot(SUPPORTING_UNASSIGNED, slot.records, [*slot.flags, "unknown_line"])


def merge_slots(slots: list[Slot]) -> list[Slot]:
    """One slot per target (documents never show twice in one place)."""

    merged: dict[str, Slot] = {}
    for slot in slots:
        into = merged.setdefault(slot.target, Slot(slot.target))
        into.records |= slot.records
        into.flags = sorted({*into.flags, *slot.flags})
    return list(merged.values())


def file_documents(documents: Iterable[tuple[str, str | None, list[RecordPlacement]]],
                   decisions: dict[str, dict[str, Any]], known_lines: set[str],
                   locked: frozenset[str] = frozenset(),
                   not_evidence: frozenset[str] = frozenset()) -> dict[str, list[Slot]]:
    """Where each document is filed: ``(document id, canonical type id, its records' default
    placements)`` in, the effective slots out (default slots, then the reviewer's ``placements``
    from the document decision, then unknown lines to unassigned, one slot per place)."""

    out: dict[str, list[Slot]] = {}
    for document_id, canonical_type_id, placements in documents:
        default = document_slots(canonical_type_id, placements, locked, document_id in not_evidence)
        moved = apply_placements(default, (decisions.get(document_id) or {}).get("placements"), known_lines)
        out[document_id] = merge_slots([resolve_target(slot, known_lines) for slot in moved])
    return out


def in_summary_block(slots: Iterable[Slot]) -> bool:
    """Whether any of a document's rows is in Block 1 (Summary documents and workbook). Block 1 is decided by where
    a record sits, not by the document's type, and only the records there are reference only (``reference_records``):
    a split document's records on the other side are accepted, counted and reviewed as any other."""

    return any(s.target == BLOCK_SUMMARY for s in slots)


def wholly_in_summary_block(slots: Iterable[Slot]) -> bool:
    """Whether every place of a document is in Block 1: the document itself is then reference only."""

    targets = {s.target for s in slots}
    return targets == {BLOCK_SUMMARY}


def reference_records(slots: Iterable[Slot], records: list[ReviewedRecord]) -> list[ReviewedRecord]:
    """The records that sit in Block 1: reference only, their values are never accepted, counted or reviewed."""

    positions = {p for s in slots if s.target == BLOCK_SUMMARY for p in s.records}
    return [record for position, record in enumerate(records) if position in positions]


# --- numbers of a set of records ------------------------------------------------------------
def tally(records: Iterable[ReviewedRecord]) -> dict[str, int]:
    """values / accepted / to_review / issues over the values of the records: one per candidate the review screen
    lists (a field Sustentra's AI also read has two), and only those that count as a value (``value_counts``: an
    empty field nobody can decide is left out). Two reads of one field that a reviewer accepted with different
    values are one value that waits (``conflict``)."""

    counts = {"values": 0, "accepted": 0, "to_review": 0, "issues": 0}
    for record in records:
        for field_ in record.fields.values():
            for item in field_.each():
                if not item.counts_as_value:
                    continue
                counts["values"] += 1
                if item.status in REVIEWED:
                    counts["accepted"] += 1
                elif item.status == "unreviewed":
                    counts["to_review"] += 1
                else:  # rejected, needs more evidence
                    counts["issues"] += 1
    return counts


def needs_evidence(records: Iterable[ReviewedRecord]) -> int:
    """The values a reviewer asked for more evidence on: ``tally`` counts them as issues, beside the rejected ones,
    but unlike those they are not reviewed yet."""

    return sum(1 for record in records for field_ in record.fields.values() for item in field_.each()
               if item.counts_as_value and item.status == "needs_more_evidence")


def with_percentage(counts: dict[str, Any]) -> dict[str, Any]:
    values = counts["values"]
    return {**counts, "pct_accepted": round(100 * counts["accepted"] / values, 1) if values else 0.0}


# --- what a record says about its period and quantity ---------------------------------------
def record_period(record: ReviewedRecord) -> tuple[date | None, date | None]:
    if record.canonical_type_id == MOBILE and not record.period_dated:
        day = to_date(record.best("transaction_date"))
        return day, day
    if record.canonical_type_id == REFRIGERANT:
        day = to_date(record.best("service_date"))
        return day, day
    start, end = (to_date(record.shown_date("service_period_start")),
                  to_date(record.shown_date("service_period_end")))
    return start or end, end or start


def counting_period(record: ReviewedRecord) -> tuple[date | None, date | None]:
    """The dates the recalculation counts the record by: ``record_period`` but only dates somebody accepted
    (``ReviewedRecord.dated``): a rejected date, or an AI suggestion nobody decided, is no date, and the record has no
    service period. The coverage months and the workpaper's months read this."""

    if record.canonical_type_id == MOBILE and not record.period_dated:
        day = to_date(record.dated("transaction_date"))
        return day, day
    if record.canonical_type_id == REFRIGERANT:
        day = to_date(record.dated("service_date"))
        return day, day
    start, end = to_date(record.dated("service_period_start")), to_date(record.dated("service_period_end"))
    return start or end, end or start


def date_label(canonical_type_id: str | None) -> str:
    """What the document calls its date: a bill's service period, a fuel purchase's
    transaction date, a service visit's service date."""

    return {MOBILE: "Transaction date", REFRIGERANT: "Service date"}.get(canonical_type_id or "", "Service period")


def facility_match(facilities: list[dict[str, Any]], decisions: dict[str, dict[str, Any]], document_id: str,
                   record: ReviewedRecord, company: str | None = None) -> tuple[dict[str, Any], str] | None:
    """The Setup facility of a record and how it was matched: the reviewer's choice, the facility name, the
    service address, or (provisional) the account or meter number; None when nothing matches. It is the
    same decision ``place_record`` makes (``place_on_facility``), with the reason."""

    placement = place_on_facility(facilities, decisions, document_id, record, company)
    return (placement.facility, str(placement.how)) if placement.facility is not None else None


def unplaced_note(facilities: list[dict[str, Any]], decisions: dict[str, dict[str, Any]], document_id: str,
                  record: ReviewedRecord, company: str | None = None) -> str | None:
    """Why a record with no Setup facility was not placed by its account or meter number, in a plain
    sentence; None when it has a facility or its numbers say nothing."""

    placement = place_on_facility(facilities, decisions, document_id, record, company)
    return placement.note if placement.facility is None else None


def quantity_field(record: ReviewedRecord) -> str | None:
    """The field that carries the record's quantity (what a calculation line adds up)."""

    if record.canonical_type_id == REFRIGERANT:
        return "refrigerant_recovered" if service_type_of(record.best("service_type")) == DISPOSAL \
            else "refrigerant_added"
    return "activity_quantity" if "activity_quantity" in record.fields else None


# --- coverage by month ------------------------------------------------------------------------
@dataclass(frozen=True)
class Covered:
    """One value's claim on days: its service period, its quantity, whether it is accepted."""

    start: date | None
    end: date | None
    quantity: float | None
    unit: str | None
    accepted: bool
    document_id: str
    waiting: tuple[str, ...] = ()  # labels of other fields still awaited: the value does not count


def _months(first: date, last: date) -> list[tuple[int, int]]:
    out, year, month = [], first.year, first.month
    while (year, month) <= (last.year, last.month):
        out.append((year, month))
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return out


def main_unit(values: list[Covered], preferred: str | None = None) -> str | None:
    """The unit a line's months and totals are in, for the workpaper: the line's own unit when an accepted value
    has it, else the unit holding the most accepted quantity (never whichever bill loaded first)."""

    held: dict[str, float] = {}
    for v in values:
        if v.accepted and v.quantity is not None and v.unit:
            held[v.unit] = held.get(v.unit, 0.0) + abs(v.quantity)
    if preferred and preferred in held:
        return preferred
    return max(held, key=lambda u: held[u]) if held else None


def corrected_dates(total: ReviewedRecord) -> tuple[date | None, date | None] | None:
    """The dates of a document's accepted total when the reviewer changed them from what its records give, else None."""

    names = ("service_period_start", "service_period_end", "transaction_date")
    if not any(name in total.fields and total.fields[name].status == "edited" for name in names):
        return None
    return record_period(total)


def dates_within(own: tuple[date | None, date | None],
                 corrected: tuple[date | None, date | None] | None) -> tuple[date | None, date | None]:
    """The dates of a record counted in a total whose dates were ``corrected``: its own days inside them; all of them for
    a record with no dates, or with dates the reviewer's leave out altogether. A month no record covers stays uncovered."""

    if corrected is None or corrected[0] is None or corrected[1] is None:
        return own
    start, end = own[0] or own[1], own[1] or own[0]
    if start is None or end is None or start > end or end < corrected[0] or start > corrected[1]:
        return corrected
    return max(start, corrected[0]), min(end, corrected[1])


def covered_by(total: ReviewedRecord, quantity: float | None, unit: str | None, waiting: tuple[str, ...],
               accepted: bool) -> list[Covered]:
    """The days an accepted total covers: those of the records it adds up, so a month none of them covers is not shown as
    covered. Each has its own quantity; where the reviewer changed the total, its share by days of the changed one."""

    corrected = corrected_dates(total)
    parts = [(p, dates_within(counting_period(p), corrected)) for p in total.parts
             if (item := p.fields.get("activity_quantity")) is not None and item.status not in NOT_FOR_PLACEMENT]
    own = [to_number(p.best("activity_quantity")) for p, _ in parts]
    if total.fields["activity_quantity"].status == "edited" or None in own:
        days = [(e - s).days + 1 if s is not None and e is not None and s <= e else 0 for _, (s, e) in parts]
        if not sum(days):
            start, end = counting_period(total)
            return [Covered(start, end, quantity, unit, accepted, total.document_id, waiting)]
        own = [None if quantity is None else quantity * d / sum(days) for d in days]
    return [Covered(s, e, q, unit, accepted, total.document_id, waiting) for (_, (s, e)), q in zip(parts, own)]


def coverage_totals(period: tuple[date | None, date | None], values: list[Covered], *,
                    unit: str | None = None) -> dict[str, Any] | None:
    """What the months of ``month_coverage(..., exact=True)`` leave out, so they can be tied to the line's total
    (None when no accepted value has a quantity). In the months' unit: ``line_total`` (every accepted quantity,
    as the recalculation counts it, whatever its dates), ``outside_period`` (the part of dated values on days
    outside the reporting period) and ``undated`` (accepted quantities with no usable service dates). The months
    plus ``outside_period`` plus ``undated`` are ``line_total``. A quantity in another dimension that cannot be
    converted (ccf next to MMBtu) is in none of those: ``other_units`` gives each such unit's whole accepted
    quantity (dated, undated or outside the period), which the totals count in that unit. Display only."""

    dated = [(v.start or v.end, v.end or v.start, v) for v in values]
    usable = [(s, e, v) for s, e, v in dated if s is not None and e is not None and s <= e]
    if unit is None:
        unit = next((v.unit for _, _, v in usable if v.accepted and v.quantity is not None and v.unit), None)
    if unit is None:
        unit = next((v.unit for v in values if v.accepted and v.quantity is not None and v.unit), None)
    first, last = period if period[0] is not None and period[1] is not None else (None, None)
    total = outside = undated = 0.0
    other: dict[str, float] = {}
    found = False
    for start, end, value in dated:
        if not value.accepted or value.quantity is None:
            continue
        quantity = value.quantity
        if value.unit != unit and unit and value.unit:
            try:
                quantity = fuel_units.convert_exact(quantity, value.unit, unit)
            except ValueError:
                other[str(value.unit)] = other.get(str(value.unit), 0.0) + value.quantity
                found = True
                continue
        found = True
        total += quantity
        if start is None or end is None or start > end:
            undated += quantity
        elif first is not None and last is not None:
            span = (end - start).days + 1
            inside = max(0, (min(end, last) - max(start, first)).days + 1)
            outside += quantity * (span - inside) / span
    if not found:
        return None
    return {"unit": unit, "line_total": total, "outside_period": outside, "undated": undated, "other_units": other}


def month_coverage(period: tuple[date | None, date | None], values: list[Covered], *,
                   exact: bool = False, unit: str | None = None) -> list[dict[str, Any]]:
    """Display only (BE-11k): feeds no total. Per month of the reporting period (else the months the values span):
    counted when accepted values cover all its days, counted in part when they cover some, not reviewed
    when a document covers it but no accepted value does, no document otherwise. A value's
    quantity is spread evenly over its service period's days. The quantity is rounded to 4 decimals (the Evidence
    schedule's contract); ``exact=True`` gives it as summed, for the workpaper; ``unit`` names the unit the months
    are in (default: the first accepted dated value's, as before)."""

    dated: list[tuple[date, date, Covered]] = []
    for v in values:
        start, end = v.start or v.end, v.end or v.start
        if start is not None and end is not None and start <= end:
            dated.append((start, end, v))
    first: date
    last: date
    clip = period[0] is not None and period[1] is not None
    if period[0] is not None and period[1] is not None:
        first, last = period[0], period[1]
    elif dated:
        first, last = min(d[0] for d in dated), max(d[1] for d in dated)
    else:
        return []
    unit = unit or next((v.unit for _, _, v in dated if v.accepted and v.quantity is not None and v.unit), None)
    out: list[dict[str, Any]] = []
    for year, month in _months(first, last):
        month_start = date(year, month, 1)
        month_end = (date(year + (month == 12), month % 12 + 1, 1)) - timedelta(days=1)
        all_days = {month_start + timedelta(days=i) for i in range((month_end - month_start).days + 1)}
        if clip:  # the first and last month count only the days inside the reporting period
            all_days = {d for d in all_days if first <= d <= last}
        counted: set[date] = set()
        present: set[date] = set()
        quantity, has_quantity, unconverted, documents = 0.0, False, False, []
        waiting_on: list[str] = []
        for start, end, value in dated:
            span = {start + timedelta(days=i) for i in range((end - start).days + 1)}
            overlap = span & all_days
            if not overlap:
                continue
            present |= overlap
            waiting_on.extend(w for w in value.waiting if w not in waiting_on)
            if value.document_id not in documents:
                documents.append(value.document_id)
            if value.accepted:
                counted |= overlap
                if value.quantity is not None:
                    share = value.quantity * len(overlap) / len(span)
                    if value.unit == unit or not unit or not value.unit:
                        quantity, has_quantity = quantity + share, True
                    else:
                        try:
                            quantity, has_quantity = quantity + fuel_units.convert_exact(share, value.unit, unit), True
                        except ValueError:  # another dimension: covered, but it cannot be added to the rest
                            unconverted = True
        if counted >= all_days and not unconverted:
            status = "counted"
        elif counted:
            status = "counted_in_part"
        elif present:
            status = "not_reviewed"
        else:
            status = "no_document"
        out.append({"month": f"{year:04d}-{month:02d}", "status": status,
                    "quantity": (quantity if exact else round(quantity, 4)) if counted and has_quantity else None,
                    "unit": unit if counted and has_quantity else None, "document_ids": documents,
                    "flags": ["unconverted"] if unconverted else [], "waiting_on": waiting_on})
    return out
