"""Where Sustentra's AI may fill a field the rules left empty, per document type and shape.

The table is ``reference-data/extraction-config/ai_fill_policy.json``. A document type that is not in it keeps
today's behaviour (the AI may fill any field): the table only ever narrows what a listed type gets. A malformed
file is refused with a plain error (``AiFillPolicyError``), and the app checks it at startup."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

ALL = "all"
SHAPES = ("single", "multi")
_TYPE_ID = re.compile(r"^CT-[A-Z0-9][A-Z0-9-]*$")


class AiFillPolicyError(ValueError):
    """The AI fill policy file is missing or malformed."""


@dataclass(frozen=True)
class ShapeRule:
    """What the AI may fill for one shape: every field (``everything``) or only the fields of the listed families."""

    everything: bool
    fields: frozenset[str] = frozenset()

    def allows(self, field_name: str) -> bool:
        return self.everything or field_name in self.fields


@dataclass(frozen=True)
class TypeRule:
    single: ShapeRule
    multi: ShapeRule


@dataclass(frozen=True)
class AiFillPolicy:
    version: str
    source: str
    families: dict[str, tuple[str, ...]]
    types: dict[str, TypeRule]


def default_path(repo_root: Path | None = None) -> Path:
    root = repo_root.resolve() if repo_root is not None else Path(__file__).resolve().parents[3]
    return root / "reference-data" / "extraction-config" / "ai_fill_policy.json"


def _fail(message: str) -> AiFillPolicyError:
    return AiFillPolicyError(f"ai_fill_policy.json is not valid: {message}")


def _shape(type_id: str, shape: str, value: Any, families: dict[str, tuple[str, ...]]) -> ShapeRule:
    if value == ALL:
        return ShapeRule(True)
    if not isinstance(value, list) or not value or not all(isinstance(f, str) for f in value):
        raise _fail(f'{type_id}.{shape} must be "all" or a non-empty list of family names')
    unknown = sorted(set(value) - set(families))
    if unknown:
        raise _fail(f"{type_id}.{shape} names unknown families {unknown}")
    return ShapeRule(False, frozenset(name for family in dict.fromkeys(value) for name in families[family]))


def parse(data: Any, known_types: frozenset[str] | None = None) -> AiFillPolicy:
    """The checked policy for ``data`` (the parsed JSON); ``known_types``: the extraction config's type ids, when
    given, every listed type must be one of them."""

    if not isinstance(data, dict):
        raise _fail("the top level must be an object")
    unknown_keys = sorted(set(data) - {"version", "source", "families", "types"})
    if unknown_keys:
        raise _fail(f"unknown keys {unknown_keys}")
    version, source = data.get("version"), data.get("source")
    if not isinstance(version, str) or not version.strip():
        raise _fail('"version" must be a non-empty string')
    if not isinstance(source, str) or not source.strip():
        raise _fail('"source" must say where the table comes from')
    raw_families = data.get("families")
    if not isinstance(raw_families, dict) or not raw_families:
        raise _fail('"families" must be a non-empty object')
    families: dict[str, tuple[str, ...]] = {}
    seen: dict[str, str] = {}
    for name, fields in raw_families.items():
        if not isinstance(fields, list) or not fields or not all(isinstance(f, str) and f for f in fields):
            raise _fail(f'family "{name}" must be a non-empty list of field names')
        for field_name in fields:
            if field_name in seen:
                raise _fail(f'field "{field_name}" is in families "{seen[field_name]}" and "{name}"')
            seen[field_name] = name
        families[str(name)] = tuple(fields)
    raw_types = data.get("types")
    if not isinstance(raw_types, dict) or not raw_types:
        raise _fail('"types" must be a non-empty object')
    types: dict[str, TypeRule] = {}
    for type_id, rule in raw_types.items():
        if not _TYPE_ID.match(str(type_id)):
            raise _fail(f'"{type_id}" is not a canonical type id (CT-...)')
        if known_types is not None and type_id not in known_types:
            raise _fail(f'"{type_id}" is not a type in the extraction config')
        if not isinstance(rule, dict) or set(rule) != set(SHAPES):
            raise _fail(f'{type_id} must have exactly "single" and "multi"')
        types[type_id] = TypeRule(*(_shape(type_id, s, rule[s], families) for s in SHAPES))
    return AiFillPolicy(version.strip(), source.strip(), families, types)


def _known_types(seed: Path) -> frozenset[str] | None:
    try:
        rows = json.loads(seed.read_text(encoding="utf-8"))
        return frozenset(str(r["canonical_type_id"]) for r in rows if isinstance(r, dict) and r.get("canonical_type_id"))
    except (OSError, ValueError, KeyError, TypeError):
        return None  # the extraction config has its own loader and its own errors


def load(path: Path | None = None) -> AiFillPolicy:
    path = path or default_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise AiFillPolicyError(f"ai_fill_policy.json could not be read at {path}: {type(exc).__name__}") from exc
    except ValueError as exc:
        raise _fail(f"not JSON ({exc})") from exc
    return parse(data, _known_types(path.with_name("extraction_config_seed.json")))


@lru_cache(maxsize=1)
def default_policy() -> AiFillPolicy:
    """The shipped table, read once."""

    return load()
