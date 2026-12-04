"""Field lists for document types that used to be recognised but not read (docs/document-type-fields.md).

Each type has: its fields (hand-written here, so a field added or dropped is a decision), a check that every field
names a real row of Claire's schema that points at this type, a small fictional document read by the rules with
hand-written expected values, and hostile inputs (empty, wrong type, garbage numbers, unicode, very large).
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Any

import openpyxl
import pytest

from backend.app.repositories.extraction_result_repository import InMemoryExtractionResultRepository
from backend.app.repositories.pipeline_repository import InMemoryPipelineRunRepository
from backend.app.services import ai_extraction
from backend.app.services.extraction_service import ExtractionService
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService

ROOT = Path(__file__).resolve().parents[3]
METHODOLOGY = ROOT / "reference-data" / "methodology"

# type -> every field in its list (rule-read and AI-only).
FIELDS: dict[str, set[str]] = {
    "CT-S2-EAC": {"instrument_id", "instrument_registry_ref", "instrument_type", "instrument_quantity",
                  "conveyed_emission_rate", "instrument_vintage", "generation_period_start", "generation_period_end",
                  "sourcing_market", "generation_technology", "generating_facility", "replacement_instrument_ref"},
    "CT-S2-PPA": {"instrument_id", "instrument_registry_ref", "instrument_type", "instrument_quantity",
                  "sourcing_market"},
    "CT-S2-SUPPFACTOR": {"instrument_id", "instrument_registry_ref", "instrument_type", "conveyed_emission_rate",
                         "supplier_factor_delivered_basis", "supplier_factor_offsets_excluded"},
    "CT-S2-COC": {"retirement_status", "retirement_date", "retired_on_behalf_of", "exclusive_claim_attested",
                  "assurance_reference"},
    "CT-S2-SELFGEN": {"selfgen_attributes_sold", "selfgen_consumed_quantity", "attributes_sold_quantity",
                      "attribute_sale_ref"},
    "CT-S1-TRANSACT": {"vehicle_or_equipment_id", "distance_traveled", "odometer_start", "odometer_end",
                       "operating_hours", "activity_period_start", "activity_period_end", "horsepower_hours",
                       "ton_miles", "fuel_consumption_rate", "idling_duration", "idling_fuel_rate",
                       "idling_fuel_quantity"},
    "CT-S1-MOBASSET": {"vehicle_or_equipment_id", "facility_name", "vehicle_type", "model_year", "fuel_type",
                       "location", "operating_status", "fleet_group", "mobile_source_class", "fuel_economy_value",
                       "fuel_economy_source"},
    "CT-S1-FGASINV": {"equipment_id", "facility_name", "equipment_type", "gas_type", "nameplate_capacity", "location",
                      "installation_date", "retirement_date", "operating_status", "equipment_count",
                      "total_charge_capacity", "fixed_or_portable", "new_equipment_charge", "time_in_service_years",
                      "disposed_equipment_capacity", "new_equipment_capacity", "retrofit_to_gas_capacity",
                      "retiring_equipment_capacity", "retrofit_away_capacity"},
    "CT-S1-ELECSF6": {"equipment_id", "equipment_type", "location", "sf6_nameplate_capacity", "operating_status",
                      "event_date", "sf6_added", "sf6_removed", "sf6_recovered"},
    "CT-S1-EQUIPLEAK": {"component_id", "equipment_id", "gas_stream", "inspection_date", "leak_detection_method",
                        "measured_leak_rate", "repair_date", "repair_status"},
    "CT-S1-GASFUG": {"equipment_id", "equipment_type", "location", "gas_stream", "operating_status"},
    "CT-GHG-FACSRCLIST": {"equipment_id", "facility_name", "equipment_type", "source_name", "fuel_type",
                          "rated_capacity", "location", "operating_status"},
    "CT-S1-EFREF": {"emission_factor_co2", "emission_factor_ch4", "emission_factor_n2o", "ef_source", "ef_vintage",
                    "factor_vehicle_type", "factor_model_year", "factor_equipment_type", "factor_fuel_type",
                    "assembly_loss_factor", "annual_leak_rate", "disposal_remaining_pct", "recovery_efficiency",
                    "fixed_system_emission_factor", "portable_system_emission_factor"},
    "CT-S1-FUELPROP": {"hhv_value", "hhv_source", "carbon_content_value", "carbon_content_source",
                       "sampling_frequency", "fuel_biogenic_fraction", "fuel_fossil_fraction", "biofuel_blend_pct",
                       "blend_source", "gas_component", "mole_fraction", "molecular_weight", "carbon_fraction",
                       "molar_conversion_factor", "gas_temperature", "gas_pressure"},
    "CT-S1-DIRMON": {"monitor_id", "equipment_id", "measurement_timestamp", "co2_concentration", "o2_concentration",
                     "flue_gas_flow_rate", "operating_time"},
    "CT-S1-ONSGEN": {"operating_hours", "hourly_fuel_consumption_rate"},
    "CT-S1-MEASCAL": {"instrument_id", "equipment_id", "certificate_id", "instrument_type", "calibration_date",
                      "calibration_result", "calibration_status"},
    "CT-S1-PROCACT": {"process_source_id", "facility_name", "equipment_id", "process_type", "product_or_material",
                      "expected_gases", "location", "operating_status"},
}
# Fields the rules never read (Sustentra's AI only).
AI_ONLY: dict[str, set[str]] = {
    "CT-S2-EAC": {"replacement_instrument_ref"},
    "CT-S2-PPA": set(),
    "CT-S2-SUPPFACTOR": {"supplier_factor_delivered_basis", "supplier_factor_offsets_excluded"},
    "CT-S2-COC": {"exclusive_claim_attested"},
    "CT-S2-SELFGEN": {"selfgen_attributes_sold"},
    "CT-S1-TRANSACT": {"horsepower_hours", "ton_miles", "idling_fuel_rate", "idling_fuel_quantity"},
    "CT-S1-MOBASSET": {"facility_name", "vehicle_type", "fuel_type", "location", "operating_status", "fleet_group",
                       "mobile_source_class", "fuel_economy_source"},
    "CT-S1-FGASINV": {"facility_name", "equipment_type", "gas_type", "location", "operating_status",
                      "fixed_or_portable", "new_equipment_charge", "time_in_service_years",
                      "disposed_equipment_capacity", "new_equipment_capacity", "retrofit_to_gas_capacity",
                      "retiring_equipment_capacity", "retrofit_away_capacity"},
    "CT-S1-ELECSF6": set(),
    "CT-S1-EQUIPLEAK": {"gas_stream", "leak_detection_method", "repair_status"},
    "CT-S1-GASFUG": {"equipment_type", "location", "gas_stream", "operating_status"},
    "CT-GHG-FACSRCLIST": {"facility_name", "equipment_type", "source_name", "fuel_type", "location",
                          "operating_status"},
    "CT-S1-EFREF": set(),
    "CT-S1-FUELPROP": {"sampling_frequency", "blend_source", "gas_component", "mole_fraction", "molecular_weight",
                       "carbon_fraction", "molar_conversion_factor", "gas_temperature", "gas_pressure"},
    "CT-S1-DIRMON": {"measurement_timestamp"},
    "CT-S1-ONSGEN": set(),
    "CT-S1-MEASCAL": set(),
    "CT-S1-PROCACT": {"expected_gases"},
}
# Our field name -> the name in Claire's Data_Schema_Field(s) column (where one of her fields is split in two or renamed).
CLAIRE_NAME: dict[str, tuple[str, ...]] = {
    "generation_period_start": ("generation_period",), "generation_period_end": ("generation_period",),
    "generating_facility": ("generation_technology",), "facility_name": ("facility_id",),
    "total_charge_capacity": ("total_charge_capacity", "total_capacity")}

# A small fictional document per type, and what a reader must find in it: field -> (value, unit).
READINGS: dict[str, tuple[str, dict[str, tuple[Any, Any]]]] = {
    "CT-S2-EAC": ("""Energy Attribute Certificate
Certificate ID: REC-2024-009913
Registry: M-RETS
Certificate Type: REC
Quantity: 1,250 MWh
Vintage: 2024
Generation Start: 2024-01-01
Generation End: 2024-12-31
Market: PJM
Technology: Wind
""", {"instrument_id": ("REC-2024-009913", None), "instrument_registry_ref": ("M-RETS", None),
      "instrument_type": ("REC", None), "instrument_quantity": (1250, "MWh"), "instrument_vintage": ("2024", None),
      "generation_period_start": ("2024-01-01", None), "generation_period_end": ("2024-12-31", None),
      "sourcing_market": ("PJM", None), "generation_technology": ("Wind", None)}),
    "CT-S2-PPA": ("""Power Purchase Agreement
Agreement Number: PPA-77-2023
Agreement Type: Virtual power purchase agreement
Contract Quantity: 40,000 MWh
Delivery Point: ERCOT North Hub
""", {"instrument_id": ("PPA-77-2023", None), "instrument_type": ("Virtual power purchase agreement", None),
      "instrument_quantity": (40000, "MWh"), "sourcing_market": ("ERCOT North Hub", None)}),
    "CT-S2-SUPPFACTOR": ("""Supplier Emission Rate Disclosure
Disclosure ID: GRN-DISC-2024-18
Rate Type: Supplier-specific rate
CO2 Emission Rate: 612.4 lb CO2/MWh
""", {"instrument_id": ("GRN-DISC-2024-18", None), "instrument_type": ("Supplier-specific rate", None),
      "conveyed_emission_rate": (612.4, "lb CO2/MWh")}),
    "CT-S2-COC": ("""Retirement Statement
Retirement Status: Retired
Retirement Date: 03/15/2025
Retired On Behalf Of: Harbor Foods LLC
Assurance Reference: Green-e Certified
""", {"retirement_status": ("Retired", None), "retirement_date": ("2025-03-15", None),
      "retired_on_behalf_of": ("Harbor Foods LLC", None), "assurance_reference": ("Green-e Certified", None)}),
    "CT-S2-SELFGEN": ("""Self-Generation Attribute Sale Confirmation
Self-Generated Consumed: 5,200 MWh
Attributes Sold: 4,800 MWh
Sale Reference: SALE-2024-0412
""", {"selfgen_consumed_quantity": (5200, "MWh"), "attributes_sold_quantity": (4800, "MWh"),
      "attribute_sale_ref": ("SALE-2024-0412", None)}),
    "CT-S1-TRANSACT": ("""Vehicle Activity Log
Vehicle ID: TRK-114
Period Start: 2025-01-01
Period End: 2025-01-31
Odometer Start: 48,210 mi
Odometer End: 49,030 mi
Distance Traveled: 820 mi
Operating Hours: 61 hr
""", {"vehicle_or_equipment_id": ("TRK-114", None), "activity_period_start": ("2025-01-01", None),
      "activity_period_end": ("2025-01-31", None), "odometer_start": (48210, "mi"), "odometer_end": (49030, "mi"),
      "distance_traveled": (820, "mi"), "operating_hours": (61, "hr")}),
    "CT-S1-MOBASSET": ("""Fleet Asset Sheet
Vehicle ID: TRK-114
Model Year: 2019
Fuel Economy: 8.5 mpg
""", {"vehicle_or_equipment_id": ("TRK-114", None), "model_year": (2019, None),
      "fuel_economy_value": (8.5, "mpg")}),
    "CT-S1-FGASINV": ("""Refrigerant Equipment Inventory
Equipment ID: RTU-07
Equipment Type: Rooftop unit
Refrigerant: R-410A
Nameplate Charge: 42 lb
Location: Building B roof
Installation Date: 2016-05-12
Status: In service
""", {"equipment_id": ("RTU-07", None), "nameplate_capacity": (42, "lb"),
      "installation_date": ("2016-05-12", None)}),
    "CT-S1-ELECSF6": ("""SF6 Equipment Service Record
Equipment ID: GIS-3
Equipment Type: Gas-insulated switchgear
Location: North substation
SF6 Nameplate Capacity: 120 lb
Service Date: 2025-02-10
SF6 Added: 4.5 lb
SF6 Recovered: 1.2 lb
""", {"equipment_id": ("GIS-3", None), "equipment_type": ("Gas-insulated switchgear", None),
      "location": ("North substation", None), "sf6_nameplate_capacity": (120, "lb"),
      "event_date": ("2025-02-10", None), "sf6_added": (4.5, "lb"), "sf6_recovered": (1.2, "lb")}),
    "CT-S1-EQUIPLEAK": ("""Leak Detection and Repair Log
Component ID: V-2231
Equipment ID: COMP-4
Gas Stream: Natural gas
Inspection Date: 2025-03-04
Detection Method: Optical gas imaging
Leak Rate: 350 ppm
Repair Date: 2025-03-06
Repair Status: Repaired
""", {"component_id": ("V-2231", None), "equipment_id": ("COMP-4", None),
      "inspection_date": ("2025-03-04", None), "measured_leak_rate": (350, "ppm"),
      "repair_date": ("2025-03-06", None)}),
    "CT-S1-GASFUG": ("""Compressor Station Equipment
Equipment ID: CS-12
Equipment Type: Reciprocating compressor
Location: Station 4
Gas Stream: Pipeline natural gas
Status: Operating
""", {"equipment_id": ("CS-12", None)}),
    "CT-GHG-FACSRCLIST": ("""Facility and Source List
Equipment ID: BLR-1
Facility Name: Dayton Plant
Equipment Type: Boiler
Source Name: Main boiler
Fuel Type: Natural gas
Rated Capacity: 25 MMBtu/hr
Location: Building 2
Operating Status: Operating
""", {"equipment_id": ("BLR-1", None), "rated_capacity": (25, "MMBtu/hr")}),
    "CT-S1-EFREF": ("""Emission Factor Selection
CO2 Factor: 53.06 kg/MMBtu
CH4 Factor: 1.0 g/MMBtu
N2O Factor: 0.10 g/MMBtu
Emission Factor Source: EPA GHG Emission Factors Hub
Edition: 2025
""", {"emission_factor_co2": (53.06, "kg/MMBtu"), "emission_factor_ch4": (1.0, "g/MMBtu"),
      "emission_factor_n2o": (0.1, "g/MMBtu"), "ef_source": ("EPA GHG Emission Factors Hub", None),
      "ef_vintage": ("2025", None)}),
    "CT-S1-FUELPROP": ("""Fuel Analysis Certificate
Higher Heating Value: 1,028 Btu/scf
HHV Source: ASTM D1945 laboratory analysis
Carbon Content: 0.86 kg C/kg
Carbon Content Source: ASTM D5291
Biogenic Fraction: 12%
""", {"hhv_value": (1028, "Btu/scf"), "hhv_source": ("ASTM D1945 laboratory analysis", None),
      "carbon_content_value": (0.86, "kg C/kg"), "carbon_content_source": ("ASTM D5291", None),
      "fuel_biogenic_fraction": (12, "%")}),
    "CT-S1-DIRMON": ("""CEMS Hourly Report
Monitor ID: CEMS-A2
Equipment ID: BLR-1
CO2 Concentration: 9.8 %
Oxygen Concentration: 4.1 %
Flue Gas Flow: 52,000 scfh
Operating Time: 1 hr
""", {"monitor_id": ("CEMS-A2", None), "equipment_id": ("BLR-1", None), "co2_concentration": (9.8, "%"),
      "o2_concentration": (4.1, "%"), "flue_gas_flow_rate": (52000, "scfh"), "operating_time": (1, "hr")}),
    "CT-S1-ONSGEN": ("""Generator Run Log
Operating Hours: 142 hr
Fuel Consumption Rate: 18.5 gal/hr
""", {"operating_hours": (142, "hr"), "hourly_fuel_consumption_rate": (18.5, "gal/hr")}),
    "CT-S1-MEASCAL": ("""Meter Calibration Certificate
Instrument ID: FM-0091
Certificate Number: CAL-2024-5521
Instrument Type: Gas flow meter
Calibration Date: 2024-11-18
Calibration Result: Pass
Calibration Status: Valid
""", {"instrument_id": ("FM-0091", None), "certificate_id": ("CAL-2024-5521", None),
      "instrument_type": ("Gas flow meter", None), "calibration_date": ("2024-11-18", None),
      "calibration_result": ("Pass", None), "calibration_status": ("Valid", None)}),
    "CT-S1-PROCACT": ("""Process Source Register
Process Source ID: PRC-2
Facility Name: Dayton Plant
Equipment ID: KILN-1
Process Type: Lime calcination
Product or Material: Quicklime
Location: Kiln hall
Operating Status: Operating
""", {"process_source_id": ("PRC-2", None), "facility_name": ("Dayton Plant", None),
      "equipment_id": ("KILN-1", None), "process_type": ("Lime calcination", None),
      "product_or_material": ("Quicklime", None), "location": ("Kiln hall", None),
      "operating_status": ("Operating", None)}),
}

REGISTERS: dict[str, str] = {
    "CT-S1-MOBASSET": """Fleet Vehicle Register
Vehicle ID Vehicle Type Model Year Fuel Type Location Status Fleet Group
TRK-114 Box truck 2019 Diesel Dayton depot Active Delivery
""",
    "CT-S1-FGASINV": """Refrigerant Equipment Inventory
Equipment ID Equipment Type Refrigerant Nameplate Charge Installation Date
RTU-07 Rooftop unit R-410A 42 lb 2016-05-12
""",
    "CT-S1-GASFUG": """Gas Equipment List
Equipment ID Equipment Type Location Status
CS-12 Reciprocating compressor Station 4 Operating
""",
    "CT-GHG-FACSRCLIST": """Facility and Source List
Equipment ID Facility Equipment Type Fuel Rated Capacity
BLR-1 Dayton Boiler Gas 25 MMBtu/hr
""",
    "CT-S1-DIRMON": """CEMS Interval Data
Timestamp CO2 Concentration Oxygen Concentration Flue Gas Flow
2025-01-01 13:00 9.8 4.1 52000
""",
}

# A bill of another type: nothing in it is any of these types' fields.
GAS_BILL = """Riverside Gas Company
Natural Gas Bill
Account Number: RG-11
Service Period: 01/01/2025 to 01/31/2025
Total Usage: 1,200 therms
"""


@lru_cache(maxsize=1)
def _claire() -> dict[str, dict[int, tuple[Any, ...]]]:
    def rows(name: str, sheet: str) -> dict[int, tuple[Any, ...]]:
        workbook = openpyxl.load_workbook(METHODOLOGY / name, read_only=True)
        return dict(enumerate(workbook[sheet].iter_rows(values_only=True), 1))

    return {"D4": rows("S2_Scope1_Data_Schema_v.1.xlsx", "1_Schema"),
            "D5": rows("S2_Scope2_Data_Schema_v.1.xlsx", "S2_Schema")}


def _service() -> PipelineOrchestrationService:
    return PipelineOrchestrationService(pipeline_repository=InMemoryPipelineRunRepository(),
                                        extraction_result_repository=InMemoryExtractionResultRepository())


def _read(tmp_path: Path, text: str, type_id: str) -> dict[str, Any]:
    path = tmp_path / "doc.txt"
    path.write_text(text, encoding="utf-8")
    return _service().process_local_document(str(path), engagement_id="ENG", persist_run=False,
                                             canonical_type_id_override=type_id)


def _values(out: dict[str, Any]) -> dict[str, tuple[Any, Any]]:
    return {i["field_name"]: (i["normalized_value"], i["unit"]) for i in out["extraction_result"]["items"]
            if i["normalized_value"] is not None}


def _targets(type_id: str, ai: bool = True) -> list[dict[str, Any]]:
    return ExtractionTargetService().get_targets_for_canonical_type(type_id, include_ai_only=ai)


TYPES = sorted(FIELDS)


@pytest.mark.parametrize("type_id", TYPES)
def test_the_type_has_exactly_its_field_list(type_id: str) -> None:
    assert {t["field_id"] for t in _targets(type_id)} == FIELDS[type_id]
    # The rules plan the rule-read fields only; the AI-only ones are offered to Sustentra's AI.
    assert {t["field_id"] for t in _targets(type_id, ai=False)} == FIELDS[type_id] - AI_ONLY[type_id]
    assert _targets(type_id, ai=False), "a type with no rule-read field would plan no targets and read nothing"


@pytest.mark.parametrize("type_id", TYPES)
def test_every_field_names_a_row_of_claires_schema_that_points_at_the_type(type_id: str) -> None:
    claire = _claire()
    for target in _targets(type_id):
        configs = [c for c in ExtractionTargetService().configs
                   if c.canonical_type_id == type_id and c.field_id == target["field_id"]]
        assert len(configs) == 1
        config = configs[0]
        cited = re.findall(r"(D[45]) Scope [12] schema, sheet \S+, row (\d+) \(([\w-]+)\)", config.notes or "")
        assert cited, f"{type_id}.{config.field_id} does not cite a row of Claire's"
        assert config.regulatory_field_id == cited[0][2]
        for book, row_number, field_id in cited:
            row = claire[book][int(row_number)]
            assert row[0] == field_id, (type_id, config.field_id, row_number)
            assert type_id in str(row[15]), f"{field_id} does not point at {type_id}"  # Vocabulary_Reference
            names = [n.strip() for n in str(row[8]).split(";")]  # Data_Schema_Field(s)
            assert set(CLAIRE_NAME.get(config.field_id, (config.field_id,))) & set(names), (type_id, config.field_id, names)


@pytest.mark.parametrize("type_id", TYPES)
def test_the_fields_are_plain_data(type_id: str) -> None:
    for config in (c for c in ExtractionTargetService().configs if c.canonical_type_id == type_id):
        assert config.population_status == "provisional" and config.version == "v0.1"
        assert config.source_reference_required is True
        assert config.extraction_methods and config.anchor_labels or config.ai_only
        if config.ai_only:
            assert config.extraction_methods == ("llm_structured",)
        if config.value_type == "quantity":
            assert config.expected_units, f"{config.field_id}: a quantity needs the units it may be read in"
        for text in (config.field_label, *config.validation_hints, config.notes or ""):
            assert "claude" not in text.lower(), "the UI says Sustentra's AI"


@pytest.mark.parametrize("type_id", TYPES)
def test_a_document_of_the_type_is_read_by_the_rules(tmp_path: Path, type_id: str) -> None:
    text, expected = READINGS[type_id]
    out = _read(tmp_path, text, type_id)
    assert out["pipeline_run"]["canonical_type_id"] == type_id
    assert out["pipeline_run"]["status"] == "completed"
    found = _values(out)
    for field, (value, unit) in expected.items():
        assert field in found, f"{type_id}.{field} was not read"
        got_value, got_unit = found[field]
        assert got_value == pytest.approx(value) if isinstance(value, float) else got_value == value
        assert got_unit == unit, (field, got_unit)
    # Nothing is invented: a field the document does not print is empty, never filled with something else.
    assert set(found) <= set(expected), set(found) - set(expected)
    names = {i["field_name"] for i in out["extraction_result"]["items"]}
    assert names <= FIELDS[type_id] - AI_ONLY[type_id]


@pytest.mark.parametrize("type_id", TYPES)
def test_an_empty_document_reads_nothing_and_does_not_fail(type_id: str) -> None:
    extraction = ExtractionService().extract({
        "parser_output": {"document_id": "DOC-1", "text_blocks": [], "pages": [], "tables": [], "key_value_pairs": []},
        "extraction_targets": _targets(type_id, ai=False), "evidence_id": "EV-1"})
    assert extraction["candidate_count"] == len(_targets(type_id, ai=False))
    assert all(i["normalized_value"] is None and i["raw_value"] is None for i in extraction["items"])


@pytest.mark.parametrize("type_id", TYPES)
def test_a_document_of_another_type_gets_no_values(tmp_path: Path, type_id: str) -> None:
    assert _values(_read(tmp_path, GAS_BILL, type_id)) == {}


@pytest.mark.parametrize("garbage", ["lots of MWh", "N/A", "-", "TBD", "see attached"])
def test_a_quantity_that_is_not_a_number_is_not_read(tmp_path: Path, garbage: str) -> None:
    text = f"Power Purchase Agreement\nAgreement Number: PPA-1\nContract Quantity: {garbage}\n"
    found = _values(_read(tmp_path, text, "CT-S2-PPA"))
    assert "instrument_quantity" not in found
    assert found["instrument_id"] == ("PPA-1", None)  # the rest of the document is still read


def test_a_title_that_holds_a_label_is_not_read_as_its_value(tmp_path: Path) -> None:
    text = "Supplier Emission Rate Disclosure\nDisclosure ID: D-9\nCO2 Emission Rate: 400 kg/MWh\n"
    assert _values(_read(tmp_path, text, "CT-S2-SUPPFACTOR"))["conveyed_emission_rate"] == (400, "kg/MWh")


def test_huge_and_unicode_values_do_not_fail(tmp_path: Path) -> None:
    text = ("Energy Attribute Certificate\nCertificate ID: REC-№２０２４-9\nQuantity: 9,999,999,999,999,999 MWh\n"
            f"Market: {'ÅÄÖ日本語 ' * 2000}\n")
    out = _read(tmp_path, text, "CT-S2-EAC")
    assert out["pipeline_run"]["status"] in ("completed", "partial")
    assert _values(out)["instrument_quantity"] == (9999999999999999, "MWh")


def test_a_date_that_is_not_a_date_is_not_read(tmp_path: Path) -> None:
    text = "Retirement Statement\nRetirement Status: Retired\nRetirement Date: pending\n"
    found = _values(_read(tmp_path, text, "CT-S2-COC"))
    assert "retirement_date" not in found and found["retirement_status"] == ("Retired", None)


def test_the_ai_is_asked_for_the_ai_only_fields_and_the_rules_missing_ones(tmp_path: Path) -> None:
    out = _read(tmp_path, READINGS["CT-S2-EAC"][0], "CT-S2-EAC")
    asked = ai_extraction.ask_fields(out["extraction_result"]["items"], _targets("CT-S2-EAC", ai=False),
                                     [t for t in _targets("CT-S2-EAC") if t.get("ai_only")])
    roles = {a.name: a.role for a in asked}
    assert roles["replacement_instrument_ref"] == "gap"
    assert roles["conveyed_emission_rate"] == "missing"
    assert roles["instrument_id"] == "check"


@pytest.mark.parametrize("type_id", TYPES)
def test_a_suggested_type_with_a_field_list_is_no_longer_dropped(type_id: str) -> None:
    assert ExtractionTargetService().get_targets_for_canonical_type(type_id)


def test_a_multi_type_match_with_a_layout_read_type_is_planned_as_that_type_only() -> None:
    service = ExtractionTargetService()
    result = {"status": "multi_type_candidate", "primary_canonical_type_id": "CT-S2-EAC",
              "candidate_matches": [{"canonical_type_id": "CT-S2-ELEC"}, {"canonical_type_id": "CT-S2-PPA"}]}
    types = {t["canonical_type_id"] for t in service.get_targets_for_classification_result(result)}
    assert types == {"CT-S2-ELEC"}
    only_new = {**result, "candidate_matches": [{"canonical_type_id": "CT-S2-PPA"}]}
    assert {t["canonical_type_id"] for t in service.get_targets_for_classification_result(only_new)} == {
        "CT-S2-EAC", "CT-S2-PPA"}


def _target(**extra: Any) -> dict[str, Any]:
    return {"field_id": "equipment_id", "field_label": "Equipment ID", "value_type": "string",
            "required_status": "core", "expected_units": [], "anchor_labels": ["Equipment ID"],
            "value_patterns": [r"[A-Za-z0-9][A-Za-z0-9_./#-]*\d[A-Za-z0-9_./#-]*"], "unit_patterns": [],
            "extraction_methods": ["anchor_text"], "normalization": {}, **extra}


def _page(text: str) -> dict[str, Any]:
    return {"document_id": "DOC-1", "text_blocks": [], "tables": [], "key_value_pairs": [],
            "pages": [{"page_number": 1, "text": text}]}


def test_a_pattern_required_field_does_not_take_a_header_row_as_its_value() -> None:
    from backend.app.services.extraction_candidate_service import ExtractionCandidateService

    page = _page("Equipment ID Equipment Type Refrigerant\nRTU-07 Rooftop unit R-410A\n")
    service = ExtractionCandidateService()
    flagged = service.generate_candidates(page, [_target(pattern_required=True)], "EV")[0]
    assert flagged["normalized_value"] is None and "field_not_found" in flagged["validation_flags"]
    # Without the flag the reader behaves as it always did: the text after the label is the value.
    plain = service.generate_candidates(page, [_target()], "EV")[0]
    assert plain["normalized_value"] == "Equipment Type Refrigerant"
    labelled = _page("Equipment ID: RTU-07\n")
    assert service.generate_candidates(labelled, [_target(pattern_required=True)], "EV")[0]["normalized_value"] == "RTU-07"


def test_pattern_required_must_be_a_boolean(tmp_path: Path) -> None:
    import json

    from backend.app.reference.extraction_config_loader import ExtractionConfigLoaderError, load_extraction_configs

    seed = json.loads((ROOT / "reference-data" / "extraction-config" / "extraction_config_seed.json").read_text())
    row = next(r for r in seed if r.get("pattern_required"))
    assert any(c.pattern_required for c in load_extraction_configs(ROOT / "reference-data" / "extraction-config"
                                                                   / "extraction_config_seed.json"))
    path = tmp_path / "bad.json"
    path.write_text(json.dumps([{**row, "pattern_required": "yes"}]))
    with pytest.raises(ExtractionConfigLoaderError, match="pattern_required"):
        load_extraction_configs(path)


@pytest.mark.parametrize("type_id", sorted(REGISTERS))
def test_a_register_header_row_is_never_read_as_a_value(tmp_path: Path, type_id: str) -> None:
    # A register (header row, then one row per item) is read by Sustentra's AI, not by label: the rules read nothing
    # from it, and above all do not take the header's neighbouring column names as an id or a value.
    assert _values(_read(tmp_path, REGISTERS[type_id], type_id)) == {}


def test_a_digit_in_a_label_is_not_read_as_the_value(tmp_path: Path) -> None:
    # "CO2" holds a 2: a title that carries the label must not read as the number 2.
    text = "Supplier CO2 Emission Rate Disclosure\nDisclosure ID: D-9\nCO2 Emission Rate: 400 kg/MWh\n"
    assert _values(_read(tmp_path, text, "CT-S2-SUPPFACTOR"))["conveyed_emission_rate"] == (400, "kg/MWh")
    title_only = "Supplier CO2 Emission Rate Disclosure\nDisclosure ID: D-9\n"
    assert "conveyed_emission_rate" not in _values(_read(tmp_path, title_only, "CT-S2-SUPPFACTOR"))


@pytest.mark.parametrize(("line", "type_id", "field"), [
    ("Certificate REC-2024-77 Quantity: pending", "CT-S2-EAC", "instrument_quantity"),
    ("Certificate REC-2024-77 Quantity", "CT-S2-EAC", "instrument_quantity"),
    ("Agreement PPA-12 Contract Quantity: see schedule", "CT-S2-PPA", "instrument_quantity"),
])
def test_a_number_in_an_id_before_the_label_is_not_the_value(tmp_path: Path, line: str, type_id: str, field: str) -> None:
    # pattern_required reads after the label only: "2024" of REC-2024-77 and the 12 of PPA-12 are not quantities.
    assert field not in _values(_read(tmp_path, f"Document\n{line}\n", type_id))


def test_an_id_with_hyphenated_numbers_is_not_split_into_a_number(tmp_path: Path) -> None:
    out = _values(_read(tmp_path, "Agreement\nAgreement Number: PPA-77-2023\nContract Quantity: 40,000 MWh\n", "CT-S2-PPA"))
    assert out["instrument_quantity"] == (40000, "MWh") and out["instrument_id"] == ("PPA-77-2023", None)


class _SpyAi:
    """Stands in for Sustentra's AI reading: records the type it was asked about and the extra fields it would be offered."""

    def __init__(self) -> None:
        self.type_id: str | None = None
        self.gap_fields: set[str] = set()

    def assist(self, **kwargs: Any) -> Any:
        self.type_id = kwargs["canonical_type_id"]
        self.gap_fields = {t["field_id"] for t in kwargs["gap_targets"]() if t.get("ai_only")}

        class Outcome:
            result = kwargs["extraction_result"]
            warnings: list[str] = []
            reading = False

        return Outcome()


class _Classifier:
    def classify(self, payload: dict[str, Any]) -> dict[str, Any]:
        return {"status": "multi_type_candidate", "primary_canonical_type_id": "CT-S2-EAC", "confidence": 0.9,
                "candidate_matches": [{"canonical_type_id": "CT-S2-ELEC"}]}


def test_a_bill_matched_as_a_new_type_and_electricity_is_read_as_electricity(tmp_path: Path) -> None:
    path = tmp_path / "bill.txt"
    path.write_text("Metro Power\nElectric Bill\nAccount Number: MP-1\nService Period: 01/01/2025 to 01/31/2025\n"
                    "Total Usage: 1,200 kWh\n")
    spy = _SpyAi()
    service = PipelineOrchestrationService(
        pipeline_repository=InMemoryPipelineRunRepository(),
        extraction_result_repository=InMemoryExtractionResultRepository(),
        classification_service=_Classifier(), ai_extraction=spy)
    out = service.process_local_document(str(path), engagement_id="ENG", persist_run=False, org_id="00000000-0000-0000-0000-000000000001")
    run = out["pipeline_run"]
    assert run["canonical_type_id"] == "CT-S2-ELEC"
    assert {t["canonical_type_id"] for t in out["extraction_targets"]} == {"CT-S2-ELEC"}
    assert spy.type_id == "CT-S2-ELEC"
    assert not spy.gap_fields & FIELDS["CT-S2-EAC"], "the AI must not be asked for a certificate's fields on a bill"


def test_a_multi_type_plan_does_not_read_header_text_as_a_date() -> None:
    # EV-BLR003-2023-001: stationary and mobile fuel targets together take the generic path. The header row
    # "Date Posted  Fuel Type  Quantity ..." must not become service_date or transaction_date; the date is on the row below.
    from backend.app.services.parser_service import ParserService

    fixture = ROOT / "s1-test-suite" / "s1-test-suite-converted-inputs" / "production_inputs" / "text" / "EV-BLR003-2023-001.txt"
    parser_output = ParserService().parse_document(str(fixture), "DOC-1", "RUN-1")
    service = ExtractionTargetService()
    targets = (service.get_targets_for_canonical_type("CT-S1-FUELQTY")
               + service.get_targets_for_canonical_type("CT-S1-MOBFUEL"))
    items = ExtractionService().extract({"parser_output": parser_output, "extraction_targets": targets,
                                         "evidence_id": "EV"})["items"]
    dates = {t["field_id"] for t in targets if t["value_type"] in ("date", "date_range")}
    assert "transaction_date" in dates and "service_period_start" in dates
    for item in items:
        if item["field_name"] in dates and item["raw_value"] is not None:
            assert re.search(r"\d", str(item["raw_value"])), (item["field_name"], item["raw_value"])


def _routed(tmp_path: Path, type_id: str) -> dict[str, Any]:
    from backend.tests.services import test_ai_routing as ar

    routing, _ = ar.router(ar.FakeClaude(ar.said(type_id, "Refrigerant charge log and top-up record")))
    service = ar.pipeline(routing)
    service._target_service = ExtractionTargetService()  # the real field lists, not a fake plan
    return ar.read(service, tmp_path)


def test_a_type_sustentras_ai_suggests_is_kept_now_that_it_has_a_field_list(tmp_path: Path) -> None:
    # Before the lists, an unplaced document the AI named CT-S2-EAC was dropped as "no_targets". Now the suggestion
    # stands (a reviewer confirms the type); a type with no list (CT-S1-PROCMASS) is still dropped.
    kept = _routed(tmp_path, "CT-S2-EAC")
    assert kept["canonical_type_source"] == "ai" and kept["canonical_type_id"] == "CT-S2-EAC"
    dropped = _routed(tmp_path, "CT-S1-PROCMASS")
    assert dropped["canonical_type_source"] == "none" and "ai_routing_ignored: no_targets" in dropped["warnings"]


def test_the_layout_read_types_agree_with_the_pipeline_and_the_totals_reader() -> None:
    from backend.app.services.extraction_target_service import LAYOUT_READ_TYPE_IDS
    from backend.app.services.pipeline_orchestration_service import LAYOUT_EXTRACTOR_TYPE_IDS
    from backend.app.services.reported_totals import REPORTED_TYPES

    assert LAYOUT_READ_TYPE_IDS == set(LAYOUT_EXTRACTOR_TYPE_IDS) | set(REPORTED_TYPES)


@pytest.mark.parametrize("type_id", TYPES)
def test_a_document_where_nothing_was_read_stays_partial_with_a_reason(tmp_path: Path, type_id: str) -> None:
    out = _read(tmp_path, GAS_BILL, type_id)
    run = out["pipeline_run"]
    assert run["status"] == "partial"
    assert any(w.startswith(f"No values were read from this document as {type_id}") for w in run["warnings"])


@pytest.mark.parametrize("type_id", TYPES)
def test_the_stored_status_follows_claires_requirement_level_and_condition(type_id: str) -> None:
    claire = _claire()
    for config in (c for c in ExtractionTargetService().configs if c.canonical_type_id == type_id):
        book, row_number, _ = re.findall(r"(D[45]) Scope [12] schema, sheet \S+, row (\d+) \(([\w-]+)\)", config.notes or "")[0]
        row = claire[book][int(row_number)]
        derived = "optional" if row[11] != "Core" else ("conditional" if str(row[12] or "").strip() else "core")
        assert str(row[11]) in (config.notes or ""), "the notes cite her Requirement_Level"
        if config.ai_only:
            assert config.required_status == "optional"  # no placeholder is planned for a field only the AI reads
        elif "Stored as" in (config.notes or "") and "derived from her Condition" not in (config.notes or ""):
            assert config.required_status != derived  # a documented deviation says why
        else:
            assert config.required_status == derived, (type_id, config.field_id)


class _Multi:
    def __init__(self, primary: str, candidates: list[str]) -> None:
        self.primary, self.candidates = primary, candidates

    def classify(self, payload: dict[str, Any]) -> dict[str, Any]:
        return {"status": "multi_type_candidate", "primary_canonical_type_id": self.primary, "confidence": 0.9,
                "candidate_matches": [{"canonical_type_id": c} for c in self.candidates]}


def _multi_read(path: Path, primary: str, candidates: list[str], spy: Any = None) -> dict[str, Any]:
    service = PipelineOrchestrationService(
        pipeline_repository=InMemoryPipelineRunRepository(),
        extraction_result_repository=InMemoryExtractionResultRepository(),
        classification_service=_Multi(primary, candidates), **({"ai_extraction": spy} if spy else {}))
    return service.process_local_document(str(path), engagement_id="ENG", persist_run=False,
                                          org_id="00000000-0000-0000-0000-000000000001")


def test_a_narrowed_read_that_halts_keeps_the_classifiers_first_match() -> None:
    # EV-RFO-2023-001 says "no fuel use": the electricity read halts, so the run must not be re-typed as electricity.
    fixture = ROOT / "s1-test-suite" / "s1-test-suite-converted-inputs" / "production_inputs" / "text" / "EV-RFO-2023-001.txt"
    run = _multi_read(fixture, "CT-S2-EAC", ["CT-S2-ELEC"])["pipeline_run"]
    assert run["canonical_type_id"] == "CT-S2-EAC"
    assert run["halt_reason"] is not None and "not purchased-electricity evidence" in run["halt_reason"]["message"]


def test_with_two_planned_layout_types_the_ai_is_not_offered_the_primarys_extra_fields(tmp_path: Path) -> None:
    path = tmp_path / "log.txt"
    path.write_text("Fuel Log\nUnit ID: TRK-1\nFuel Type: Diesel\nTotal Usage: 120 gal\nDate: 2025-01-04\n")
    spy = _SpyAi()
    _multi_read(path, "CT-S2-EAC", ["CT-S1-FUELQTY", "CT-S1-MOBFUEL"], spy)
    assert spy.type_id is None or not spy.gap_fields & FIELDS["CT-S2-EAC"]


def test_workbooks_still_complete_and_a_workbook_with_nothing_read_is_not_made_partial(tmp_path: Path) -> None:
    demo = ROOT / "frontend" / "public" / "demo" / "cascade-provisions-2025-workpaper.xlsx"
    assert _read_file(demo, "CT-GHG-WORKBOOK")["pipeline_run"]["status"] == "completed"
    empty = tmp_path / "w.txt"
    empty.write_text("Nothing of a workbook here.\n")
    run = _read_file(empty, "CT-GHG-WORKBOOK")["pipeline_run"]
    assert run["status"] == "completed" and not any("No values were read" in w for w in run["warnings"])


def _read_file(path: Path, type_id: str) -> dict[str, Any]:
    return _service().process_local_document(str(path), engagement_id="ENG", persist_run=False,
                                             canonical_type_id_override=type_id)


@pytest.mark.parametrize("text", ["Quantity: pending\nVintage: 2024\n", "Quantity:\nVintage: 2024\n"])
def test_a_value_on_the_next_line_is_not_the_labels_value(tmp_path: Path, text: str) -> None:
    found = _values(_read(tmp_path, f"Certificate\n{text}", "CT-S2-EAC"))
    assert "instrument_quantity" not in found and found["instrument_vintage"] == ("2024", None)


@pytest.mark.parametrize(("line", "type_id", "field"), [
    ("Breaker CB-12 SF6 Nameplate Capacity: see label", "CT-S1-ELECSF6", "sf6_nameplate_capacity"),
    ("Component V-2231 Leak Rate: below threshold", "CT-S1-EQUIPLEAK", "measured_leak_rate"),
    ("Dryer DRY-001 nameplate capacity.", "CT-S1-FGASINV", "nameplate_capacity"),
])
def test_a_number_in_an_id_or_a_label_is_not_the_value(tmp_path: Path, line: str, type_id: str, field: str) -> None:
    assert field not in _values(_read(tmp_path, f"Record\n{line}\n", type_id))


def test_a_primary_register_type_with_two_layout_types_is_not_offered_its_extra_fields(tmp_path: Path) -> None:
    path = tmp_path / "log.txt"
    path.write_text("Fuel Log\nUnit ID: TRK-1\nFuel Type: Diesel\nTotal Usage: 120 gal\nDate: 2025-01-04\n")
    for primary in ("CT-S1-MOBASSET", "CT-S1-FGASINV"):
        spy = _SpyAi()
        _multi_read(path, primary, ["CT-S1-FUELQTY", "CT-S1-MOBFUEL"], spy)
        assert spy.type_id is None or not spy.gap_fields & FIELDS[primary]


def test_a_charge_on_the_next_line_is_not_the_labels_value(tmp_path: Path) -> None:
    text = "Inventory\nNameplate Charge: TBD\nInstalled 2016-05-12\n"
    assert "nameplate_capacity" not in _values(_read(tmp_path, text, "CT-S1-FGASINV"))


def _fixture_read(type_id: str, path: Path) -> dict[str, Any]:
    return _service().process_local_document(str(path), engagement_id="ENG", persist_run=False,
                                             canonical_type_id_override=type_id)


def test_the_combustion_equipment_inventory_is_not_read_by_the_numbers_in_its_ids() -> None:
    # EV-INV-2023-001: "BLR-001", "DRY-001" hold numbers; "... max rated nameplate capacity." has none after it.
    fixture = ROOT / "s1-test-suite" / "s1-test-suite-converted-inputs" / "production_inputs" / "text" / "EV-INV-2023-001.txt"
    out = _fixture_read("CT-GHG-FACSRCLIST", fixture)
    assert "rated_capacity" not in _values(out)


def test_a_register_csv_where_nothing_is_read_stays_partial_with_a_warning() -> None:
    fixture = ROOT / "parser_reliability_test_set" / "raw_documents" / "csv" / "CSV-INV-001.csv"
    run = _fixture_read("CT-GHG-FACSRCLIST", fixture)["pipeline_run"]
    assert run["status"] == "partial"
    assert any("No values were read from this document as CT-GHG-FACSRCLIST" in w for w in run["warnings"])


def test_a_capacity_sentence_with_an_id_is_not_a_capacity(tmp_path: Path) -> None:
    text = "Register\nDryer DRY-001 nameplate capacity.\nRated Capacity: see nameplate\n"
    assert "rated_capacity" not in _values(_read(tmp_path, text, "CT-GHG-FACSRCLIST"))
