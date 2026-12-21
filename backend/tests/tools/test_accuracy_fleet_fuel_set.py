"""The fictional fleet fuel set for ``ai_first_compare``: it builds outside the repository, the key names only files the
set has, the rules read every purchase of it right (rows on one day included), and every document is one the
``fleet_fuel`` spec reads. Many same-day rows pair by vehicle and quantity. No AI call."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.tools.accuracy import ai_first_compare as cmp
from backend.tools.accuracy import fleet_fuel_set as ffs


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("fleet-fuel")
    ffs.build(out)
    return out


def test_the_key_and_the_documents_match(built: Path) -> None:
    key = cmp.read_key(built / "key.csv")
    files = {p.name for p in (built / "documents").iterdir()}
    assert set(key) == files and len(files) >= 4
    assert {row.document_type for rows in key.values() for row in rows} == {"fleet_fuel"}
    assert all(row.quantity is not None and row.unit in {"gal", "L"} for rows in key.values() for row in rows)
    assert all(row.date and row.vehicle and row.fuel and not row.start and not row.end for rows in key.values() for row in rows)
    assert {Path(f).suffix for f in files} == {".pdf", ".csv", ".xlsx"}


def test_the_free_run_plans_every_document_for_the_fleet_fuel_spec(built: Path, tmp_path: Path,
                                                                   capsys: pytest.CaptureFixture[str]) -> None:
    assert cmp.main([str(built / "documents"), str(built / "key.csv"), "--out", str(tmp_path / "out")]) == 0
    printed = capsys.readouterr()
    assert "would read 4 documents AI-first" in printed.err and "No AI call made" in printed.err
    assert "rules: correct 100.0%" in printed.out  # what the rules read is right; they miss a vehicle id, never misread
    assert "AI cost $0.0000" in printed.out
    fields = (tmp_path / "out" / "fields.csv").read_text(encoding="utf-8")
    assert ",rules,transaction_date,match," in fields and ",rules,vehicle_or_equipment_id,match," in fields


def test_the_builder_refuses_the_repository() -> None:
    inside = Path(__file__).resolve().parent / "out-should-not-exist"
    with pytest.raises(SystemExit):
        ffs.main([str(inside)])
    assert not inside.exists()


def _record(date: str, vehicle: str, quantity: str, unit: str = "gal", fuel: str = "diesel") -> dict[str, dict[str, object]]:
    return {"transaction_date": {"normalized_value": date}, "vehicle_or_equipment_id": {"normalized_value": vehicle},
            "activity_quantity": {"normalized_value": float(quantity), "raw_value": quantity, "unit": unit,
                                  "validation_flags": []},
            "activity_unit": {"raw_value": unit, "normalized_value": unit},
            "fuel_type": {"normalized_value": fuel, "raw_value": fuel, "validation_flags": []}}


def test_many_same_day_rows_pair_by_vehicle_then_quantity_and_identical_rows_pair_in_order(built: Path) -> None:
    rows = cmp.read_key(built / "key.csv")["card_statement_ironbridge.pdf"]
    assert [(r.date, r.vehicle, str(r.quantity)) for r in rows[:3]] == [
        ("2025-03-03", "Unit 12", "14.2"), ("2025-03-03", "Unit 12", "8"), ("2025-03-03", "Unit 07", "31.5")]
    records = [_record(r.date, r.vehicle, str(r.quantity), fuel=r.fuel) for r in reversed(rows)]  # read in another order
    score, _ = cmp.score_document(rows, cmp.Reading(records=records), "t.pdf", "ai_first")
    assert score.fields["activity_quantity"] == {cmp.MATCH: 7} and score.fields["vehicle_or_equipment_id"] == {cmp.MATCH: 7}
    assert score.fields["transaction_date"] == {cmp.MATCH: 7} and score.extra_records == 0


def test_a_record_is_never_taken_by_two_rows_and_an_extra_one_is_counted(built: Path) -> None:
    rows = cmp.read_key(built / "key.csv")["card_statement_ironbridge.pdf"]
    twins = [r for r in rows if r.date == "2025-03-12"]
    assert len(twins) == 2
    one = [_record("2025-03-12", "Unit 07", "29.8")]
    pairs, extra = cmp.pair_rows(twins, one)
    assert [p[1] is not None for p in pairs] == [True, False] and extra == 0  # the second row has no record
    three = [_record("2025-03-12", "Unit 07", "29.8")] * 3
    pairs, extra = cmp.pair_rows(twins, three)
    assert all(p[1] is not None for p in pairs) and extra == 1  # the third record belongs to no row


def test_a_wrong_fuel_on_the_right_vehicle_is_wrong_and_a_wrong_vehicle_is_unpaired(built: Path) -> None:
    rows = cmp.read_key(built / "key.csv")["pump_receipt_quayside.pdf"]
    score, _ = cmp.score_document(rows, cmp.Reading(records=[_record("2025-06-18", "Unit 5", "12.75", fuel="diesel")]),
                                  "p.pdf", "ai_first")
    assert score.fields["fuel_type"] == {cmp.WRONG: 1} and score.fields["vehicle_or_equipment_id"] == {cmp.MATCH: 1}
    assert score.fields["activity_quantity"] == {cmp.MATCH: 1} and score.fields["transaction_date"] == {cmp.MATCH: 1}


def test_a_row_is_never_paired_with_a_record_of_another_vehicle(built: Path) -> None:
    rows = cmp.read_key(built / "key.csv")["pump_receipt_quayside.pdf"]
    wrong = _record("2025-06-18", "Unit 9", "12.75", fuel="gasoline")
    pairs, extra = cmp.pair_rows(rows, [wrong])
    assert pairs[0][1] is None and extra == 1  # one record, one row: unpaired both ways, not scored twice
    score, _ = cmp.score_document(rows, cmp.Reading(records=[wrong]), "p.pdf", "ai_first")
    assert score.fields["activity_quantity"] == {cmp.MISSED: 1} and score.extra_records == 1
    day = [r for r in cmp.read_key(built / "key.csv")["card_statement_ironbridge.pdf"] if r.date == "2025-03-03"]
    mixed = [_record("2025-03-03", "Unit 99", "14.2"), _record("2025-03-03", "Unit 12", "8"),
             _record("2025-03-03", "Unit 07", "31.5")]
    got, _ = cmp.pair_rows(day, mixed)
    assert all(r is not mixed[0] for _, r in got)  # the Unit 99 record is no key row's: no row takes it
    assert got[2][1] is mixed[2]
    one = cmp.pair_rows(day[:1], [_record("2025-03-03", "Unit 12", "14.2")])[0]
    assert one[0][1] is not None
