"""PRO-84 and the 24 Dec sheet's row names (B5, B18, B20, B22, B25, D20). Only the words change: every id stays."""

from __future__ import annotations

from backend.app.services import methodology_review as rules


def test_rows_read_as_the_sheet_words_them() -> None:
    labels = {f["field_id"]: f["label"] for f in rules.CATALOG}
    assert labels["consolidation_approach"] == "Organizational boundary approach"
    assert labels["exclusion:inventory"] == (
        "Facilities, operations and/or emissions sources excluded from this inventory")
    assert labels["exclusion:materiality"] == "Sources excluded based on the materiality threshold"
    assert labels["calculation:process"] == "Process-specific calculations, including tools or models used"
    assert labels["gwp"] == "GWP source"
    assert dict(rules.GROUPS)["gwp"] == "GWP source"


def test_the_gwp_column_is_the_assessment_report_on_the_fixed_row_and_an_added_one() -> None:
    for field in (rules.catalog_field("gwp"), rules.row_field("gwp:abcd1234")):
        assert field is not None
        assert {p["key"]: p["label"] for p in field["parts"]}["set"] == "Assessment report"
