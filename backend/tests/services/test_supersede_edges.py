"""DA-8: a replacement is read from either side, and a bad claim never takes documents out of the totals."""

from __future__ import annotations

from backend.app.services.evidence_tree_service import superseded_by
from backend.app.services.reviewed_evidence import set_aside_reason, supersede_edges, superseded_ids


def rel(kind: str, other: str) -> dict:
    return {"relationships": [{"kind": kind, "otherDocumentId": other}]}


def test_the_newer_document_naming_the_old_one_and_the_old_one_naming_the_newer_mean_the_same() -> None:
    from_new = {"NEW": rel("supersedes", "OLD")}
    from_old = {"OLD": rel("superseded_by", "NEW")}
    assert supersede_edges(from_new) == supersede_edges(from_old) == {"OLD": "NEW"}
    assert superseded_ids(from_old) == {"OLD"} and superseded_by(from_old) == {"OLD": "NEW"}
    assert set_aside_reason(from_old, "OLD", superseded_ids(from_old)) == "superseded"
    assert set_aside_reason(from_old, "NEW", superseded_ids(from_old)) is None


def test_both_sides_written_at_once_is_one_replacement() -> None:
    both = {"NEW": rel("supersedes", "OLD"), "OLD": rel("superseded_by", "NEW")}
    assert supersede_edges(both) == {"OLD": "NEW"}


def test_a_document_naming_itself_or_two_replacing_each_other_leave_everything_counted() -> None:
    assert supersede_edges({"A": rel("supersedes", "A"), "B": rel("superseded_by", "B")}) == {}
    mutual = {"A": rel("supersedes", "B"), "B": rel("supersedes", "A")}
    assert supersede_edges(mutual) == {} and superseded_ids(mutual) == set()
    crossed = {"A": rel("supersedes", "B"), "B": rel("superseded_by", "A")}  # A replaces B and B is replaced by A: fine
    assert supersede_edges(crossed) == {"B": "A"}
    loop = {"A": rel("supersedes", "B"), "B": rel("supersedes", "C"), "C": rel("supersedes", "A")}
    assert supersede_edges(loop) == {}


def test_a_chain_is_kept_and_two_candidates_pick_the_first_in_sorted_order() -> None:
    chain = {"B": rel("supersedes", "A"), "C": rel("supersedes", "B")}
    assert supersede_edges(chain) == {"A": "B", "B": "C"}
    two = {"Z": rel("supersedes", "OLD"), "M": rel("supersedes", "OLD")}
    assert supersede_edges(two) == {"OLD": "M"}


def test_hostile_relationships_are_ignored() -> None:
    hostile = {
        "A": {"relationships": [None, 7, "x", {"kind": "supersedes"}, {"kind": "supersedes", "otherDocumentId": ""},
                                {"kind": "weird", "otherDocumentId": "B"}, {"otherDocumentId": "B"}]},
        "B": {"relationships": "junk"},
        "C": {"relationships": 7},
        "D": {},
        "電気": rel("superseded_by", "Müller ☃"),
    }
    assert supersede_edges(hostile) == {"電気": "Müller ☃"}
    assert set_aside_reason(hostile, "C", superseded_ids(hostile)) is None


def test_a_replacement_that_is_withdrawn_or_a_duplicate_replaces_nothing() -> None:
    withdrawn = {"OLD": rel("superseded_by", "NEW"), "NEW": {"disposition": "withdrawn"}}
    assert supersede_edges(withdrawn) == {} and superseded_ids(withdrawn) == set()
    assert set_aside_reason(withdrawn, "OLD", superseded_ids(withdrawn)) is None  # OLD counts again
    assert set_aside_reason(withdrawn, "NEW", superseded_ids(withdrawn)) == "withdrawn"
    duplicate = {"NEW": {"relationships": [{"kind": "supersedes", "otherDocumentId": "OLD"},
                                           {"kind": "duplicate", "otherDocumentId": "X"}]}}
    assert supersede_edges(duplicate) == {}
    live = {"NEW": rel("supersedes", "OLD"), "OLD": {"disposition": "withdrawn"}}  # the old one withdrawn: edge stays
    assert supersede_edges(live) == {"OLD": "NEW"}
