"""Workpaper labels (human document type names) and edited values written as numbers."""

from __future__ import annotations

import io
from typing import Any

import pytest
from openpyxl import load_workbook

from backend.app.services import workpaper_export_service as export
from backend.app.services.workpaper_export_service import _edited_number, build_workbook
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _elec, _engagement, _gas, _own, _service


def _store(edited: str = "1250.5") -> FakeStore:
    store = FakeStore()
    store.add_document("GAS-A", "CT-S1-FUELQTY", [_gas(1000)])
    store.add_document("ELEC-A", "CT-S2-ELEC", [_elec(100, "Plant 1", "Albany, NY")])
    store.add_document("SCAN", "CT-S1-FUELQTY", [])
    for review in store.reviews["GAS-A"]:  # the reviewer corrected the quantity: the edit arrives as text
        if review["field_name"] == "activity_quantity":
            review.update(decision="edited", reviewed_value=edited, reviewed_unit="MMBtu")
    return store


def _book(store: FakeStore) -> Any:
    service = _service(store)
    result = service.recalculate(_engagement(), _own, {})
    register = service.evidence_register("ENG-1", _own)
    data = build_workbook(engagement={"name": "E", "settings": {}}, recalculation=result, register=register, items=[],
                          exported_by="x")
    return load_workbook(io.BytesIO(data))


def _rows(book: Any, sheet: str) -> list[tuple[Any, ...]]:
    return list(book[sheet].iter_rows(min_row=2, values_only=True))


def test_evidence_shows_human_document_type_names() -> None:
    book = _book(_store())
    types = {row[0]: row[1] for row in _rows(book, "Evidence")}
    assert types["GAS-A.pdf"] == "Stationary fuel consumption record"
    assert types["ELEC-A.pdf"] == "Purchased electricity record"
    assert types["SCAN.pdf"] == "Stationary fuel consumption record"  # the type it was read as
    assert not any(str(v).startswith("CT-") for sheet in book for row in sheet.iter_rows(values_only=True) for v in row)


def test_an_edited_numeric_value_is_a_number_and_text_stays_text() -> None:
    book = _book(_store("1250.5"))
    edited = [r for r in _rows(book, "Reviewed values") if r[2] and r[5] == "edited"]
    assert len(edited) == 1 and edited[0][6] == 1250.5 and isinstance(edited[0][6], float)
    accepted = [r for r in _rows(book, "Reviewed values") if r[5] == "accepted" and isinstance(r[3], (int, float))]
    assert accepted and all(isinstance(r[6], (int, float)) for r in accepted)
    # a text field (a name, a date) keeps its text
    assert all(isinstance(r[6], str) for r in _rows(book, "Reviewed values") if isinstance(r[3], str) and r[6])


@pytest.mark.parametrize(("text", "extracted", "expected"), [
    ("49470", 49740, 49470), ("-12", 1.0, -12), ("0.1", 0.5, 0.1), ("1250.50", 1.0, 1250.5),
    ("123456789012345", 1, 123456789012345), ("0.123456789012345", 1.0, 0.123456789012345),
    ("1234567.12345678", 1.0, 1234567.12345678),
])
def test_exact_numbers_are_converted_without_changing_the_value(text: str, extracted: float, expected: float) -> None:
    out = _edited_number(text, extracted)
    assert out == expected and not isinstance(out, str)
    from decimal import Decimal
    assert Decimal(repr(out)) == Decimal(text)  # reads back as exactly what was typed


@pytest.mark.parametrize(("text", "extracted"), [
    ("1,200", 5.0), ("007", 5.0), ("1e3", 5.0), ("+5", 5.0), ("12.", 5.0), (".5", 5.0), ("abc", 5.0), ("", 5.0),
    ("1234567890123456", 5.0),  # 16 digits: a spreadsheet number holds 15, so it stays text rather than round
    ("0.1234567890123456", 5.0),
    ("4417", "Account 4417"), ("49470", None), ("49470", True),  # a text field is never turned into a number
])
def test_anything_else_stays_text(text: str, extracted: Any) -> None:
    assert _edited_number(text, extracted) == text


def test_every_number_in_the_export_is_the_same_apart_from_the_cell_type(monkeypatch: pytest.MonkeyPatch) -> None:
    new = _book(_store("1250.5"))
    monkeypatch.setattr(export, "_edited_number", lambda reviewed, extracted: reviewed)
    monkeypatch.setattr(export, "_type_label", lambda type_id: type_id or "Not identified")
    old = _book(_store("1250.5"))
    assert new.sheetnames == old.sheetnames
    changed = 0
    for name in new.sheetnames:
        for a, b in zip(new[name].iter_rows(values_only=True), old[name].iter_rows(values_only=True), strict=True):
            if a and a[0] == "Exported":  # the minute it was prepared
                continue
            for x, y in zip(a, b, strict=True):
                if x == y:
                    continue
                changed += 1
                assert name in ("Evidence", "Reviewed values"), (name, x, y)
                if name == "Reviewed values":
                    assert isinstance(y, str) and float(y) == x and not isinstance(x, str)
    assert changed == 4  # 3 document types + the one edited value; nothing else moved
    # every total on the Summary and Data points sheets is identical, bit for bit
    for name in ("Summary", "Data points", "Roll-up", "Working", "Sources"):
        keep = lambda book: [r for r in book[name].iter_rows(values_only=True) if r[0] != "Exported"]  # noqa: E731
        assert keep(new) == keep(old)


def test_no_document_type_shows_its_id() -> None:
    from backend.app.reference.vocabulary_loader import load_default_vocabulary_library

    types = [t.canonical_type_id for t in load_default_vocabulary_library().canonical_types]
    assert len(types) == 37
    for type_id in types:
        label = export._type_label(type_id)
        assert label and "CT-" not in label and label != "Other document type", type_id
    assert export._type_label("CT-S2-EAC") == "Energy Attribute Certificate"
    assert export._type_label("CT-S1-FUELQTY") == "Stationary fuel consumption record"  # the API's name wins
    assert export._type_label("CT-NOT-A-TYPE") == "Other document type"
    assert export._type_label(None) == "Not identified"


def test_only_an_edit_is_converted() -> None:
    store = _store("1250.5")
    for review in store.reviews["GAS-A"]:  # an accepted value whose reviewed value is text stays as it is
        if review["field_name"] == "activity_unit":
            review["reviewed_value"] = "12"
    book = _book(store)
    unit = [r for r in _rows(book, "Reviewed values") if r[2] and "unit" in str(r[2]).lower() and r[5] == "accepted"]
    assert all(not isinstance(r[6], (int, float)) or isinstance(r[3], (int, float)) for r in unit)
