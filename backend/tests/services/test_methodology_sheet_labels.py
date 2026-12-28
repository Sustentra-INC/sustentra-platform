"""PRO-84 and the 24 Dec sheet's row names (B5, B18, B20, B22, B25, D20). Only the words change: every id stays."""

from __future__ import annotations

from backend.app.services import methodology_review as rules


def test_the_approach_row_is_the_organizational_boundary_approach() -> None:
    labels = {f["field_id"]: f["label"] for f in rules.CATALOG}
    assert labels["consolidation_approach"] == "Organizational boundary approach"
