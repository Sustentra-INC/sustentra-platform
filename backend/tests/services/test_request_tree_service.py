"""BE-5: the Requests tree rules, without a database: a request is on exactly one sub-tab, whatever it holds."""

from __future__ import annotations

import random
from types import SimpleNamespace
from typing import Any

from backend.app.services import calculation_lines as cl
from backend.app.services import request_tree_service as rts

LINE = cl.make_line("stationary", "natural-gas", "Natural Gas", "facility", "F1", "Natural Gas at Kent",
                    created_by_user=False)


def doc(document_id: str, *targets: str) -> Any:
    return SimpleNamespace(document_id=document_id, document={"file_name": f"{document_id}.pdf"},
                           canonical_type_id="CT-S1-FUELQTY", slots=[SimpleNamespace(target=t) for t in targets])


CONTEXT = rts.DocumentContext(lines=[LINE], docs={"D1": doc("D1", LINE.key), "D2": doc("D2", "stationary:general"),
                                                  "D3": doc("D3", cl.BLOCK_SUMMARY), "D4": doc("D4", "supporting:unassigned")})
SETTINGS = {"requestCategories": [
    {"key": "cat-000000000001", "tab": "documents", "parent": None, "label": "A"},
    {"key": "cat-000000000002", "tab": "documents", "parent": "stationary", "label": "B"},
    {"key": "cat-000000000003", "tab": "methodology", "parent": "methodology:boundary", "label": "C"},
    {"key": "cat-000000000004", "tab": "verification", "parent": None, "label": "D"}]}
KEYS = ["", "nope", "root:documents", "root:methodology", "root:verification", "block:summary", "scope:s1", "stationary",
        "stationary:natural-gas", "stationary:ghost", "stationary:general", "methodology:boundary", "methodology:ghost",
        "verification:scope:s1", "verification:stationary", "cat-000000000001", "cat-000000000002", "cat-000000000003",
        "cat-000000000004", "cat-ffffffffffff", "mobile:diesel", "x" * 400, "é:ü", 5, None, ["a"], {"a": 1}, True]


def tabs_of(ask: dict[str, Any]) -> list[str]:
    return [tab for tab in rts.TABS
            if any(r["id"] == ask["id"] for n in _walk(rts.build_tree(tab, SETTINGS, [ask], CONTEXT))
                   for r in n["requests"])]


def _walk(tree: dict[str, Any]) -> list[dict[str, Any]]:
    return list(rts.walk([*tree["nodes"], tree["uncategorised"]]))


def test_every_request_is_on_exactly_one_tab_and_counted_whatever_its_stored_category() -> None:
    rng = random.Random(7)
    asks = []
    for i in range(400):
        origin = rng.choice(["workspace_document", "review_value", "data_point", "expected_item", "methodology_row", "x"])
        source = {"origin": origin, "documentId": rng.choice(["D1", "D2", "D3", "D4", "gone", None, 5]),
                  "fieldKey": rng.choice(["reporting_period", "gas:ghost", None, 3, "gwp:ab12cd"])}
        ask: dict[str, Any] = {"id": f"A{i}", "state": rng.choice(["not_yet_sent", "requested", "resolved", "withdrawn",
                                                                    "weird", None]), "source": source}
        if rng.random() < 0.9:
            ask["category"] = rng.choice(KEYS)
        if rng.random() < 0.05:
            ask["source"] = rng.choice([None, "text", 4, []])
        asks.append(ask)
    for ask in asks:
        assert len(tabs_of(ask)) == 1, ask
    trees = [rts.build_tree(tab, SETTINGS, asks, CONTEXT) for tab in rts.TABS]
    assert sum(t["openCount"] + t["closedCount"] for t in trees) == len(asks)
    placed = [r["id"] for t in trees for n in _walk(t) for r in n["requests"]]
    assert sorted(placed) == sorted(a["id"] for a in asks)


def test_default_placement_and_stale_categories_fall_to_a_node_of_the_home_tab() -> None:
    def where(**ask: Any) -> dict[str, list[str]]:
        found: dict[str, list[str]] = {}
        for tab in rts.TABS:
            for n in _walk(rts.build_tree(tab, SETTINGS, [{"id": "A", **ask}], CONTEXT)):
                if n["requests"]:
                    found[tab] = [n["key"]]
        return found

    doc_src = lambda d: {"origin": "workspace_document", "documentId": d}  # noqa: E731
    assert where(source=doc_src("D1")) == {"documents": ["stationary:natural-gas"]}
    assert where(source=doc_src("D2")) == {"documents": ["stationary:general"]}
    assert where(source=doc_src("D3")) == {"documents": ["block:summary"]}
    assert where(source=doc_src("D4")) == {"documents": ["supporting:unassigned"]}  # the tab's Unassigned
    assert where(source=doc_src("gone")) == {"documents": ["supporting:unassigned"]}
    assert where(source={"origin": "methodology_row", "fieldKey": "reporting_period"}) == {
        "methodology": ["methodology:boundary"]}
    assert where(source={"origin": "methodology_row", "fieldKey": "ghost"}) == {"methodology": ["root:methodology"]}
    stale = {"origin": "methodology_row", "fieldKey": "reporting_period"}
    assert where(source=stale, category="stationary:ghost") == {"documents": ["supporting:unassigned"]}  # not lost
    assert where(source=stale, category="cat-ffffffffffff") == {"methodology": ["methodology:boundary"]}


def test_user_categories_attach_under_system_nodes_and_an_orphan_is_shown_at_the_top() -> None:
    nodes = {n["key"]: n for n in _walk(rts.build_tree("documents", SETTINGS, [], CONTEXT))}
    assert [c["key"] for c in nodes["stationary"]["children"]][-1] == "cat-000000000002"
    assert nodes["cat-000000000002"]["depth"] == 1
    shown = rts.build_tree("documents", {"requestCategories": [
        {"key": "cat-000000000009", "tab": "documents", "parent": "stationary:gone-fuel", "label": "Orphan"}]}, [], CONTEXT)
    assert "cat-000000000009" in [n["key"] for n in shown["nodes"]]  # that fuel has no line here: top level
