"""PRO-97: the plan of a company's calculation lines, as its own documents show it: ``settings["calculationLines"]``.

    {"ran_at", "run_id", "read_documents": [hash], "dismissed": [hash],
     "levels": {"<category>:<level2>": {"lines": [{"anchor_kind", "anchor_id", "label",
                                                   "members": [{"kind", "value"}]}]}}}

The setting is owned by the line-suggestion actions: a settings save never writes, drops or brings it back
(``api/engagements.py``), and it has its own size cap, apart from the 64 KB one. It holds names and identifiers only,
never a total or where one is printed.

A Level 2 with no entry, or with one that fails a check, is not split by the plan: a split is taken whole or not at
all. Stored data is trusted less than a request: reading never raises, so a page always loads.

Pure: no I/O.
"""

from __future__ import annotations

import json
import unicodedata
from dataclasses import dataclass, field, replace
from typing import Any

from backend.app.services import calculation_lines as cl

SETTINGS_KEY = "calculationLines"
MAX_PLAN_BYTES = 256 * 1024
MAX_LEVELS = 400
MAX_LINES_PER_LEVEL = cl.MAX_EVIDENCE_LINES
MAX_MEMBERS = 2_000  # per line: a fleet's vehicle IDs
MAX_VALUE = 200  # an anchor id or a member's value
MAX_HASHES = 2_000
MEMBER_KINDS = ("facility", "account", "meter", "address", "vehicle")
_PLAN_FIELDS = frozenset({"ran_at", "run_id", "read_documents", "dismissed", "levels"})
_LINE_FIELDS = frozenset({"anchor_kind", "anchor_id", "label", "members"})


@dataclass(frozen=True)
class Member:
    kind: str
    value: str


@dataclass(frozen=True)
class PlannedLine:
    anchor_kind: str
    anchor_id: str
    label: str  # the document's own text, exactly
    members: tuple[Member, ...] = ()


@dataclass(frozen=True)
class LinePlan:
    levels: dict[str, tuple[PlannedLine, ...]] = field(default_factory=dict)  # "<category>:<level2>"
    ran_at: str | None = None
    run_id: str | None = None
    read_documents: tuple[str, ...] = ()
    dismissed: tuple[str, ...] = ()
    # Level 2s that keep the lines they had before the Company-wide default (``services/lines_before_0062``)
    kept: frozenset[str] = frozenset()

    def keeps(self, level2_id: str) -> bool:
        return level2_id in self.kept or "*" in self.kept

    def lines_for(self, category: str, level2: str) -> tuple[PlannedLine, ...]:
        return self.levels.get(cl.level2_id(category, level2), ())


def _text(value: Any, limit: int, what: str) -> str:
    """``value`` unchanged when it is a usable piece of text; ValueError otherwise."""

    if not isinstance(value, str) or not value.strip() or len(value) > limit \
            or any(unicodedata.category(ch) in ("Cc", "Cs") for ch in value):
        raise ValueError(f"{what} must be text of at most {limit} characters")
    return value


def _line(category: str, level2: str, entry: Any) -> PlannedLine:
    if not isinstance(entry, dict) or set(entry) - _LINE_FIELDS:
        raise ValueError(f"each planned line takes only: {', '.join(sorted(_LINE_FIELDS))}")
    kind = entry.get("anchor_kind")
    if kind not in cl.ANCHOR_KINDS:
        raise ValueError(f"anchor_kind must be one of: {', '.join(cl.ANCHOR_KINDS)}")
    if (kind == "vehicle_group" and category != "mobile") or (kind == "grid_region" and category != "purchased_energy"):
        raise ValueError(f"{category} takes no {kind} line")
    label = _text(entry.get("label"), cl.MAX_LABEL, "label")
    anchor = _text(entry.get("anchor_id"), MAX_VALUE, "anchor_id")
    if kind == "company":
        if anchor != cl.COMPANY_ANCHOR:
            raise ValueError(f"a company line's anchor_id is {cl.COMPANY_ANCHOR}")
    elif kind == "facility":
        others = tuple(f"{prefix}-" for prefix in (*cl.ANCHOR_PREFIX.values(), cl.USER_PREFIX))
        if cl.slug(anchor) != anchor or anchor == cl.COMPANY_ANCHOR or anchor.startswith(others):
            raise ValueError("anchor_id of a facility line is its facility's (calculation_lines.planned_facility_anchor)")
    elif (cl.slug(anchor) != anchor or not anchor.startswith(f"{cl.ANCHOR_PREFIX[kind]}-")):
        raise ValueError(f"anchor_id of a {kind} line is made by calculation_lines.named_anchor_id")
    members = entry.get("members", [])
    if not isinstance(members, list) or len(members) > MAX_MEMBERS:
        raise ValueError(f"members must be a list of at most {MAX_MEMBERS}")
    found: list[Member] = []
    for member in members:
        if not isinstance(member, dict) or set(member) != {"kind", "value"} or member["kind"] not in MEMBER_KINDS:
            raise ValueError(f"each member takes a kind ({', '.join(MEMBER_KINDS)}) and a value")
        found.append(Member(member["kind"], _text(member["value"], MAX_VALUE, "value")))
    return PlannedLine(kind, anchor, cl.COMPANY_LABEL if kind == "company" else label, tuple(found))


def _level(key: Any, entry: Any) -> tuple[PlannedLine, ...]:
    category, _, level2 = str(key).partition(":")
    if category not in cl.CATEGORY_SCOPE or cl.slug(level2) != level2:
        raise ValueError(f"{key} is no Level 2")
    if category != "contractual" and not cl.split_by_documents(category, level2):
        raise ValueError(f"{key} is not split from the documents")
    lines = entry.get("lines") if isinstance(entry, dict) and set(entry) == {"lines"} else None
    if not isinstance(lines, list) or not 0 < len(lines) <= MAX_LINES_PER_LEVEL:
        raise ValueError(f"{key} takes 1 to {MAX_LINES_PER_LEVEL} lines")
    found = tuple(_line(category, level2, line) for line in lines)
    kinds = {line.anchor_kind for line in found}
    if "company" in kinds and len(found) > 1:
        raise ValueError(f"{key}: a company-wide line is the only line")
    if category == "contractual" and kinds != {"company"}:
        raise ValueError("Contractual instruments apply to the whole company.")
    keys = {cl.line_key(cl.CATEGORY_SCOPE[category], category, level2, ln.anchor_kind, ln.anchor_id) for ln in found}
    if len(keys) != len(found):
        raise ValueError(f"{key}: two lines share a key")
    names = [" ".join(unicodedata.normalize("NFKC", ln.label).split()).casefold()
             for ln in found if ln.anchor_kind == "facility"]
    if len(set(names)) != len(names):
        raise ValueError(f"{key}: two lines are one facility")
    return found


def usable_levels(levels: Any) -> dict[str, tuple[PlannedLine, ...]]:
    """The Level 2s of ``levels`` that pass every check, each whole; the others are left out."""

    out: dict[str, tuple[PlannedLine, ...]] = {}
    for key, entry in list(levels.items())[:MAX_LEVELS] if isinstance(levels, dict) else []:
        try:
            out[str(key)] = _level(key, entry)
        except ValueError:
            continue
    return out


def _size(value: Any) -> int | None:
    try:
        return len(json.dumps(value, ensure_ascii=False).encode("utf-8", "surrogatepass"))
    except (TypeError, ValueError, RecursionError):
        return None


def _hashes(value: Any) -> tuple[str, ...]:
    return tuple(h for h in value[:MAX_HASHES] if isinstance(h, str) and 0 < len(h) <= MAX_VALUE) \
        if isinstance(value, list) else ()


def _scalar(value: Any) -> str | None:
    return value if isinstance(value, str) and 0 < len(value) <= MAX_VALUE else None


def read_plan(settings: Any) -> LinePlan:
    stored = settings.get("linesBefore0062") if isinstance(settings, dict) else None
    kept = frozenset(k for k in stored if isinstance(k, str)) if isinstance(stored, list) else frozenset()
    return replace(_read_plan(settings), kept=kept)


def _read_plan(settings: Any) -> LinePlan:
    """The stored plan. Never raises: what fails a check is left out. A plan over the size cap keeps only when and
    which run it was, so it is never taken for a plan that has not run."""

    raw = settings.get(SETTINGS_KEY) if isinstance(settings, dict) else None
    if not isinstance(raw, dict):
        return LinePlan()
    ran_at, run_id = _scalar(raw.get("ran_at")), _scalar(raw.get("run_id"))
    size = _size(raw)
    if size is None or size > MAX_PLAN_BYTES:
        return LinePlan(ran_at=ran_at, run_id=run_id)
    return LinePlan(usable_levels(raw.get("levels")), ran_at, run_id, _hashes(raw.get("read_documents")),
                    _hashes(raw.get("dismissed")))


def normalize_plan(value: Any) -> dict[str, Any]:
    """The setting as it may be stored; ValueError otherwise. Every level must pass: filter with ``usable_levels``
    first to keep the others when one does not."""

    if not isinstance(value, dict) or set(value) - _PLAN_FIELDS:
        raise ValueError(f"{SETTINGS_KEY} takes only: {', '.join(sorted(_PLAN_FIELDS))}")
    out: dict[str, Any] = {}
    for name in ("ran_at", "run_id"):
        given = value.get(name)
        out[name] = None if given is None else _text(given, MAX_VALUE, name)
    for name in ("read_documents", "dismissed"):
        given = value.get(name, [])
        if not isinstance(given, list) or len(given) > MAX_HASHES:
            raise ValueError(f"{name} must be a list of at most {MAX_HASHES}")
        out[name] = [_text(h, MAX_VALUE, name) for h in given]
    levels = value.get("levels", {})
    if not isinstance(levels, dict) or len(levels) > MAX_LEVELS:
        raise ValueError(f"levels must hold at most {MAX_LEVELS} Level 2s")
    for key, entry in levels.items():
        _level(key, entry)
    out["levels"] = {key: {"lines": [{**line, "members": list(line.get("members", []))} for line in entry["lines"]]}
                     for key, entry in levels.items()}
    size = _size(out)
    if size is None or size > MAX_PLAN_BYTES:
        raise ValueError(f"{SETTINGS_KEY} is over the size limit")
    return out
