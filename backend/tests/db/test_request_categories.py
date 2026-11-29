# ruff: noqa: F811
"""BE-5: the Requests tree, request categories and moving requests.

Through the real app and Postgres, like ``test_requests`` and ``test_evidence_actions`` (documents come from the
recalculation tests' FakeStore). Org isolation, hostile labels, limits, defaults and the Evidence cache are covered.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from backend.app.services import calculation_lines as cl
from backend.app.services import request_tree_service as rts
from backend.tests.db.test_engagements import A_MEMBER, BASE, _admin, call
from backend.tests.db.test_evidence_actions import (  # noqa: F401 - `seeded` is an autouse fixture
    GAS_KENT,
    make_engagement,
    move,
    path,
    seeded,
    store,
)
from backend.tests.services.test_engagement_recalculation_service import FakeStore

GAS_NODE = "stationary:natural-gas"
CATEGORIES = "request-categories"


def tree(engagement_id: str, tab: str = "documents", token: str = "a_member") -> Any:
    return call("GET", path(engagement_id, f"requests/tree?tab={tab}"), token)


def nodes_of(engagement_id: str, tab: str = "documents") -> dict[str, dict[str, Any]]:
    """key -> node, over the whole tab (the root included)."""

    body = tree(engagement_id, tab).json()
    found: dict[str, dict[str, Any]] = {}

    def visit(node: dict[str, Any]) -> None:
        found[node["key"]] = node
        for child in node["children"]:
            visit(child)

    for node in [*body["nodes"], body["uncategorised"]]:
        visit(node)
    return found


def filed(engagement_id: str, tab: str = "documents") -> dict[str, list[str]]:
    """node key -> the ids of the requests filed on that node itself."""

    return {k: [r["id"] for r in n["requests"]] for k, n in nodes_of(engagement_id, tab).items() if n["requests"]}


def ask(engagement_id: str, ask_id: str, origin: str = "workspace_document", token: str = "a_member",
        **fields: Any) -> Any:
    source = {"origin": origin, "itemLabel": "Kent gas Jan", **fields.pop("source", {})}
    body = {"id": ask_id, "type": "missing_document", "whatIsNeeded": "The January bill", "source": source, **fields}
    return call("POST", path(engagement_id, "requests"), token, body)


def doc_ask(engagement_id: str, ask_id: str, document_id: str = "D0", origin: str = "workspace_document",
            **fields: Any) -> Any:
    done = ask(engagement_id, ask_id, origin, source={"documentId": document_id, "fieldKey": "fuel_quantity"}, **fields)
    assert done.status_code == 201, done.text
    return done


def add(engagement_id: str, label: Any = "Questions for CFO", tab: str = "documents", parent: str | None = None,
        token: str = "a_member") -> Any:
    body: dict[str, Any] = {"tab": tab, "label": label}
    if parent is not None:
        body["parentKey"] = parent
    return call("POST", path(engagement_id, CATEGORIES), token, body)


def made(engagement_id: str, label: Any = "Questions for CFO", **kw: Any) -> str:
    done = add(engagement_id, label, **kw)
    assert done.status_code == 201, done.text
    return str(done.json()["category"]["key"])


def put_in(engagement_id: str, ask_id: str, category: str, token: str = "a_member") -> Any:
    return call("POST", path(engagement_id, f"requests/{ask_id}/category"), token, {"category": category})


def events(*types: str) -> list[dict[str, Any]]:
    rows = asyncio.run(_admin(
        "SELECT event_type, actor_user_id, target_id, metadata::text AS metadata FROM audit_logs "
        "WHERE event_type = ANY($1::text[]) ORDER BY created_at, id", list(types or [
            "request_category_created", "request_category_renamed", "request_category_deleted", "request_moved"])))
    return [{**dict(r), "metadata": json.loads(r["metadata"])} for r in rows]


# --- the tree --------------------------------------------------------------------------------
def test_documents_tree_has_block_one_scopes_categories_fuels_and_a_general_last(store: FakeStore) -> None:
    engagement_id = make_engagement(store, docs=1)
    body = tree(engagement_id).json()
    assert body["tab"] == "documents" and body["uncategorised"]["key"] == "root:documents"
    assert [n["key"] for n in body["nodes"]] == ["block:summary", "scope:s1", "scope:s2", "scope:biogenic"]
    assert body["nodes"][0]["label"] == "Summary documents and workbook" and body["nodes"][0]["kind"] == "system"
    categories_ = {c["key"]: c for s in body["nodes"][1:] for c in s["children"]}
    assert set(categories_) == {key for key, _, _ in cl.CATEGORIES}
    for key, category in categories_.items():
        last = category["children"][-1]
        assert last == {"key": f"{key}:general", "label": "General", "kind": "general", "children": [],
                        "requests": [], "openCount": 0, "closedCount": 0}  # always there, even when empty
    stationary = categories_["stationary"]["children"]
    assert [(c["key"], c["label"]) for c in stationary] == [(GAS_NODE, "Natural Gas"), ("stationary:general", "General")]
    assert [n["label"] for n in body["nodes"][1]["children"]][:2] == ["Stationary combustion", "Mobile combustion"]


def test_methodology_and_verification_trees_mirror_their_tabs(store: FakeStore) -> None:
    engagement_id = make_engagement(store)
    methodology = tree(engagement_id, "methodology").json()
    assert [n["key"] for n in methodology["nodes"]][:2] == ["methodology:boundary", "methodology:gases"]
    assert methodology["nodes"][0]["label"] == "Organizational boundary"
    verification = tree(engagement_id, "verification").json()
    assert [n["key"] for n in verification["nodes"]] == [
        "verification:scope:s1", "verification:scope:s2", "verification:scope:biogenic"]
    assert [c["key"] for c in verification["nodes"][0]["children"]][:2] == [
        "verification:stationary", "verification:mobile"]
    assert tree(engagement_id, "nonsense").status_code == 422
    assert tree(engagement_id, "nonsense").json()["detail"] == "invalid_tab"
    assert call("GET", path(engagement_id, "requests/tree"), "a_member").json()["tab"] == "documents"  # the default


def test_counts_include_everything_under_a_node_and_requests_carry_the_summary_fields(store: FakeStore) -> None:
    engagement_id = make_engagement(store, docs=1)
    doc_ask(engagement_id, "A1")
    doc_ask(engagement_id, "A2")
    assert call("POST", path(engagement_id, "requests/send"), body={"askIds": ["A2"]}).status_code == 200
    assert call("POST", path(engagement_id, "requests/A2/resolve")).status_code == 200
    nodes = nodes_of(engagement_id)
    assert (nodes[GAS_NODE]["openCount"], nodes[GAS_NODE]["closedCount"]) == (1, 1)
    assert (nodes["stationary"]["openCount"], nodes["scope:s1"]["openCount"], nodes["scope:s2"]["openCount"]) == (1, 1, 0)
    assert tree(engagement_id).json()["openCount"] == 1 and tree(engagement_id).json()["closedCount"] == 1
    first, second = nodes[GAS_NODE]["requests"]
    assert first == {"id": "A1", "title": "Kent gas Jan", "text": "The January bill", "type": "missing_document",
                     "state": "not_yet_sent", "raisedBy": first["raisedBy"], "raisedAt": first["raisedAt"],
                     "fileName": "SECRET-CLIENT-TEXT-D0.pdf", "requestNumber": None, "category": GAS_NODE}
    assert first["raisedBy"] and second["state"] == "resolved" and second["requestNumber"] == 1


# --- default category ---------------------------------------------------------------------------
def test_default_category_by_origin_and_source(store: FakeStore) -> None:
    engagement_id = make_engagement(store, docs=3)
    for origin, ask_id in (("workspace_document", "WD"), ("review_value", "RV"), ("data_point", "DP")):
        doc_ask(engagement_id, ask_id, origin=origin)  # the document's fuel node
    doc_ask(engagement_id, "GONE", document_id="NO-SUCH-DOC")  # a document that is not there: the root
    assert ask(engagement_id, "EI", "expected_item").status_code == 201  # no document at all: the root
    meth = ask(engagement_id, "ignored", "methodology_row", source={"fieldKey": "reporting_period"})
    assert meth.status_code == 201, meth.text
    assert move(engagement_id, "D1", GAS_KENT, "stationary:general").status_code == 200
    doc_ask(engagement_id, "IN-GENERAL", document_id="D1")  # filed in General: General
    assert move(engagement_id, "D2", GAS_KENT, "block:summary").status_code == 200
    doc_ask(engagement_id, "IN-BLOCK1", document_id="D2")
    on = filed(engagement_id)
    assert sorted(on[GAS_NODE]) == ["DP", "RV", "WD"] and sorted(on["root:documents"]) == ["EI", "GONE"]
    assert on["stationary:general"] == ["IN-GENERAL"] and on["block:summary"] == ["IN-BLOCK1"]
    assert filed(engagement_id, "methodology") == {"methodology:boundary": ["ASK-METH-reporting_period"]}
    assert filed(engagement_id, "verification") == {}


def test_a_document_on_no_line_defaults_to_the_general_of_its_type_and_a_stale_category_to_the_default(
        store: FakeStore) -> None:
    engagement_id = make_engagement(store, docs=1)
    assert move(engagement_id, "D0", GAS_KENT, "supporting:unassigned").status_code == 200
    doc_ask(engagement_id, "UNASSIGNED")
    assert filed(engagement_id) == {"stationary:general": ["UNASSIGNED"]}
    # a request stored with a node that is not there (a fuel that was deleted) falls back to its default, at read time
    asyncio.run(_admin(
        "UPDATE workpaper_items SET payload = payload || '{\"category\": \"stationary:propane\"}'::jsonb "
        "WHERE kind = 'ask' AND item_key = 'UNASSIGNED'"))
    assert filed(engagement_id) == {"stationary:general": ["UNASSIGNED"]}
    asyncio.run(_admin(
        "UPDATE workpaper_items SET payload = payload || '{\"category\": \"root:methodology\"}'::jsonb "
        "WHERE kind = 'ask' AND item_key = 'UNASSIGNED'"))
    assert filed(engagement_id) == {} and filed(engagement_id, "methodology") == {"root:methodology": ["UNASSIGNED"]}


def test_the_evidence_cache_follows_a_move_so_the_default_follows_the_document(store: FakeStore) -> None:
    engagement_id = make_engagement(store, docs=1)
    doc_ask(engagement_id, "A1")
    assert call("GET", path(engagement_id, "evidence-tree"), "a_member").status_code == 200  # warms the cache
    assert filed(engagement_id) == {GAS_NODE: ["A1"]}
    assert move(engagement_id, "D0", GAS_KENT, "stationary:general").status_code == 200
    assert filed(engagement_id) == {"stationary:general": ["A1"]}  # not the cached fuel
    assert move(engagement_id, "D0", "stationary:general", GAS_KENT).status_code == 200
    assert filed(engagement_id) == {GAS_NODE: ["A1"]}
    assert put_in(engagement_id, "A1", "stationary:general").status_code == 200  # an explicit choice beats the default
    assert move(engagement_id, "D0", GAS_KENT, "supporting:unassigned").status_code == 200
    assert filed(engagement_id) == {"stationary:general": ["A1"]}


# --- user categories --------------------------------------------------------------------------
def test_create_rename_nest_and_list_user_categories(store: FakeStore) -> None:
    engagement_id = make_engagement(store)
    top = add(engagement_id, "  Questions   for CFO ")
    assert top.status_code == 201, top.text
    category = top.json()["category"]
    key = category["key"]
    assert key.startswith("cat-") and category == {
        "key": key, "tab": "documents", "parentKey": None, "label": "Questions for CFO", "kind": "user", "depth": 1,
        "createdBy": str(A_MEMBER), "createdAt": category["createdAt"]}
    child = made(engagement_id, "Q3", parent=key)
    nodes = nodes_of(engagement_id)
    assert nodes[key]["kind"] == "user" and nodes[key]["depth"] == 1 and [c["key"] for c in nodes[key]["children"]] == [child]
    assert nodes[child]["depth"] == 2 and nodes[child]["label"] == "Q3"
    assert [n["key"] for n in tree(engagement_id).json()["nodes"]][-1] == key  # after the system nodes
    other_tab = made(engagement_id, "Open items", tab="methodology")
    assert other_tab in nodes_of(engagement_id, "methodology") and other_tab not in nodes_of(engagement_id)
    renamed = call("PATCH", path(engagement_id, f"{CATEGORIES}/{key}"), body={"label": "CFO questions"})
    assert renamed.status_code == 200 and renamed.json()["category"]["label"] == "CFO questions"
    assert nodes_of(engagement_id)[key]["label"] == "CFO questions"
    log = events()
    assert [e["event_type"] for e in log] == ["request_category_created"] * 3 + ["request_category_renamed"]
    assert log[0]["metadata"] == {"key": key, "tab": "documents", "parent_key": None, "label": "Questions for CFO"}
    assert log[3]["metadata"] == {"key": key, "tab": "documents", "old_label": "Questions for CFO",
                                  "new_label": "CFO questions"} and log[3]["actor_user_id"] == A_MEMBER


def test_depth_three_is_refused_and_so_is_the_fifty_first_category(store: FakeStore) -> None:
    engagement_id = make_engagement(store)
    top = made(engagement_id, "L1")
    second = made(engagement_id, "L2", parent=top)
    deep = add(engagement_id, "L3", parent=second)
    assert deep.status_code == 422 and deep.json()["detail"] == "category_too_deep"
    assert add(engagement_id, "x", parent="cat-000000000000").json()["detail"] == "parent_not_found"
    assert add(engagement_id, "x", parent="stationary").json()["detail"] == "invalid_parent"  # a system node
    assert add(engagement_id, "x", tab="methodology", parent=top).json()["detail"] == "parent_tab_mismatch"
    assert add(engagement_id, "x", tab="requests").json()["detail"] == "invalid_tab"
    for i in range(48):  # two exist
        assert add(engagement_id, f"Category {i}").status_code == 201
    over = add(engagement_id, "One too many")
    assert over.status_code == 422 and over.json()["detail"] == "too_many_categories"
    assert len([k for k in nodes_of(engagement_id) if k.startswith("cat-")]) == 50
    assert len(events("request_category_created")) == 50  # nothing refused was logged


def test_labels_unicode_empty_long_and_hostile(store: FakeStore) -> None:
    engagement_id = make_engagement(store)
    for label in ("燃料 Brennstoff Écume", "Müller & Söhne \"CFO\"", "<script>alert(1)</script>", "😀 Ünïcode", "é" * 80):
        done = add(engagement_id, label)
        assert done.status_code == 201, (label, done.text)
        assert done.json()["category"]["label"] == " ".join(label.split())
    decomposed = add(engagement_id, "Café")  # NFC: stored as one character
    assert decomposed.json()["category"]["label"] == "Café"
    for bad, code in (("", "label_required"), ("   \t\n ", "label_required"), (None, "label_required"),
                      (5, "label_required"), ("x" * 200, "label_too_long"), ("x" * 81, "label_too_long"),
                      ("bad\x00name", "label_invalid"), ("tab\x07bell", "label_invalid"),
                      ("spoof‮gnp.exe", "label_invalid")):
        refused = add(engagement_id, bad)
        assert refused.status_code == 422 and refused.json()["detail"] == code, (bad, refused.text)
    assert call("POST", path(engagement_id, CATEGORIES), body={"tab": "documents"}).status_code == 422  # no label
    assert call("POST", path(engagement_id, CATEGORIES), body={"tab": "documents", "label": "x", "key": "cat-1"}
                ).status_code == 422  # not a field a client may send
    assert add(engagement_id, "x" * 3000).status_code == 422
    twice = add(engagement_id, "questions for cfo")
    again = add(engagement_id, "QUESTIONS for CFO")  # a double submit: the same name beside it
    assert twice.status_code == 201 and again.status_code == 409 and again.json()["detail"] == "category_exists"
    other = made(engagement_id, "Z")
    clash = call("PATCH", path(engagement_id, f"{CATEGORIES}/{other}"), body={"label": "Questions for CFO"})
    assert clash.status_code == 409 and clash.json()["detail"] == "category_exists"
    for bad in ("", "y" * 81):
        assert call("PATCH", path(engagement_id, f"{CATEGORIES}/{other}"), body={"label": bad}).status_code == 422
    same = call("PATCH", path(engagement_id, f"{CATEGORIES}/{other}"), body={"label": "Z"})
    assert same.status_code == 200 and not [e for e in events("request_category_renamed")]  # nothing changed


def test_deleting_a_category_moves_its_requests_to_uncategorised_and_never_deletes_them(store: FakeStore) -> None:
    engagement_id = make_engagement(store, docs=1)
    top = made(engagement_id, "Questions for CFO")
    child = made(engagement_id, "Q3", parent=top)
    for ask_id, where in (("IN-TOP", top), ("IN-CHILD", child), ("ELSEWHERE", GAS_NODE)):
        doc_ask(engagement_id, ask_id, category=where)
    assert call("POST", path(engagement_id, "requests/send"), body={"askIds": ["IN-TOP"]}).status_code == 200
    assert call("POST", path(engagement_id, "requests/IN-TOP/resolve")).status_code == 200  # a closed one moves too
    assert filed(engagement_id) == {top: ["IN-TOP"], child: ["IN-CHILD"], GAS_NODE: ["ELSEWHERE"]}
    deleted = call("DELETE", path(engagement_id, f"{CATEGORIES}/{top}"))
    assert deleted.status_code == 200, deleted.text
    assert deleted.json() == {"deleted": [top, child], "movedRequests": 2, "movedTo": "root:documents",
                              "message": "2 requests were moved to Uncategorised."}
    assert sorted(filed(engagement_id)["root:documents"]) == ["IN-CHILD", "IN-TOP"]
    assert filed(engagement_id)[GAS_NODE] == ["ELSEWHERE"]
    assert top not in nodes_of(engagement_id) and child not in nodes_of(engagement_id)
    items = call("GET", path(engagement_id, "workpaper-items?kind=ask"), "a_member").json()["items"]
    assert sorted(i["item_key"] for i in items) == ["ELSEWHERE", "IN-CHILD", "IN-TOP"]  # all still there
    assert {i["item_key"]: i["payload"]["state"] for i in items}["IN-TOP"] == "resolved"
    [event] = events("request_category_deleted")
    assert event["metadata"] == {"key": top, "tab": "documents", "label": "Questions for CFO",
                                 "deleted_keys": [top, child], "moved_requests": 2, "moved_to": "root:documents"}
    empty = made(engagement_id, "Empty")
    answer = call("DELETE", path(engagement_id, f"{CATEGORIES}/{empty}")).json()
    assert answer["movedRequests"] == 0 and answer["message"] == "No requests were in it."
    assert call("DELETE", path(engagement_id, f"{CATEGORIES}/{empty}")).status_code == 404  # a double submit
    one = made(engagement_id, "One")
    assert put_in(engagement_id, "ELSEWHERE", one).status_code == 200
    assert call("DELETE", path(engagement_id, f"{CATEGORIES}/{one}")).json()["message"] == (
        "1 request was moved to Uncategorised.")


def test_system_nodes_cannot_be_renamed_or_deleted(store: FakeStore) -> None:
    engagement_id = make_engagement(store, docs=1)
    for key in ("block:summary", "scope:s1", "stationary", GAS_NODE, "stationary:general", "root:documents",
                "methodology:boundary", "verification:scope:s1", "verification:stationary", "root:verification"):
        renamed = call("PATCH", path(engagement_id, f"{CATEGORIES}/{key}"), body={"label": "Mine"})
        assert renamed.status_code == 409 and renamed.json()["detail"] == "system_category", key
        deleted = call("DELETE", path(engagement_id, f"{CATEGORIES}/{key}"))
        assert deleted.status_code == 409 and deleted.json()["detail"] == "system_category", key
    for key in ("cat-000000000000", "stationary:propane", "nothing", "a" * 300):  # not nodes at all
        assert call("PATCH", path(engagement_id, f"{CATEGORIES}/{key}"), body={"label": "x"}).status_code == 404, key
        assert call("DELETE", path(engagement_id, f"{CATEGORIES}/{key}")).status_code == 404, key
    assert events() == []


# --- moving a request --------------------------------------------------------------------------
def test_move_a_request_in_any_state_audited_and_a_move_to_the_same_place_is_nothing(store: FakeStore) -> None:
    engagement_id = make_engagement(store, docs=1)
    mine = made(engagement_id, "Questions for CFO")
    for ask_id in ("NOT-SENT", "SENT", "DONE", "GONE"):
        doc_ask(engagement_id, ask_id)
    assert call("POST", path(engagement_id, "requests/send"), body={"askIds": ["SENT", "DONE"]}).status_code == 200
    assert call("POST", path(engagement_id, "requests/DONE/resolve")).status_code == 200
    assert call("POST", path(engagement_id, "requests/GONE/withdraw"), body={"reason": "dup"}).status_code == 200
    before = call("GET", path(engagement_id, "workpaper-items?kind=ask"), "a_member").json()["items"]
    for ask_id in ("NOT-SENT", "SENT", "DONE", "GONE"):
        moved = put_in(engagement_id, ask_id, mine)
        assert moved.status_code == 200, (ask_id, moved.text)
        assert moved.json()["category"] == mine and moved.json()["id"] == ask_id
    assert sorted(filed(engagement_id)[mine]) == ["DONE", "GONE", "NOT-SENT", "SENT"]
    after = {i["item_key"]: i["payload"] for i in call("GET", path(engagement_id, "workpaper-items?kind=ask"),
                                                        "a_member").json()["items"]}
    for old in before:  # only the category changed: state, numbers and history are as they were
        assert {k: v for k, v in after[old["item_key"]].items() if k != "category"} == old["payload"]
    assert len(events("request_moved")) == 4
    event = events("request_moved")[0]
    assert event["metadata"]["to"] == mine and event["metadata"]["from"] is None and event["actor_user_id"] == A_MEMBER
    assert put_in(engagement_id, "SENT", mine).status_code == 200 and len(events("request_moved")) == 4
    assert put_in(engagement_id, "SENT", "stationary:general").status_code == 200  # a General, a root, another tab
    assert put_in(engagement_id, "SENT", "root:documents").status_code == 200
    assert put_in(engagement_id, "SENT", "methodology:gases").status_code == 200
    assert "SENT" in filed(engagement_id, "methodology")["methodology:gases"] and "SENT" not in sum(
        filed(engagement_id).values(), [])
    assert put_in(engagement_id, "SENT", GAS_NODE).status_code == 200


def test_move_to_a_node_that_does_not_exist_is_422_and_missing_requests_are_404(store: FakeStore) -> None:
    engagement_id = make_engagement(store, docs=1)
    doc_ask(engagement_id, "A1")
    other = made(engagement_id, "Gone soon")
    assert call("DELETE", path(engagement_id, f"{CATEGORIES}/{other}")).status_code == 200
    for bad in ("nowhere", "stationary:propane", other, "cat-000000000000", "root:other", "x" * 300, " ", "a b"):
        refused = put_in(engagement_id, "A1", bad)
        assert refused.status_code == 422 and refused.json()["detail"] == "invalid_category", (bad, refused.text)
    assert call("POST", path(engagement_id, "requests/A1/category"), body={}).status_code == 422
    assert call("POST", path(engagement_id, "requests/A1/category"), body={"category": "root:documents", "x": 1}
                ).status_code == 422
    assert put_in(engagement_id, "NOPE", "root:documents").status_code == 404
    assert put_in(engagement_id, "bad id!", "root:documents").status_code == 404
    assert events("request_moved") == []
    assert "category" not in call("GET", path(engagement_id, "workpaper-items?kind=ask")).json()["items"][0]["payload"]


def test_create_a_request_under_a_category_validated_against_the_tree(store: FakeStore) -> None:
    engagement_id = make_engagement(store, docs=1)
    mine = made(engagement_id, "Questions for CFO")
    done = doc_ask(engagement_id, "A1", category=mine)
    assert done.json()["category"] == mine and filed(engagement_id) == {mine: ["A1"]}
    for ask_id, where in (("A2", GAS_NODE), ("A3", "methodology:boundary")):
        assert doc_ask(engagement_id, ask_id, category=where).json()["category"] == where
    refused = ask(engagement_id, "A4", source={"documentId": "D0"}, category="nowhere")
    assert refused.status_code == 422 and refused.json()["detail"] == "invalid_category"
    assert ask(engagement_id, "A5", source={"documentId": "D0"}, category="").status_code == 422
    meth = ask(engagement_id, "x", "methodology_row", source={"fieldKey": "reporting_period"}, category=mine)
    assert meth.status_code == 201 and meth.json()["category"] == mine
    assert "category" not in doc_ask(engagement_id, "A6").json()  # none given: nothing stored, the default at read time
    assert [i["item_key"] for i in call("GET", path(engagement_id, "workpaper-items?kind=ask")).json()["items"]
            if i["item_key"] == "A4"] == []


def test_a_stale_save_cannot_overwrite_a_requests_category_and_setup_cannot_touch_the_categories(
        store: FakeStore) -> None:
    engagement_id = make_engagement(store, docs=1)
    mine = made(engagement_id, "Questions for CFO")
    payload = doc_ask(engagement_id, "A1", category=mine).json()
    stale = call("PUT", path(engagement_id, "workpaper-items/ask/A1"), body={"payload": {**payload, "category": "root:documents"}})
    assert stale.status_code == 200 and stale.json()["payload"]["category"] == mine
    plain = {k: v for k, v in payload.items() if k != "category"}
    assert call("PUT", path(engagement_id, "workpaper-items/ask/A1"), body={"payload": plain}).json()["payload"][
        "category"] == mine
    saved = call("PATCH", f"{BASE}/{engagement_id}", body={"settings": {
        "facilities": [{"facilityId": "F1", "name": "Kent Cannery"}],
        "requestCategories": [{"key": "cat-aaaaaaaaaaaa", "tab": "documents", "parent": None, "label": "Injected"}]}})
    assert saved.status_code == 200, saved.text
    nodes = nodes_of(engagement_id)
    assert mine in nodes and "cat-aaaaaaaaaaaa" not in nodes  # Setup neither wrote nor dropped them
    again = call("PATCH", f"{BASE}/{engagement_id}", body={"settings": {"facilities": []}})
    assert again.status_code == 200 and mine in nodes_of(engagement_id)


# --- access -----------------------------------------------------------------------------------
def test_another_org_gets_404_everywhere_and_nothing_is_written(store: FakeStore) -> None:
    engagement_id = make_engagement(store, docs=1)
    mine = made(engagement_id, "Questions for CFO")
    doc_ask(engagement_id, "A1")
    assert tree(engagement_id, token="b_member").status_code == 404
    assert tree(engagement_id, "methodology", token="b_member").status_code == 404
    assert add(engagement_id, "Theirs", token="b_member").status_code == 404
    assert call("PATCH", path(engagement_id, f"{CATEGORIES}/{mine}"), "b_member", {"label": "x"}).status_code == 404
    assert call("DELETE", path(engagement_id, f"{CATEGORIES}/{mine}"), "b_member").status_code == 404
    assert put_in(engagement_id, "A1", mine, token="b_member").status_code == 404
    assert ask(engagement_id, "B1", token="b_member", category=mine).status_code == 404
    assert tree(engagement_id, token="a_admin").status_code == 200  # the same org's other member
    assert [k for k in nodes_of(engagement_id) if k.startswith("cat-")] == [mine]
    assert filed(engagement_id) == {GAS_NODE: ["A1"]} and len(events()) == 1
    unknown = "00000000-0000-0000-0000-000000000000"
    assert tree(unknown).status_code == 404 and add(unknown).status_code == 404
    assert call("GET", path(engagement_id, "requests/tree?tab=documents"), None).status_code == 401


def test_an_archived_engagement_still_shows_its_tree_but_takes_no_changes(store: FakeStore) -> None:
    engagement_id = make_engagement(store, docs=1)
    mine = made(engagement_id, "Questions for CFO")
    doc_ask(engagement_id, "A1")
    assert call("PATCH", f"{BASE}/{engagement_id}", body={"status": "archived"}).status_code == 200
    assert tree(engagement_id).status_code == 200 and mine in nodes_of(engagement_id)
    assert add(engagement_id, "More").status_code == 409
    assert call("PATCH", path(engagement_id, f"{CATEGORIES}/{mine}"), body={"label": "x"}).status_code == 409
    assert call("DELETE", path(engagement_id, f"{CATEGORIES}/{mine}")).status_code == 409
    assert put_in(engagement_id, "A1", mine).status_code == 409
    assert len(events()) == 1


def test_a_corrupt_stored_category_list_never_breaks_the_page(store: FakeStore) -> None:
    engagement_id = make_engagement(store)
    asyncio.run(_admin(
        "UPDATE engagements SET settings = settings || $1::jsonb WHERE id = $2::uuid",
        json.dumps({"requestCategories": [
            "junk", {"key": 5}, {"key": "cat-aaaaaaaaaaaa", "tab": "nope", "label": "x"},
            {"key": "cat-bbbbbbbbbbbb", "tab": "documents", "parent": "cat-missing000", "label": "orphan"},
            {"key": "cat-cccccccccccc", "tab": "documents", "parent": None, "label": "   "},
            {"key": "cat-dddddddddddd", "tab": "documents", "parent": None, "label": "Fine"}]}), engagement_id))
    assert [k for k in nodes_of(engagement_id) if k.startswith("cat-")] == ["cat-dddddddddddd"]
    assert rts.stored_categories({"requestCategories": "not a list"}) == []
    assert rts.stored_categories(None) == []
