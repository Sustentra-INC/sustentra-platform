"""B6: exact copies at upload (in-memory stores) and the derived decisions that set them aside. No database."""

from __future__ import annotations

from pathlib import Path

from backend.app.repositories.document_repository import InMemoryDocumentRepository
from backend.app.services.document_upload_service import DocumentUploadService
from backend.app.services.local_storage_service import LocalStorageService
from backend.app.services.reviewed_evidence import add_exact_copies, exact_copies, set_aside_reason, superseded_ids

BILL = b"Total Usage: 804 MMBtu\nService Period: 07/01/2025 - 07/31/2025\n"
OTHER = b"Total Usage: 790 MMBtu\nService Period: 08/01/2025 - 08/31/2025\n"


def service(tmp_path: Path) -> DocumentUploadService:
    return DocumentUploadService(storage_service=LocalStorageService(tmp_path), document_repository=InMemoryDocumentRepository())


def upload(svc: DocumentUploadService, engagement: str, name: str, content: bytes = BILL, org: str = "org-a", **extra: str) -> dict:
    return svc.upload_document(engagement_id=engagement, file_name=name, content=content, mime_type="text/plain",
                               document_role="source_evidence", uploaded_by="u@x.test", org_id=org, **extra)


def test_the_first_upload_is_the_original_and_every_later_identical_one_is_its_copy(tmp_path: Path) -> None:
    svc = service(tmp_path)
    first = upload(svc, "ENG-1", "FresnoDC_Gas_2025-07.pdf", batch_id="batch-1")
    second = upload(svc, "ENG-1", "EDGE_duplicate_Fresno_gas_bill_July_copy.pdf", batch_id="batch-1")  # same batch
    third = upload(svc, "ENG-1", "again.pdf", batch_id="batch-2")  # a later batch
    assert first["exact_duplicate_of"] is None and len(first["content_sha256"]) == 64
    assert second["exact_duplicate_of"] == first["document_id"] == third["exact_duplicate_of"]
    assert exact_copies(svc.list_documents("ENG-1")) == {second["document_id"]: first["document_id"],
                                                         third["document_id"]: first["document_id"]}


def test_one_changed_byte_is_not_a_copy(tmp_path: Path) -> None:
    svc = service(tmp_path)
    upload(svc, "ENG-1", "a.pdf")
    assert upload(svc, "ENG-1", "b.pdf", BILL + b" ")["exact_duplicate_of"] is None
    assert upload(svc, "ENG-1", "c.pdf", OTHER)["exact_duplicate_of"] is None


def test_the_same_bytes_in_another_engagement_or_organization_are_independent(tmp_path: Path) -> None:
    svc = service(tmp_path)
    upload(svc, "ENG-1", "a.pdf")
    assert upload(svc, "ENG-2", "a.pdf")["exact_duplicate_of"] is None  # another engagement
    assert upload(svc, "ENG-1", "a.pdf", org="org-b")["exact_duplicate_of"] is None  # another organization


def test_a_part_split_off_a_file_is_never_marked_a_copy(tmp_path: Path) -> None:
    svc = service(tmp_path)
    parent = upload(svc, "ENG-1", "bundle.pdf")
    part = upload(svc, "ENG-1", "bundle_pages_1-1.pdf", parent_document_id=parent["document_id"])
    assert part["exact_duplicate_of"] is None and part["content_sha256"] is None


def test_a_copy_is_set_aside_as_a_duplicate_of_a_live_original() -> None:
    decisions = add_exact_copies({}, {"copy": "orig"})
    assert set_aside_reason(decisions, "copy", superseded_ids(decisions)) == "duplicate"
    assert set_aside_reason(decisions, "orig", superseded_ids(decisions)) is None
    assert decisions["copy"]["relationships"] == [{"kind": "duplicate", "otherDocumentId": "orig", "exact": True}]


def test_a_reviewers_own_decision_for_the_copy_is_kept_and_nothing_is_changed_in_place() -> None:
    stored = {"copy": {"documentId": "copy", "note": "client sent it twice", "relationships": [
        {"kind": "supersedes", "otherDocumentId": "x"}]}}
    out = add_exact_copies(stored, {"copy": "orig"})
    assert out["copy"]["note"] == "client sent it twice" and len(out["copy"]["relationships"]) == 2
    assert stored["copy"]["relationships"] == [{"kind": "supersedes", "otherDocumentId": "x"}]  # the saved decision
    assert add_exact_copies(stored, {}) is stored


def test_a_not_duplicate_relationship_on_the_copy_restores_it() -> None:
    from backend.app.services.reviewed_evidence import NOT_DUPLICATE

    decisions = add_exact_copies({"copy": {"relationships": [{"kind": NOT_DUPLICATE, "otherDocumentId": "orig"}]}},
                                 {"copy": "orig", "other": "orig"})
    assert set_aside_reason(decisions, "copy", superseded_ids(decisions)) is None  # restored
    assert set_aside_reason(decisions, "other", superseded_ids(decisions)) == "duplicate"  # another copy: still aside


def reason(decisions: dict, document_id: str) -> str | None:
    return set_aside_reason(decisions, document_id, superseded_ids(decisions))


def test_a_withdrawn_original_does_not_take_its_copy_with_it() -> None:
    # X uploaded, X withdrawn, then the same bytes uploaded as Y; or Y exists and X is withdrawn afterwards: one counts
    decisions = add_exact_copies({"X": {"disposition": "withdrawn"}}, {"Y": "X"})
    assert reason(decisions, "X") == "withdrawn" and reason(decisions, "Y") is None


def test_exactly_one_live_document_of_a_group_counts() -> None:
    copies = {"Y": "X", "Z": "X"}
    live = lambda d: [i for i in ("X", "Y", "Z") if reason(d, i) is None]  # noqa: E731
    assert live(add_exact_copies({}, copies)) == ["X"]
    assert live(add_exact_copies({"X": {"disposition": "withdrawn"}}, copies)) == ["Y"]
    both = add_exact_copies({"X": {"disposition": "withdrawn"}, "Y": {"disposition": "withdrawn"}}, copies)
    assert live(both) == ["Z"]
    everything = {i: {"disposition": "withdrawn"} for i in ("X", "Y", "Z")}
    assert add_exact_copies(everything, copies) is not None and live(add_exact_copies(everything, copies)) == []
    # the original comes back: it counts again and the copies go back aside
    assert live(add_exact_copies({"X": {"disposition": "active"}}, copies)) == ["X"]
    # a copy set aside as the duplicate of the counting one names that one
    rels = add_exact_copies({"X": {"disposition": "withdrawn"}}, copies)["Z"]["relationships"]
    assert rels == [{"kind": "duplicate", "otherDocumentId": "Y", "exact": True}]


def test_a_failed_check_leaves_no_bytes_behind(tmp_path: Path) -> None:
    from backend.app.repositories.document_repository import OriginalTaken

    class Racing(InMemoryDocumentRepository):
        def save(self, document):  # type: ignore[no-untyped-def]
            raise OriginalTaken

    storage = LocalStorageService(tmp_path)
    svc = DocumentUploadService(storage_service=storage, document_repository=Racing())
    try:
        upload(svc, "ENG-1", "a.pdf")
    except RuntimeError:
        pass
    else:
        raise AssertionError("expected the upload to fail")
    assert [p for p in tmp_path.rglob("*") if p.is_file()] == []


def test_a_failed_file_is_never_the_original_of_the_same_bytes_sent_again(tmp_path: Path) -> None:
    svc = service(tmp_path)
    failed = upload(svc, "ENG-1", "a.pdf")
    svc.update_processing_status(failed["document_id"], "failed")  # failed before uploads were marked discarded
    again = upload(svc, "ENG-1", "a.pdf")
    assert again["exact_duplicate_of"] is None
    assert exact_copies(svc.list_documents("ENG-1")) == {failed["document_id"]: again["document_id"]}
    assert upload(svc, "ENG-1", "a.pdf")["exact_duplicate_of"] == again["document_id"]
