"""The Requests tree (BE-5): every request of an engagement filed under a category, per sub-tab.

Pure functions, no database and no I/O; ``api/request_categories.py`` loads, locks, saves and audits. Later
tickets (reply threads, files, client access) extend the nodes and the request summaries here.

A sub-tab (``documents`` | ``methodology`` | ``verification``) is a tree of nodes:

* **system nodes**, mirroring that tab: they cannot be renamed or deleted.
    documents      ``block:summary`` (Summary documents and workbook), then ``scope:<s1|s2|biogenic>`` ->
                   ``<category>`` -> ``<category>:<fuel>`` (the Evidence tree's fuels) and, last in each category,
                   ``<category>:general`` (the Unassigned folder, kind ``general``).
    methodology    ``methodology:<group>``, one per section of the Methodology review.
    verification   ``verification:scope:<scope>`` -> ``verification:<category>`` (the calculation line groups).
* **user categories** (``cat-<12 hex>``): any sub-tab, at the tab's top level or under any node (a system node or another
  user category), at most two user levels below any node, at most 50 per engagement, stored in
  ``settings.requestCategories`` (action-owned: only these routes write it).
* the sub-tab's root, ``root:<tab>`` ("Uncategorised"): where requests land when their category is deleted, and where
  a request with no category goes when nothing fits.

A request's ``category`` is a node key. One stored without a category (or with a key that no longer exists) gets its
default at read time: ``workspace_document`` / ``review_value`` / ``data_point`` / ``expected_item`` -> the document's
fuel node, its General when it is on none (a Block 1 document: Block 1); ``methodology_row`` -> the Methodology section;
otherwise the sub-tab root. Nothing is migrated.

A request never vanishes: its category (stored or default) is resolved to a node of exactly one sub-tab, and a stored one
that is unknown or stale (a fuel that was deleted, a category that is gone) is shown at the default, else in the root
("Uncategorised") of its home tab, and counted there. The home tab is the tab of the stored key when that can be told
(a fixed node, a user category, a fuel-shaped key), else the tab its origin implies.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from backend.app.services import calculation_lines as cl
from backend.app.services import category_lock, methodology_review
from backend.app.services.request_service import (
    NO_ACTIVITY,
    NOT_YET_SENT,
    REQUESTED,
    RESOLVED,
    STATUSES,
    WITHDRAWN,
    Activity,
    dates_of,
    last_activity_at,
    sent_to,
    status_of,
)

TABS = ("documents", "methodology", "verification")
SETTINGS_KEY = "requestCategories"
MAX_CATEGORIES = 50
MAX_DEPTH = 2
MAX_LABEL = 80
USER_KEY = re.compile(r"^cat-[0-9a-f]{12}$")
KEY_SHAPE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:._\-]{0,199}$")  # the workpaper-item key rule: what a path may carry
BLOCK_KEY = cl.BLOCK_SUMMARY
BLOCK_LABEL = "Summary documents and workbook"
# The tab's top level is not a group and has no name: what cannot be placed is listed there with no heading.
ROOT_LABEL = ""
# The Supporting documents tab's two Unassigned folders, mirrored on the sub-tab.
UNASSIGNED_NODES = {cl.BLOCK_UNASSIGNED: "Unassigned documents", cl.SUPPORTING_UNASSIGNED: "Unassigned supporting evidence"}
# The Methodology review page's section headings; a box of the page hangs under its section, and "Base year and
# recalculation" is a section of its one box.
METHODOLOGY_SECTIONS = (
    ("methodology:section:inventory", "Inventory Boundary",
     ("boundary", "gases", "scope1", "scope2_location", "scope2_market", "biogenic", "exclusions")),
    ("methodology:section:methods", "Methods", ("factors_scope1", "factors_scope2", "gwp", "calculation")),
)
# Keys requests and user categories were stored under before the sub-tabs mirrored their tabs, and where they show now.
ALIASES = {
    "root:documents": cl.SUPPORTING_UNASSIGNED,
    "methodology:scope2": "methodology:section:inventory",
    "methodology:factors": "methodology:section:methods",
}
OPEN_STATES = frozenset({NOT_YET_SENT, REQUESTED})
CLOSED_STATES = frozenset({RESOLVED, WITHDRAWN})
# The category a document type's records belong to, for a document that is on no line (its General).
FAMILY_CATEGORY = {"stationary": "stationary", "mobile": "mobile", "electricity": "purchased_energy",
                   "fugitive": "fugitive"}
BIDI_CONTROLS = frozenset(chr(c) for c in (*range(0x202A, 0x202F), *range(0x2066, 0x206A)))


class CategoryError(Exception):
    """A category change that is refused: an HTTP status and the ``detail`` code the client gets."""

    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code


def root_key(tab: str) -> str:
    return f"root:{tab}"


def fuel_key(category: str, level2: str) -> str:
    """A fuel's node key, the Evidence tree's own ids (``<category>:<fuel id>``). "general" is reserved for the folder
    (a fuel cannot be created or renamed to it), so ``<category>:general`` is always the Unassigned folder."""

    return f"{category}:{level2}"


def scope_key(scope: str) -> str:
    return f"scope:{scope}"


def methodology_key(group: str) -> str:
    return f"methodology:{group}"


def verification_scope_key(scope: str) -> str:
    return f"verification:scope:{scope}"


def verification_key(category: str) -> str:
    return f"verification:{category}"


# --- labels -------------------------------------------------------------------------------------
def clean_label(raw: Any) -> str:
    """A category label as stored: Unicode NFC, inner whitespace collapsed, trimmed, 1 to 80 characters, no control
    characters (any script is fine). CategoryError 422 otherwise."""

    if not isinstance(raw, str):
        raise CategoryError(422, "label_required")
    label = " ".join(unicodedata.normalize("NFC", raw).split())
    if not label:
        raise CategoryError(422, "label_required")
    if any((unicodedata.category(ch).startswith("C") and unicodedata.category(ch) != "Cf") or ch in BIDI_CONTROLS
           for ch in label):
        raise CategoryError(422, "label_invalid")
    if len(label) > MAX_LABEL:
        raise CategoryError(422, "label_too_long")
    return label


def _same_label(a: str, b: str) -> bool:
    return a.casefold() == b.casefold()


# --- the stored user categories ----------------------------------------------------------------
def stored_categories(settings: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """The user categories in settings, trusting stored data less than a request: an entry that is not well formed, is
    on an unknown tab, repeats a key, or hangs on a missing or nested-too-deep parent is skipped."""

    raw = (settings or {}).get(SETTINGS_KEY)
    out: list[dict[str, Any]] = []
    by_key: dict[str, dict[str, Any]] = {}
    for entry in raw if isinstance(raw, list) else []:
        if (not isinstance(entry, dict) or not isinstance(entry.get("key"), str) or not USER_KEY.match(entry["key"])
                or entry["key"] in by_key or entry.get("tab") not in TABS or not isinstance(entry.get("label"), str)
                or not entry["label"].strip()):
            continue
        parent = entry.get("parent")
        if parent is not None and (not isinstance(parent, str) or not _parent_ok(parent, entry["tab"], by_key)):
            continue  # a user parent comes first in the list, so a missing one is a broken entry
        by_key[entry["key"]] = entry
        out.append(entry)
        if len(out) >= MAX_CATEGORIES:
            break
    return out


def _parent_ok(parent: str, tab: str, by_key: Mapping[str, Mapping[str, Any]]) -> bool:
    """A parent is a user category of the same tab that is not itself at the second level, or a system node of the tab."""

    if parent in by_key:
        return by_key[parent]["tab"] == tab and user_depth(by_key[parent], by_key) < MAX_DEPTH
    return STATIC_KEYS.get(parent) == tab or _data_dependent_tab(parent) == tab


def user_depth(entry: Mapping[str, Any], by_key: Mapping[str, Mapping[str, Any]]) -> int:
    """How many user levels the category is at below its nearest system node (1 or 2)."""

    parent = entry.get("parent")
    return 2 if isinstance(parent, str) and parent in by_key else 1


def depth_of(entry: Mapping[str, Any], stored: Iterable[Mapping[str, Any]]) -> int:
    return user_depth(entry, {e["key"]: e for e in stored})


def public_category(entry: Mapping[str, Any], stored: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    return {"key": entry["key"], "tab": entry["tab"], "parentKey": entry.get("parent"), "label": entry["label"],
            "kind": "user", "depth": depth_of(entry, stored), "createdBy": entry.get("created_by"),
            "createdAt": entry.get("created_at")}


def add_category(stored: list[dict[str, Any]], tab: Any, parent_key: str | None, label: Any, *, key: str,
                 user_id: str, now: str, settings: Mapping[str, Any] | None = None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """``stored`` with a new user category, and the category. A tab that is not one of the three, a parent that is not
    a node of that tab, a third user level, a 51st category, a bad label: 422. The same label beside it: 409.
    ``settings``: the engagement's, to tell whether a fuel parent exists (no document is read)."""

    if tab not in TABS:
        raise CategoryError(422, "invalid_tab")
    name = clean_label(label)
    if parent_key is not None:
        by_key = {e["key"]: e for e in stored}
        if parent_key in by_key:
            parent = by_key[parent_key]
            if parent["tab"] != tab:
                raise CategoryError(422, "parent_tab_mismatch")
            if user_depth(parent, by_key) >= MAX_DEPTH:
                raise CategoryError(422, "category_too_deep")
        elif USER_KEY.match(parent_key):
            raise CategoryError(422, "parent_not_found")
        else:
            where = known_system_tab(parent_key, settings)
            if where is None:
                raise CategoryError(422, "parent_not_found")
            if where != tab:
                raise CategoryError(422, "parent_tab_mismatch")
    if len(stored) >= MAX_CATEGORIES:
        raise CategoryError(422, "too_many_categories")
    if any(e["tab"] == tab and e.get("parent") == parent_key and _same_label(e["label"], name) for e in stored):
        raise CategoryError(409, "category_exists")
    entry = {"key": key, "tab": tab, "parent": parent_key, "label": name, "created_by": user_id, "created_at": now}
    return [*stored, entry], entry


def rename_category(stored: list[dict[str, Any]], key: str, label: Any, *, user_id: str,
                    now: str) -> tuple[list[dict[str, Any]], dict[str, Any], str]:
    """``stored`` with the category renamed, the category, and its old label. 404 when it is not a user category (the
    caller has already told a system node, 409, apart). The same label it has now is fine (nothing changes)."""

    entry = next((e for e in stored if e["key"] == key), None)
    if entry is None:
        raise CategoryError(404, "category_not_found")
    name = clean_label(label)
    if any(e is not entry and e["tab"] == entry["tab"] and e.get("parent") == entry.get("parent")
           and _same_label(e["label"], name) for e in stored):
        raise CategoryError(409, "category_exists")
    renamed = {**entry, "label": name, "renamed_by": user_id, "renamed_at": now}
    return [renamed if e is entry else e for e in stored], renamed, entry["label"]


def delete_category(stored: list[dict[str, Any]], key: str) -> tuple[list[dict[str, Any]], dict[str, Any], list[str]]:
    """``stored`` without the category and the user categories under it, the category, and every key removed."""

    entry = next((e for e in stored if e["key"] == key), None)
    if entry is None:
        raise CategoryError(404, "category_not_found")
    gone = {key, *(e["key"] for e in stored if e.get("parent") == key)}
    return [e for e in stored if e["key"] not in gone], entry, [e["key"] for e in stored if e["key"] in gone]


# --- the system nodes ----------------------------------------------------------------------------
def _node(key: str, label: str, kind: str = "system", **extra: Any) -> dict[str, Any]:
    return {"key": key, "label": label, "kind": kind, "children": [], "requests": [], **extra}


def documents_nodes(lines: Iterable[cl.CalculationLine] | None) -> list[dict[str, Any]]:
    """Block 1, then scope -> emission category -> fuel (the Evidence tree's fuels: those with a line) and the category's
    General, last. ``lines``: the engagement's lines (``Loaded.lines``); None: no fuels (a tree of the fixed nodes only)."""

    fuels = _fuels(lines)
    nodes = [_node(BLOCK_KEY, BLOCK_LABEL)]
    for scope, scope_label in cl.SCOPES:
        scope_node = _node(scope_key(scope), scope_label)
        for category, label, owner in cl.CATEGORIES:
            if owner != scope:
                continue
            category_node = _node(category, label)
            category_node["children"] = [
                *(_node(fuel_key(category, level2), name) for level2, name in fuels.get(category, {}).items()),
                _node(cl.general_target(category), cl.GENERAL_LABEL, "general")]
            scope_node["children"].append(category_node)
        nodes.append(scope_node)
    # As on the Supporting documents tab: the supporting folder closes the evidence, the unidentified documents follow.
    nodes += [_node(key, UNASSIGNED_NODES[key]) for key in (cl.SUPPORTING_UNASSIGNED, cl.BLOCK_UNASSIGNED)]
    return nodes


def _fuels(lines: Iterable[cl.CalculationLine] | None) -> dict[str, dict[str, str]]:
    """category -> {fuel id: label} of the fuels that have a line ("general" is the folder's name, never a fuel)."""

    fuels: dict[str, dict[str, str]] = {}
    for line in lines or ():
        if line.level2 != "general":
            fuels.setdefault(line.category, {}).setdefault(line.level2, line.level2_label)
    return fuels


def methodology_nodes() -> list[dict[str, Any]]:
    nodes = []
    for key, label, boxes in METHODOLOGY_SECTIONS:
        section = _node(key, label)
        section["children"] = [_node(methodology_key(box), methodology_review.BOX_LABELS[box]) for box in boxes]
        nodes.append(section)
    nodes.append(_node(methodology_key("base_year"), methodology_review.BOX_LABELS["base_year"]))
    return nodes


def verification_nodes(lines: Iterable[cl.CalculationLine] | None = None) -> list[dict[str, Any]]:
    fuels = _fuels(lines)
    nodes = []
    for scope, scope_label in cl.SCOPES:
        scope_node = _node(verification_scope_key(scope), scope_label)
        for category, label, owner in cl.CATEGORIES:
            if owner != scope:
                continue
            category_node = _node(verification_key(category), label)
            category_node["children"] = [_node(verification_key(fuel_key(category, level2)), name)
                                         for level2, name in fuels.get(category, {}).items()]
            scope_node["children"].append(category_node)
        nodes.append(scope_node)
    return nodes


def system_nodes(tab: str, lines: Iterable[cl.CalculationLine] | None = None) -> list[dict[str, Any]]:
    if tab == "documents":
        return documents_nodes(lines)
    if tab == "methodology":
        return methodology_nodes()
    return verification_nodes(lines)


def walk(nodes: Iterable[Mapping[str, Any]]) -> Iterable[Mapping[str, Any]]:
    for node in nodes:
        yield node
        yield from walk(node["children"])


def static_system_keys() -> dict[str, str]:
    """Every system node key that does not depend on the engagement's data, with its tab (the documents tab's fuel nodes
    are the ones left out: they exist only where the Evidence tree has the fuel)."""

    out: dict[str, str] = {}
    for tab in TABS:
        out[root_key(tab)] = tab
        for node in walk(system_nodes(tab)):
            out[node["key"]] = tab
    for old, new in ALIASES.items():
        out.setdefault(old, out[new])
    return out


STATIC_KEYS = static_system_keys()


def looks_like_fuel_key(key: str) -> bool:
    """A key that could be a documents-tab fuel node: ``<category>:<fuel id>`` (only the Evidence data says whether the
    fuel exists)."""

    category, _, fuel = key.partition(":")
    return category in cl.CATEGORY_LABEL and bool(fuel) and key not in STATIC_KEYS


def looks_like_verification_fuel_key(key: str) -> bool:
    return key.startswith("verification:") and looks_like_fuel_key(key.removeprefix("verification:"))


def _data_dependent_tab(key: str) -> str | None:
    """The tab of a fuel node (it exists only where the engagement has the fuel), None for anything else."""

    if looks_like_verification_fuel_key(key):
        return "verification"
    return "documents" if looks_like_fuel_key(key) else None


# --- where a request goes by default -------------------------------------------------------------
def methodology_node_of(field_id: Any) -> str | None:
    """The Methodology node of a request on a box or a row of the review: the box it sits in. None for an id that is
    neither."""

    if not isinstance(field_id, str):
        return None
    if field_id == methodology_review.BOX_REQUEST_PREFIX + methodology_review.LEGACY_BOX:
        return ALIASES["methodology:factors"]  # filed on the old combined factors box, now two boxes under Methods
    box = methodology_review.box_of_request_key(field_id) or methodology_review.box_of_field(field_id)
    return methodology_key(box) if box in methodology_review.BOX_LABELS else None


def document_default(slots: Iterable[Any], canonical_type_id: str | None, lines_by_key: Mapping[str, cl.CalculationLine],
                     ) -> str | None:
    """The documents-tab node of a document: the fuel of the line it is filed on, else its General, else Block 1, else
    the Unassigned folder it sits in; a document on none of these goes to the General of the category its type belongs
    to; None for a type no category reads."""

    targets = [s.target for s in slots]
    for target in targets:
        line = lines_by_key.get(target)
        if line is not None:
            return fuel_key(line.category, line.level2)
    for target in targets:
        if target in cl.GENERAL_TARGETS:
            return target
    if cl.BLOCK_SUMMARY in targets:
        return BLOCK_KEY
    for target in targets:
        if target in UNASSIGNED_NODES:
            return target
    category = FAMILY_CATEGORY.get(cl.record_family(canonical_type_id) or "")
    return cl.general_target(category) if category else None


@dataclass
class DocumentContext:
    """What the documents tab needs from the Evidence tree (``Loaded``): lines, and each document's slots and type."""

    lines: list[cl.CalculationLine]
    docs: Mapping[str, Any]  # document id -> evidence_tree_service.DocState

    @property
    def lines_by_key(self) -> dict[str, cl.CalculationLine]:
        return {line.key: line for line in self.lines}

    def file_name(self, document_id: Any) -> str | None:
        doc = self.docs.get(str(document_id)) if document_id else None
        name = doc.document.get("file_name") if doc is not None else None
        return str(name) if name else None


def source_of(ask: Mapping[str, Any]) -> Mapping[str, Any]:
    source = ask.get("source")
    return source if isinstance(source, Mapping) else {}


def default_tab(ask: Mapping[str, Any]) -> str:
    return "methodology" if source_of(ask).get("origin") == "methodology_row" else "documents"


def default_key(ask: Mapping[str, Any], context: DocumentContext | None) -> str:
    """The node a request without a (valid) category goes to. ``context`` is needed for the documents tab only."""

    tab = default_tab(ask)
    source = source_of(ask)
    if tab == "methodology":
        return methodology_node_of(source.get("fieldKey")) or root_key(tab)
    # A request made on a calculation line sits on that line's fuel, whether or not it names a document.
    line = context.lines_by_key.get(str(source.get("lineKey"))) if context is not None else None
    if line is not None and line.level2 != "general":
        return fuel_key(line.category, line.level2)
    doc = context.docs.get(str(source.get("documentId"))) if context is not None and source.get("documentId") else None
    if doc is None or context is None:
        return root_key(tab)
    return document_default(doc.slots, doc.canonical_type_id, context.lines_by_key) or root_key(tab)


def tab_of_key(key: str, user_tabs: Mapping[str, str]) -> str | None:
    """The sub-tab a node key is on, as far as it can be told without the Evidence data: None for a key that is on no
    tab (unknown)."""

    if key in user_tabs:
        return user_tabs[key]
    if key in STATIC_KEYS:
        return STATIC_KEYS[key]
    return _data_dependent_tab(key)


def key_of(ask: Mapping[str, Any]) -> str | None:
    value = ask.get("category")
    return value if isinstance(value, str) and value else None


# --- the tree ----------------------------------------------------------------------------------
def request_summary(ask: Mapping[str, Any], key: str | None, context: DocumentContext | None,
                    activity: Activity | None = None, names: Mapping[str, str] | None = None) -> dict[str, Any]:
    """One request as the list and the thread show it. ``activity`` (BE-6) is its replies' summary: ``status``,
    ``replyCount``, ``fileCount``, ``lastActivityAt``, ``lastReplyKind``, ``hasNewClientFile`` and the dates come from
    it. ``names``: the Setup contacts' names by id, for ``sentTo``."""

    source = source_of(ask)
    number = ask.get("requestNumber")
    act = activity or NO_ACTIVITY
    return {
        "id": ask.get("id"),
        "title": source.get("itemLabel"),
        "text": ask.get("whatIsNeeded"),
        "type": ask.get("type"),
        "state": ask.get("state"),
        "raisedBy": ask.get("raisedByName"),
        "raisedAt": ask.get("raisedAt"),
        "origin": source.get("origin"),
        "documentId": source.get("documentId"),
        **({"lineKey": source["lineKey"]} if source.get("lineKey") else {}),
        **({"inputId": source["inputId"]} if source.get("inputId") else {}),
        "fileName": context.file_name(source.get("documentId")) if context is not None else None,
        "requestNumber": number if isinstance(number, int) and not isinstance(number, bool) else None,
        "category": key,
        "status": status_of(ask, act),
        "sentTo": sent_to(ask, names),
        **dates_of(ask, act),
        "replyCount": act.reply_count,
        "fileCount": act.file_count,
        "lastActivityAt": last_activity_at(ask, act),
        "lastReplyKind": act.last_reply_kind,
        "hasNewClientFile": act.has_new_client_file,
    }


def status_counts(summaries: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    """``{all, draft, awaiting_client, awaiting_review, closed, withdrawn}`` over request summaries."""

    counts = {"all": 0, **{status: 0 for status in STATUSES}}
    for summary in summaries:
        counts["all"] += 1
        counts[summary["status"]] += 1
    return counts


def _rollup(node: dict[str, Any]) -> tuple[int, int, dict[str, int]]:
    opened = sum(1 for r in node["requests"] if r["state"] not in CLOSED_STATES)
    closed = len(node["requests"]) - opened
    counts = status_counts(node["requests"])
    for child in node["children"]:
        child_open, child_closed, child_counts = _rollup(child)
        opened, closed = opened + child_open, closed + child_closed
        counts = {k: counts[k] + child_counts[k] for k in counts}
    node["openCount"], node["closedCount"], node["statusCounts"] = opened, closed, counts
    return opened, closed, counts


def home_tab(ask: Mapping[str, Any], user_tabs: Mapping[str, str]) -> str:
    """The one sub-tab a request is shown on: that of its stored category when it can be told (a fixed node, a user
    category, a fuel-shaped key), else the one its origin implies."""

    filed = key_of(ask)
    return (tab_of_key(filed, user_tabs) if filed else None) or default_tab(ask)


def place(ask: Mapping[str, Any], tab: str, by_key: Mapping[str, Any], user_tabs: Mapping[str, str],
          context: DocumentContext | None) -> str | None:
    """The node of ``tab`` a request is on, or None when it is on another sub-tab. Always exactly one tab: a stored
    category that is unknown or stale falls to the default (when that is on this tab), else to the tab's root."""

    filed = key_of(ask)
    filed = ALIASES.get(filed, filed) if filed is not None else None
    if filed is not None and filed in by_key:
        return filed
    if home_tab(ask, user_tabs) != tab:
        return None
    key = default_key(ask, context) if default_tab(ask) == tab else root_key(tab)
    if ALIASES.get(key, key) in by_key:
        return ALIASES.get(key, key)
    return ALIASES.get(root_key(tab), root_key(tab))


def build_tree(tab: str, settings: Mapping[str, Any] | None, asks: Iterable[Mapping[str, Any]],
               context: DocumentContext | None = None,
               activity: Mapping[str, Activity] | None = None,
               names: Mapping[str, str] | None = None) -> dict[str, Any]:
    """The tree of one sub-tab: its nodes (system, then the user's), each with its requests and its counts, and the
    root (``uncategorised``: the Methodology and Verification requests no node takes; always empty on Supporting
    documents, whose unplaced requests are in its Unassigned folder). A node's ``openCount`` / ``closedCount`` include everything under it; ``requests`` are the
    requests filed on the node itself. ``context`` is required for ``documents`` (without it that tab has no fuels and
    every request falls to the root). ``activity`` is each request's replies' summary by id (BE-6): every request then
    carries its status, reply and file counts and last activity, every node and the tab ``statusCounts``, and ``tabCounts``
    gives the open count and status counts of all three sub-tabs (for the tab strip)."""

    asks = list(asks)
    activity = activity or {}
    stored = stored_categories(settings)
    user_tabs = {e["key"]: e["tab"] for e in stored}
    nodes = system_nodes(tab, context.lines if context is not None else None)
    locked = category_lock.locked_set(settings)  # BE-14: each emission category node says whether it is locked
    for node in walk(nodes):
        category = node["key"].removeprefix("verification:")
        if category in cl.CATEGORY_LABEL and node["key"] in (category, verification_key(category)):
            node["locked"] = category in locked  # type: ignore[index]
    by_key: dict[str, dict[str, Any]] = {}
    for node in walk(nodes):
        by_key[node["key"]] = node  # type: ignore[assignment]
    by_user = {e["key"]: e for e in stored}
    for entry in stored:
        if entry["tab"] != tab:
            continue
        user = _node(entry["key"], entry["label"], "user", depth=user_depth(entry, by_user))
        by_key[entry["key"]] = user
        parent_key = entry.get("parent")
        parent_key = ALIASES.get(parent_key, parent_key) if isinstance(parent_key, str) else None
        parent = by_key.get(parent_key) if isinstance(parent_key, str) else None
        (nodes if parent is None else parent["children"]).append(user)  # a parent that is gone: the top level
    root = _node(root_key(tab), ROOT_LABEL)
    by_key[root["key"]] = root

    for ask in asks:
        key = place(ask, tab, by_key, user_tabs, context)
        if key is not None:
            by_key[key]["requests"].append(
                request_summary(ask, key, context, activity.get(str(ask.get("id"))), names))

    for node in by_key.values():
        node["requests"].sort(key=lambda r: (str(r["raisedAt"] or ""), str(r["id"])))
    total_open = total_closed = 0
    for node in (*nodes, root):
        opened, closed, _counts = _rollup(node)
        total_open, total_closed = total_open + opened, total_closed + closed
    return {"tab": tab, "nodes": nodes, "uncategorised": root, "openCount": total_open, "closedCount": total_closed,
            "statusCounts": status_counts(r for n in by_key.values() for r in n["requests"]),
            "tabCounts": tab_counts(asks, user_tabs, activity)}


def tab_counts(asks: Iterable[Mapping[str, Any]], user_tabs: Mapping[str, str],
               activity: Mapping[str, Activity]) -> dict[str, dict[str, Any]]:
    """Per sub-tab: ``{openCount, closedCount, statusCounts}`` over every request of the engagement, each counted on
    its one home tab (no document needed to tell it)."""

    summaries: dict[str, list[dict[str, Any]]] = {tab: [] for tab in TABS}
    for ask in asks:
        summaries[home_tab(ask, user_tabs)].append(request_summary(ask, None, None, activity.get(str(ask.get("id")))))
    return {
        tab: {
            "openCount": sum(1 for r in found if r["state"] not in CLOSED_STATES),
            "closedCount": sum(1 for r in found if r["state"] in CLOSED_STATES),
            "statusCounts": status_counts(found),
        }
        for tab, found in summaries.items()
    }


# --- which keys are nodes, without reading a document ---------------------------------------------
FUEL_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,59}$")
ENERGY_FUELS = ("electricity", "steam", "heating", "cooling")


def catalog_fuel_ids(category: str, settings: Mapping[str, Any] | None) -> frozenset[str] | None:
    """The fuel ids a category can have, from the emission-factor reference and the engagement's own settings (the
    reviewers' lines and the renamed fuels): no document is read. None: any well-formed id (fugitive refrigerants
    are free text, so there is no list)."""

    from backend.app.reference.emission_factor_loader import default_emission_factor_reference

    if category == "fugitive":
        return None
    own = dict(settings or {})
    ids: set[str] = {line.level2 for line in cl.user_lines(own) if line.category == category}
    ids |= {k.partition(":")[2] for k in cl.stored_level2_names(own) if k.partition(":")[0] == category}
    data = default_emission_factor_reference().data
    stationary = data["stationary_combustion"]
    biomass = {cl.slug(r["fuel_type"]) for r in stationary if str(r.get("category") or "").startswith("Biomass")}
    every = {cl.slug(r["fuel_type"]) for r in stationary}
    if category == "stationary":
        ids |= every - biomass
    elif category == "biogenic":
        ids |= biomass
    elif category == "mobile":
        ids |= every | {cl.slug(r["fuel_type"]) for t in ("mobile_co2", "mobile_non_road", "mobile_on_road_gasoline",
                                                          "mobile_on_road_other") for r in data[t]}
    elif category == "purchased_energy":
        ids |= set(ENERGY_FUELS)
    ids.discard("general")
    return frozenset(ids)


def known_system_tab(key: str, settings: Mapping[str, Any] | None) -> str | None:
    """The sub-tab of a system node, None when ``key`` is not one. A fuel node counts when the reference or the engagement's
    settings know the fuel (a fuel with no evidence yet is still a fuel); the Evidence tree shows the ones with lines."""

    if key in STATIC_KEYS:
        return STATIC_KEYS[key]
    tab = _data_dependent_tab(key)
    if tab is not None:
        category, _, fuel = key.removeprefix("verification:").partition(":")
        ids = catalog_fuel_ids(category, settings)
        if FUEL_ID.match(fuel) and fuel != "general" and (ids is None or fuel in ids):
            return tab
    return None


def node_kind(key: str, stored: Iterable[Mapping[str, Any]], settings: Mapping[str, Any] | None) -> str | None:
    """"user" for one of the engagement's user categories, "system" for a node of a tab, None for anything else."""

    if any(e["key"] == key for e in stored):
        return "user"
    return "system" if known_system_tab(key, settings) is not None else None
