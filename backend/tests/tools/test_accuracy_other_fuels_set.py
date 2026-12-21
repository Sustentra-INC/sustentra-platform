"""The fictional other-fuels set for ``ai_first_compare``: it builds outside the repository, the key names only files
the set has, the rules read none of it wrongly, and every document is one the other-fuels spec reads. No AI call."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.tools.accuracy import ai_first_compare as cmp
from backend.tools.accuracy import other_fuels_set as ofs


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("other-fuels")
    ofs.build(out)
    return out


def test_the_key_and_the_documents_match(built: Path) -> None:
    key = cmp.read_key(built / "key.csv")
    files = {p.name for p in (built / "documents").iterdir()}
    assert set(key) == files and len(files) >= 8
    assert {row.document_type for rows in key.values() for row in rows} == {"other_fuels"}
    assert all(row.quantity is not None and row.unit in {"gal", "L"} for rows in key.values() for row in rows)
    assert {Path(f).suffix for f in files} == {".pdf", ".csv", ".xlsx"}


def test_the_free_run_plans_every_document_for_the_other_fuels_spec(built: Path, tmp_path: Path,
                                                                    capsys: pytest.CaptureFixture[str]) -> None:
    assert cmp.main([str(built / "documents"), str(built / "key.csv"), "--out", str(tmp_path / "out")]) == 0
    printed = capsys.readouterr()
    assert "would read 8 documents AI-first" in printed.err and "No AI call made" in printed.err
    assert "rules: correct 100.0%" in printed.out  # what the rules read is right; they miss some, never misread
    assert "AI cost $0.0000" in printed.out


def test_the_builder_refuses_the_repository() -> None:
    inside = Path(__file__).resolve().parent / "out-should-not-exist"
    with pytest.raises(SystemExit):
        ofs.main([str(inside)])
    assert not inside.exists()


def test_the_key_names_each_row_s_fuel_and_a_wrong_fuel_with_the_right_gallons_is_wrong(built: Path) -> None:
    key = cmp.read_key(built / "key.csv")
    assert all(row.fuel for rows in key.values() for row in rows)
    rows = key["fuel_table_harbor_campus.pdf"]
    assert [r.fuel for r in rows] == ["propane", "diesel", "propane"]

    def record(row: cmp.KeyRow, fuel: str) -> dict[str, dict[str, object]]:
        return {"service_period_start": {"normalized_value": row.start}, "service_period_end": {"normalized_value": row.end},
                "activity_quantity": {"normalized_value": float(row.quantity or 0), "raw_value": str(row.quantity),
                                      "unit": row.unit, "validation_flags": []},
                "activity_unit": {"raw_value": row.unit, "normalized_value": row.unit},
                "fuel_type": {"normalized_value": fuel, "raw_value": fuel, "validation_flags": []}}

    right = cmp.Reading(records=[record(rows[0], "propane"), record(rows[1], "diesel"), record(rows[2], "propane")])
    score, _ = cmp.score_document(rows, right, "t.pdf", "ai_first")
    assert score.fields["fuel_type"] == {cmp.MATCH: 3} and score.fields["activity_quantity"] == {cmp.MATCH: 3}
    swapped = cmp.Reading(records=[record(rows[0], "propane"), record(rows[1], "propane"), record(rows[2], "propane")])
    score, cells = cmp.score_document(rows, swapped, "t.pdf", "ai_first")
    assert score.fields["fuel_type"] == {cmp.MATCH: 2, cmp.WRONG: 1} and score.fields["activity_quantity"] == {cmp.MATCH: 3}
    assert score.silent_wrong["fuel_type"] == 1
    grade = cmp.Reading(records=[record(rows[0], "propane"), record(rows[1], "diesel"), record(rows[2], "propane")])
    oil = cmp.read_key(built / "key.csv")["diesel_invoice_lakeside.pdf"][1]
    assert oil.fuel == "fuel_oil"
    got, _ = cmp.score_document([oil], cmp.Reading(records=[record(oil, "distillate_fuel_oil_no_2")]), "d.pdf", "r")
    assert got.fields["fuel_type"] == {cmp.MATCH: 1}  # the rules' grade is the same fuel-oil family
    assert grade is not None


def test_a_key_with_no_fuel_column_scores_no_fuel(tmp_path: Path) -> None:
    path = tmp_path / "k.csv"
    path.write_text("file,record_index,document_type,service_period_start,service_period_end,activity_quantity,unit,"
                    "facility_or_service_address,account_number,meter_number,notes\n"
                    "a.pdf,1,natural_gas,2025-01-01,2025-01-31,1840,therm,,,,\n", encoding="utf-8")
    row = cmp.read_key(path)["a.pdf"][0]
    assert row.fuel == "" and cmp.field_outcome("fuel_type", row, {"fuel_type": {"normalized_value": "diesel"}}) is None
