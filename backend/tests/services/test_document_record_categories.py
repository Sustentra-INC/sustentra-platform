"""PRO-103: the record's fields by emission category, as Claire's "Document review" sheet lists them (rows 42-49)."""

from __future__ import annotations

import pytest

from backend.app.services import document_record as rec
from backend.app.services.reviewed_evidence import ELECTRICITY, MOBILE, STATIONARY


def labels(category: str) -> list[str]:
    return [o["label"] for o in rec.category_fields(category)["add_a_value"]]


def blank() -> dict:
    return {"fuel": "x", "period_start": "2025-01-01", "period_end": "2025-01-31",
            "quantity": {"number": 1, "unit": "u"}}


def test_stationary_combustion_row() -> None:
    fields = rec.category_fields("stationary")
    assert fields["category"] == "Stationary Combustion"
    assert fields["quantity_label"] == "Fuel quantity" and fields["quantity_second_label"] == "Fuel quantity (second)"
    assert labels("stationary") == ["Fuel quantity (second)", "Heat content (HHV)", "Carbon content (CC)",
                                    "Other (value)", "Other (value + unit)"]
    assert len(fields["reference_labels"]) == 10
    assert fields["reference_labels"][0] == "Supplier, utility, contractor or landlord name"
    assert fields["reference_labels"][-1] == "Beneficiary (certificate retirement statements)"


def test_mobile_combustion_row() -> None:
    fields = rec.category_fields("mobile")
    assert fields["category"] == "Mobile Combustion" and fields["quantity_label"] == "Fuel quantity"
    assert labels("mobile") == ["Fuel quantity (second)", "Distance", "Heat content (HHV)", "Carbon content (CC)",
                                "Vehicle type", "Model year", "Other (value)", "Other (value + unit)"]
    units = {o["label"]: o["has_unit"] for o in fields["add_a_value"]}
    assert units["Distance"] and units["Heat content (HHV)"] and not units["Vehicle type"] and not units["Model year"]
    assert fields["reference_labels"] == []


def test_electricity_row() -> None:
    fields = rec.category_fields("electricity")
    assert fields["category"] == "Purchased energy (electricity)" and fields["quantity_label"] == "Electricity quantity"
    assert labels("electricity") == ["Electricity quantity (second)", "Other (value)", "Other (value + unit)"]


def test_contractual_instruments_row() -> None:
    fields = rec.category_fields("contractual_instruments")
    assert fields["category"] == "Contractual instruments" and fields["quantity_label"] == "Certificates retired"
    assert labels("contractual_instruments") == ["Certificates retired (second)", "Other (value)", "Other (value + unit)"]


def test_delayed_categories_have_no_configuration() -> None:
    assert set(rec.CATEGORIES) == {"stationary", "mobile", "electricity", "contractual_instruments"}


@pytest.mark.parametrize("canonical, allowed, refused", [
    (STATIONARY, ["heat_content", "carbon_content", "other_value", "other_value_unit"],
     ["vehicle_type", "model_year", "distance"]),
    (MOBILE, ["heat_content", "carbon_content", "vehicle_type", "model_year", "distance", "other_value",
              "other_value_unit"], []),
    (ELECTRICITY, ["other_value", "other_value_unit"],
     ["heat_content", "carbon_content", "vehicle_type", "model_year", "distance"]),
])
def test_only_the_categorys_other_values_are_accepted(canonical: str, allowed: list[str], refused: list[str]) -> None:
    for kind in allowed:
        saved = rec.checked({**blank(), "other_values": [{"type": kind, "label": "L", "number": 1, "unit": "u",
                                                           "value": "v"}]}, canonical)
        assert saved["other_values"][0]["type"] == kind
    for kind in refused:
        with pytest.raises(rec.RecordInvalid, match="value_invalid"):
            rec.checked({**blank(), "other_values": [{"type": kind}]}, canonical)


def test_named_values_hold_what_the_sheet_says() -> None:
    saved = rec.checked({**blank(), "other_values": [
        {"type": "vehicle_type", "label": "ignored", "number": 5, "unit": "x", "value": "Box truck"},
        {"type": "model_year", "value": "2019"},
        {"type": "distance", "number": "1,200", "unit": "mi", "value": "ignored"}]}, MOBILE)["other_values"]
    assert [(o["label"], o["number"], o["unit"], o["value"]) for o in saved] == [
        ("Vehicle type", None, None, "Box truck"), ("Model year", None, None, "2019"), ("Distance", 1200, "mi", None)]
    with pytest.raises(rec.RecordInvalid, match="duplicate_value"):
        rec.checked({**blank(), "other_values": [{"type": "model_year"}, {"type": "model_year"}]}, MOBILE)


def test_accept_needs_each_named_values_own_parts() -> None:
    record = rec.checked({**blank(), "date_kind": "period", "other_values": [
        {"type": "vehicle_type"}, {"type": "distance", "number": 3}]}, MOBILE)
    ids = [o["id"] for o in record["other_values"]]
    assert rec.missing_fields(record) == [f"other_values.{ids[0]}.value", f"other_values.{ids[1]}.unit"]


def _stand(number: object, unit: str | None, unit_field: str | None = None) -> dict:
    return {"activity_quantity": (number, unit), "activity_unit": (unit_field, None)}


@pytest.mark.parametrize("stands,why", [
    ([], None),
    ([_stand(None, None)], None),  # one record: its own boxes show what it lacks
    ([_stand(5, "ccf"), _stand(6, "CCF")], None),
    ([_stand(5, "ccf"), _stand(6, None, "ccf")], None),
    ([_stand(5, "ccf"), _stand(6, "therms")], rec.UNITS_DIFFER),
    ([_stand(5, "ccf"), _stand(6, None)], rec.UNIT_MISSING),
    ([_stand(5, "ccf"), _stand(None, None)], rec.NUMBER_MISSING),
    ([_stand(5, "ccf"), _stand(None, "ccf")], rec.NUMBER_MISSING),
])
def test_why_a_quantity_of_several_records_is_empty(stands: list[dict], why: str | None) -> None:
    assert rec.quantity_gap(stands) == why
