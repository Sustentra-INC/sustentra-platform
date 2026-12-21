"""The fictional refrigerant set for ``ai_first_compare``: it builds outside the repository, the key names only files the
set has, every key row is scored by its gas, amounts and equipment, same-day lines pair by equipment, and ounces are
compared as the pounds the rules store. No AI call."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from backend.tools.accuracy import ai_first_compare as cmp
from backend.tools.accuracy import refrigerant_set as rs


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("refrigerant")
    rs.build(out)
    return out


def test_the_key_and_the_documents_match(built: Path) -> None:
    key = cmp.read_key(built / "key.csv")
    files = {p.name for p in (built / "documents").iterdir()}
    assert set(key) == files and len(files) == 3
    rows = [row for rows in key.values() for row in rows]
    assert {row.document_type for row in rows} == {"refrigerant"}
    assert all(row.service_date and row.equipment and row.gas and row.added is not None and row.unit in {"lb", "kg", "oz"}
               and not row.start and not row.date and row.quantity is None and not row.hold for row in rows)
    assert {Path(f).suffix for f in files} == {".pdf", ".csv", ".xlsx"}
    assert any(row.recovered is not None for row in rows) and any(row.unit == "oz" for row in rows)
    assert len({(row.file, row.service_date) for row in rows}) < len(rows)  # lines of one day on one document


def test_the_free_run_plans_every_document_for_the_refrigerant_spec(built: Path, tmp_path: Path,
                                                                    capsys: pytest.CaptureFixture[str]) -> None:
    assert cmp.main([str(built / "documents"), str(built / "key.csv"), "--out", str(tmp_path / "out")]) == 0
    printed = capsys.readouterr()
    assert "would read 3 documents AI-first" in printed.err and "No AI call made" in printed.err
    assert "rules: correct 100.0%" in printed.out  # what the rules read is right; they miss a log whose rows end on a blank cell
    assert "AI cost $0.0000" in printed.out
    fields = (tmp_path / "out" / "fields.csv").read_text(encoding="utf-8")
    assert ",rules,refrigerant_type,match," in fields and ",rules,equipment_id,match," in fields
    assert ",rules,refrigerant_added,match," in fields and ",rules,service_date,match," in fields


def test_the_builder_refuses_the_repository() -> None:
    inside = Path(__file__).resolve().parent / "out-should-not-exist"
    with pytest.raises(SystemExit):
        rs.main([str(inside)])
    assert not inside.exists()


def _record(day: str, equipment: str, gas: str, added: float | None, unit: str = "lb",
            recovered: float | None = None) -> dict[str, dict[str, object]]:
    def item(value: object, u: str | None = None) -> dict[str, object]:
        return {"normalized_value": value, "raw_value": str(value), "unit": u, "validation_flags": []}

    record = {"service_date": item(day), "equipment_id": item(equipment), "refrigerant_type": item(gas)}
    if added is not None:
        record["refrigerant_added"] = item(added, unit)
    if recovered is not None:
        record["refrigerant_recovered"] = item(recovered, unit)
    return record


def test_every_row_is_scored_by_gas_amounts_equipment_and_date(built: Path) -> None:
    rows = cmp.read_key(built / "key.csv")["service_invoice_polar_cool.pdf"]
    records = [_record("2025-03-04", "RTU-1", "R-410A", 12.5, recovered=0), _record("2025-03-04", "RTU-2", "R410A", 8),
               _record("2025-03-11", "Chiller-A", "HFC-134a", 22, recovered=3.5)]
    score, _ = cmp.score_document(rows, cmp.Reading(records=records), "t.pdf", "ai_first")
    for name in ("service_date", "equipment_id", "refrigerant_type", "refrigerant_added"):
        assert score.fields[name] == {cmp.MATCH: 3}, name
    assert score.fields["refrigerant_recovered"] == {cmp.MATCH: 2} and score.extra_records == 0  # a zero is a reading


def test_a_wrong_gas_or_amount_is_wrong_and_a_missing_one_is_missed(built: Path) -> None:
    rows = cmp.read_key(built / "key.csv")["service_invoice_polar_cool.pdf"]
    records = [_record("2025-03-04", "RTU-1", "R-22", 12.5, recovered=0), _record("2025-03-04", "RTU-2", "R-410A", 9),
               _record("2025-03-11", "Chiller-A", "HFC-134a", None)]
    score, _ = cmp.score_document(rows, cmp.Reading(records=records), "t.pdf", "ai_first")
    assert score.fields["refrigerant_type"] == {cmp.WRONG: 1, cmp.MATCH: 2}
    assert score.fields["refrigerant_added"] == {cmp.MATCH: 1, cmp.WRONG: 1, cmp.MISSED: 1}


def test_ounces_in_the_key_match_the_pounds_the_rules_store(built: Path) -> None:
    rows = cmp.read_key(built / "key.csv")["maintenance_log_riverside.xlsx"]
    assert [(r.added, r.unit) for r in rows][:2] == [(Decimal(72), "oz"), (Decimal(40), "oz")]
    records = [_record("2025-07-08", "WIC-1", "R-410A", 4.5), _record("2025-07-22", "WIC-2", "R-410A", 2.5),
               _record("2025-08-05", "WIC-1", "R-410A", 1)]
    score, _ = cmp.score_document(rows, cmp.Reading(records=records), "t.xlsx", "ai_first")
    assert score.fields["refrigerant_added"] == {cmp.MATCH: 3}
    off = [_record("2025-07-08", "WIC-1", "R-410A", 72), *records[1:]]  # 72 lb is not 72 oz
    score, _ = cmp.score_document(rows, cmp.Reading(records=off), "t.xlsx", "ai_first")
    assert score.fields["refrigerant_added"] == {cmp.WRONG: 1, cmp.MATCH: 2}


def test_same_day_lines_pair_by_equipment_never_across_another_unit(built: Path) -> None:
    day = [r for r in cmp.read_key(built / "key.csv")["leak_log_harborview.csv"] if r.service_date == "2025-04-09"]
    assert len(day) == 2
    swapped = [_record("2025-04-09", "AHU-4", "R-22", 3.1, "kg"), _record("2025-04-09", "AHU-3", "R-22", 4.2, "kg")]
    got, extra = cmp.pair_rows(day, swapped)
    assert got[0][1] is swapped[1] and got[1][1] is swapped[0] and extra == 0
    one = cmp.pair_rows(day, [_record("2025-04-09", "AHU-9", "R-22", 4.2, "kg")])
    assert all(record is None for _, record in one[0]) and one[1] == 1  # another unit: no row takes it


def test_a_record_with_only_an_amount_of_gas_recovered_is_a_record(built: Path) -> None:
    reading = cmp.reading_of({"items": [
        {"record_index": 1, "field_name": "refrigerant_recovered", "normalized_value": 3, "unit": "lb"},
        {"record_index": 2, "field_name": "service_type", "normalized_value": "service"}]})
    assert len(reading.records) == 1
