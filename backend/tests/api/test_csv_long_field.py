"""A CSV with a field past the csv module's limit (131,072 characters) is a 422 on the content views, never a 500."""

from __future__ import annotations

from backend.tests.api.test_document_files import env  # noqa: F401 - the fixture


def test_a_csv_field_over_the_csv_limit_is_422(env: dict) -> None:  # noqa: F811
    body = b"a,b\n1," + b"x" * 140_000 + b"\n"
    document = env["upload"]("long.csv", body, "text/csv")
    response = env["client"].get(f"/v1/documents/{document['document_id']}/content")
    assert response.status_code == 422 and "too long" in response.json()["detail"]


def test_a_normal_csv_still_reads(env: dict) -> None:  # noqa: F811
    document = env["upload"]("ok.csv", b"a,b\n1,2\n", "text/csv")
    response = env["client"].get(f"/v1/documents/{document['document_id']}/content")
    assert response.status_code == 200 and response.json()["sheets"][0]["rows"][1]["cells"] == ["1", "2"]
