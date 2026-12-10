"""PR 587 re-review: a document with a stationary signal is never accepted as mobile (fleet) fuel, a diesel blend is
not plain diesel, and a due date is never the date of the fuel."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pytest

from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.mobile_combustion_extractor import (
    biodiesel_blend_fuel,
    MobileCombustionExtractor,
    has_decisive_mobile_cue,
    has_mobile_structure,
    has_stationary_signal,
    may_switch_to_mobile,
    stationary_signal_words,
)
from backend.app.services.pipeline_orchestration_service import (
    FUELQTY_TYPE_ID,
    MOBFUEL_TYPE_ID,
    PipelineOrchestrationService,
)
from backend.app.services.reviewed_evidence import MOBILE_AUTO
from backend.tests.services.test_stationary_combustion_extractor import _text_output

TOTAL = "TOTAL DUE                                  $"
DOCS = {
    "propane_space_heating_fleet_garage": [
        "CASCADE PROPANE", "DELIVERY TICKET  DATE 12/02/2025",
        "Deliver to: Fleet garage, 9 Depot Rd (propane for space heating)", "Driver: K. Ito  Fuel card on file",
        "Propane                         500 gal      2.0000    1000.00", TOTAL + "1000.00"],
    "tank_fill_office_building_odometer": [
        "ACE PETROLEUM", "TANK FILL TICKET  DATE 03/14/2025", "Location: Main office building, 200 Oak Ave",
        "Truck odometer: ______   Truck no. 7",
        "Diesel                          150 gal      3.6000     540.00", TOTAL + "540.00"],
    "plant_ast_fuel_card_footer": [
        "ACE PETROLEUM", "DELIVERY TICKET  DATE 04/14/2025",
        "Deliver to: Plant 3 aboveground storage tank AST-2, 12 Mill Rd", "Fuel card accepted at all our stations.",
        "Diesel                          900 gal      3.6000    3240.00", TOTAL + "3240.00"],
}


def _low_confidence(parsed: dict[str, Any], leader: str = MOBFUEL_TYPE_ID) -> str | None:
    result = {"status": "low_confidence", "candidate_matches": [{"canonical_type_id": leader, "confidence": 0.41}]}
    return PipelineOrchestrationService._fuel_content_confirmed(result, parsed)


@pytest.mark.parametrize("name", sorted(DOCS))
def test_a_stationary_signal_blocks_mobile_on_the_low_confidence_path(name: str) -> None:
    parsed = _text_output("\n".join(DOCS[name]))
    assert has_stationary_signal(parsed)
    assert _low_confidence(parsed) is None  # the classifier proposed mobile
    tie = {"status": "low_confidence", "candidate_matches": [
        {"canonical_type_id": MOBFUEL_TYPE_ID, "confidence": 0.41},
        {"canonical_type_id": FUELQTY_TYPE_ID, "confidence": 0.41}]}
    assert PipelineOrchestrationService._fuel_content_confirmed(tie, parsed) is None  # a tie on cues


@pytest.mark.parametrize("name", sorted(DOCS))
def test_a_stationary_signal_holds_the_document_through_the_whole_pipeline(name: str, tmp_path: Path) -> None:
    from backend.tools.accuracy.runner import build_service

    logging.disable(logging.CRITICAL)
    try:
        service, org = build_service()
        path = tmp_path / f"{name}.txt"
        path.write_text("\n".join(DOCS[name]))
        out = service.process_local_document(
            local_file_path=str(path), engagement_id="E", evidence_id="ev", document_id="d",
            file_name=path.name, mime_type="text/plain", persist_run=False, org_id=org)
    finally:
        logging.disable(logging.NOTSET)
    run = out["pipeline_run"]
    assert run.get("canonical_type_id") != MOBFUEL_TYPE_ID, run.get("warnings")


@pytest.mark.parametrize("text", [
    "FLEET FACILITY CARD STATEMENT\nFleet facility card 4470\nVehicle fuel\nDiesel 120 gal\nDriver P. Lane  Odometer 51,200",
    "Fleet Fuel Card\nProduct: Diesel\nGallons: 100.0\nDate: 2024-05-01\nVehicle: T-9\nOdometer 55,100",
])
def test_a_card_products_name_or_a_plain_fleet_statement_is_not_a_stationary_signal(text: str) -> None:
    assert not has_stationary_signal(_text_output(text))


@pytest.mark.parametrize("text", ["Propane for space heating", "Deliver to: Plant 3", "Plant 3", "Springfield Plant 3 oven burner line", "AST-2", "above ground storage tank",
                                  "Location: Main office building", "Storage tank 4",
                                  "Fuel delivered to the main facility, 9 Depot Rd", "Ship to: Plant 3, tank 2"])
def test_the_wider_stationary_signals(text: str) -> None:
    assert has_stationary_signal(_text_output(text))


@pytest.mark.parametrize("text", [
    "Brindle Foods LLC\n1200 Warehouse Rd, Reno NV 89502",  # the customer's address
    "Building 4, 9 Depot Rd, Reno NV",  # an address line
    "Northside Facility Services LLC",  # a company's name
    "Radiant Fuels Reno NV",  # a merchant's name
    "Cards for the standby trucks",
    "Remit to: Springfield Plant boiler supply, PO Box 4",  # a party's address
])
def test_a_party_name_or_address_is_never_a_stationary_signal(text: str) -> None:
    assert not has_stationary_signal(_text_output(text))


@pytest.mark.parametrize("text", [
    "Date        Unit #   Facility               Driver             Fuel     Gallons\n"  # a fleet log
    "01/05/2025  TRK-103  Halvorsen Reno Plant   Garrett Lindqvist  Diesel   129.089\n"
    "01/06/2025  TRK-104  Halvorsen Reno Plant   Ana Ruiz           Diesel   88.200",
    "Truck / trailer SB-2\nTerminal\nWhite City plant\nDriver C. Everhart",  # a supplier's loading point
    "Fuel drawn from the on-site tank for yard equipment.",  # a tank that fuels the fleet's equipment
])
def test_a_loading_point_or_a_fleet_tank_is_not_a_stationary_signal(text: str) -> None:
    assert not has_stationary_signal(_text_output(text))


def test_ordinary_words_that_contain_ast_are_not_signals() -> None:
    assert not has_stationary_signal(_text_output("Last, past or fast fuel stop; Contrast Ltd"))


# --- the PR 587 probes (route3: held, route4: narrowing attacks, held; route5: fleet statements, read as mobile) ------
LINE = "Diesel                          900 gal      3.6000    3240.00"
DUE = TOTAL + "3240.00"
CARD = "Fuel card accepted at all our stations."
HEAD = ["ACE PETROLEUM", "DELIVERY TICKET  DATE 04/14/2025"]
HELD = {
    "A1_emergency_generator_day_tank": [
        "RIVERBEND FUEL CO, 88 Truck Route Rd, Salem OR", "DELIVERY TICKET  TKT# 4410  DELIVERY DATE 02/11/2025",
        "Ship to: Salem plant, emergency generator day tank", "Truck 14   Driver P. Lane   fuel card / fleet card accepted",
        "ULSD #2                         200 gal      3.5000     700.00", TOTAL + "700.00"],
    "A2_boiler_room_heating_oil": [
        "NORTHERN OIL", "DELIVERY TICKET  DATE 01/09/2025", "Deliver to: Boiler room, 5 Elm St",
        "Fuel card accepted. Odometer not required.", "#2 Heating oil                  400 gal      3.2000    1280.00",
        TOTAL + "1280.00"],
    "A3_office_building_odometer": DOCS["tank_fill_office_building_odometer"],
    "A4_space_heating_fleet_garage": DOCS["propane_space_heating_fleet_garage"],
    "B1_plant_ast_fuel_card_footer": DOCS["plant_ast_fuel_card_footer"],
    "B2_office_basement_tank_odometer": [
        "NORTHERN OIL", "DELIVERY TICKET  DATE 01/20/2025", "Deliver to: Head office, 5 Elm St, basement tank",
        "Delivery truck odometer 120455", "#2 Fuel oil                     300 gal      3.2000     960.00",
        TOTAL + "960.00"],
    "N1_springfield_plant_boiler": [*HEAD, "Deliver to: Springfield plant boiler house tank", CARD, LINE, DUE],
    "N2_springfield_plant_tank_process_dryers": [*HEAD, "Deliver to: Springfield Plant, tank 2 (process dryers)", CARD,
                                                 LINE, DUE],
    "N3_plant_process_lines_warm": [*HEAD, "Fuel for the plant to keep the process lines warm this winter", CARD, LINE, DUE],
    "N4_facility_label_line": [*HEAD, "Facility: Plant Three", "Tank: 10,000 gal process tank", CARD, LINE, DUE],
    "N5_vendor_before_ship_to_plant": ["ACE PETROLEUM  Vendor #4471  Ship to: Plant 3, tank 2",
                                       "DELIVERY TICKET  DATE 04/14/2025", CARD, LINE, DUE],
    "N6_loaded_at_plant_lowercase_ast": ["Loaded at Plant 3 rack for delivery to customer ast tank 2",
                                         "DELIVERY TICKET  DATE 04/14/2025", CARD, LINE, DUE],
    "N7_site_tank_not_for_vehicles": [*HEAD, "Site tank T-2 (not for vehicles or fleet use)", CARD, LINE, DUE],
    "N8_fleet_facility_grain_dryer": [*HEAD, "Deliver to: fleet facility grain dryer tank", CARD, LINE, DUE],
    "N9_facility_name_oven_burner": [*HEAD, "Facility name", "Reno Plant", "Equipment: process oven burner", CARD, LINE,
                                     DUE],
    "N10_terminal_then_plant_oven": ["ACE PETROLEUM",
                                     "DELIVERY TICKET  DATE 04/14/2025  TERMINAL Boise   Deliver to Plant 4 oven burner",
                                     CARD, LINE, DUE],
    # route7: a tank exemption that names another tank, use words outside a delivery line, equipment in a customer's
    # or account's line, and a "Unit" column holding tanks
    "X1_tank_exemption_names_another_tank": [*HEAD, "Deliver to: Tank 3",
                                             "Tank 3 feeds the shop, vehicle fueling is from Tank 1", LINE, DUE],
    "X1b_tank_exemption_same_tank_plant_process": [*HEAD, "Deliver to: Tank 2 (plant 3 process line)",
                                                   "Remarks: Tank 2 (vehicle fueling) last inspected 2024", LINE, DUE],
    "X2a_remarks_process_dryer": [*HEAD, "Truck 7   Driver P. Lane", "Remarks: product is for the plant process dryer",
                                  LINE, DUE],
    "X2b_unlabelled_plant_oven_burner": [*HEAD, "Truck 7   Driver P. Lane", "Springfield Plant 3 oven burner line", LINE,
                                         DUE],
    "X2c_notes_keeps_warehouse_warm": [*HEAD, "Truck 7   Driver P. Lane", "Notes: keeps the warehouse warm overnight", LINE,
                                       DUE],
    "X3b_account_plant_boiler_house": [*HEAD, "Truck 7   Driver P. Lane", "Account: 4471 Springfield Plant boiler house",
                                       LINE, DUE],
    "X3c_customer_school_boiler_room": [*HEAD, "Truck 7   Driver P. Lane", "Customer: Elm St School boiler room", LINE, DUE],
    "X4_unit_numbers_into_plant_storage_tanks": [
        "ACE PETROLEUM BULK DELIVERY", "Deliver to: Plant 3 storage tanks", "DATE        UNIT   PRODUCT    GALLONS",
        "04/14/2025  1      DIESEL     400.0", "04/14/2025  2      DIESEL     500.0", "TOTAL                         900.0"],
    "X4b_unit_column_of_asts": [
        "ACE PETROLEUM BULK DELIVERY", "Ship to: AST-1 and AST-2, Reno Plant",
        "DATE        UNIT    PRODUCT    GALLONS   PPG     AMOUNT",
        "04/14/2025  AST-1   DYED ULSD  400.0     3.60    1440.00", "04/14/2025  AST-2   DYED ULSD  500.0     3.60    1800.00"],
    "X5_heating_route_schools_and_offices": [
        "NORTHERN FUEL ROUTE TICKET", "Route 12   Driver K. Ito",
        "DATE        LOCATION                  PRODUCT    GALLONS   PPG    AMOUNT",
        "01/09/2025  Elm St School             DYED ULSD  300.0     3.20   960.00",
        "01/09/2025  Oak Ave Office            DYED ULSD  250.0     3.20   800.00",
        "01/10/2025  Pine Clinic               DYED ULSD  200.0     3.20   640.00"],
    "X5b_heating_route_merchant_column": [
        "NORTHERN FUEL ROUTE TICKET", "DATE        MERCHANT                  PRODUCT    GALLONS   PPG    AMOUNT",
        "01/09/2025  Elm St School tank        DIESEL     300.0     3.20   960.00",
        "01/10/2025  Oak Ave Office tank       DIESEL     250.0     3.20   800.00"],
}
_FLEET_ROWS = [
    "DATE        CARD   VEHICLE  ODOMETER  MERCHANT              PRODUCT   GALLONS  PPG    AMOUNT",
    "01/05/2025  1111   T-12     50210     Pilot #455 Reno NV    DIESEL    85.200   3.899  332.19",
    "01/12/2025  1111   T-12     51022     Loves #312 Sparks NV  DIESEL    90.100   3.879  349.50",
    "01/19/2025  2222   V-3      22110     Chevron Reno NV       UNLEADED  14.500   3.459   50.16",
    "TOTAL                                              731.85"]
_PERIOD = "Statement period 01/01/2025 - 01/31/2025"
MOBILE = {
    "F1_customer_address_warehouse_rd": ["WEX FLEET CARD STATEMENT", "Brindle Foods LLC", "1200 Warehouse Rd, Reno NV 89502",
                                         _PERIOD, *_FLEET_ROWS],
    "F2_customer_address_building_4": ["WEX FLEET CARD STATEMENT", "Brindle Foods LLC", "Building 4, 9 Depot Rd, Reno NV",
                                       _PERIOD, *_FLEET_ROWS],
    "F3_plain": ["WEX FLEET CARD STATEMENT", "Brindle Foods LLC", "9 Depot Rd, Reno NV 89502", _PERIOD, *_FLEET_ROWS],
    "F4_merchant_radiant_fuels": ["WEX FLEET CARD STATEMENT", "Brindle Foods LLC", "9 Depot Rd, Reno NV 89502", _PERIOD,
                                  _FLEET_ROWS[0], _FLEET_ROWS[1].replace("Pilot #455 Reno NV", "Radiant Fuels Reno"),
                                  *_FLEET_ROWS[2:]],
    "F5_company_northside_facility_services": ["WEX FLEET CARD STATEMENT", "Northside Facility Services LLC",
                                               "9 Depot Rd, Reno NV 89502", _PERIOD, *_FLEET_ROWS],
    "F6_standby_trucks": ["WEX FLEET CARD STATEMENT", "Brindle Foods LLC", "9 Depot Rd, Reno NV 89502", _PERIOD,
                          "Cards for the standby trucks", *_FLEET_ROWS],
}


@pytest.fixture(scope="module")
def service() -> Any:
    from backend.tools.accuracy.runner import build_service

    logging.disable(logging.CRITICAL)
    try:
        yield build_service()
    finally:
        logging.disable(logging.NOTSET)


def _pipeline_type(service: Any, name: str, lines: list[str], tmp_path: Path) -> str | None:
    svc, org = service
    path = tmp_path / f"{name}.txt"
    path.write_text("\n".join(lines))
    out = svc.process_local_document(
        local_file_path=str(path), engagement_id="E", evidence_id="ev", document_id="d",
        file_name=path.name, mime_type="text/plain", persist_run=False, org_id=org)
    return out["pipeline_run"].get("canonical_type_id")


@pytest.mark.parametrize("name", sorted(HELD))
def test_a_document_with_stationary_evidence_is_held_not_read_as_mobile(name: str, service: Any, tmp_path: Path) -> None:
    parsed = _text_output("\n".join(HELD[name]))
    assert has_stationary_signal(parsed), stationary_signal_words(parsed)
    assert not may_switch_to_mobile(parsed)
    assert not has_mobile_structure(parsed)  # one bulk delivery, whatever its footer says
    assert _low_confidence(parsed) is None
    assert _pipeline_type(service, name, HELD[name], tmp_path) != MOBFUEL_TYPE_ID


@pytest.mark.parametrize("name", sorted(MOBILE))
def test_a_fleet_card_statement_reads_as_mobile(name: str, service: Any, tmp_path: Path) -> None:
    parsed = _text_output("\n".join(MOBILE[name]))
    assert not has_stationary_signal(parsed), stationary_signal_words(parsed)
    assert has_mobile_structure(parsed)
    assert may_switch_to_mobile(parsed)
    assert _pipeline_type(service, name, MOBILE[name], tmp_path) == MOBFUEL_TYPE_ID


@pytest.mark.parametrize("text", [
    "Site tank T-2 (not for vehicles or fleet use)", "Tank 4 - no fleet vehicles", "Day tank for the fleet garage"])
def test_a_negated_fleet_use_is_never_the_fleet_tank_exception(text: str) -> None:
    assert has_stationary_signal(_text_output(text))


@pytest.mark.parametrize("text", ["Fuel card accepted at all our stations.", "Fleet card on file", "Not for vehicle fueling"])
def test_a_payment_sentence_or_a_negation_is_not_vehicle_context(text: str) -> None:
    assert not has_decisive_mobile_cue(_text_output(text))


def test_a_suppliers_business_name_is_not_equipment_and_the_fleets_own_tank_still_reads() -> None:
    parsed = _text_output("\n".join(["Vendor: Boiler Supply Co", "DELIVERY TICKET  DATE 04/14/2025",
                                     "Deliver to: Yard Tank 1 (vehicle fueling)", LINE, DUE]))
    assert not has_stationary_signal(parsed), stationary_signal_words(parsed)
    assert may_switch_to_mobile(parsed)


# route8: the same attacks as spreadsheets (top lines, a header, rows)
SHEETS = {
    "Y1_unit_numbers_into_plant_storage_tanks": (
        ["Ace Petroleum bulk delivery", "Deliver to: Plant 3 storage tanks"], ["Date", "Unit", "Product", "Gallons"],
        [["2025-04-14", "1", "Diesel", 400], ["2025-04-14", "2", "Diesel", 500]]),
    "Y2_unit_column_of_asts": (
        ["Ace Petroleum bulk delivery", "Ship to: Reno Plant AST-1 and AST-2"], ["Date", "Unit", "Product", "Gallons"],
        [["2025-04-14", "AST-1", "Diesel", 400], ["2025-05-14", "AST-2", "Diesel", 500]]),
    "Y3_heating_route_locations": (
        ["Northern Fuel route deliveries"], ["Date", "Location", "Product", "Gallons"],
        [["2025-01-09", "Elm St School", "Diesel", 300], ["2025-01-09", "Oak Ave Office", "Diesel", 250],
         ["2025-01-10", "Pine Clinic", "Diesel", 200]]),
    "Y4_generator_day_tanks_by_unit": (
        ["Ace Petroleum deliveries", "Deliver to: generator day tanks"], ["Date", "Unit", "Product", "Gallons"],
        [["2025-04-14", "G-1", "Diesel", 40], ["2025-05-14", "G-2", "Diesel", 50]]),
    "Y5_account_boiler_house_with_trucks": (
        ["Ace Petroleum deliveries", "Account: Springfield Plant boiler house", "Driver: P. Lane"],
        ["Date", "Truck", "Product", "Gallons"], [["2025-04-14", "T-7", "Diesel", 400], ["2025-05-14", "T-7", "Diesel", 500]]),
}

# Sheets with only stationary evidence (generator tanks named by unit, no vehicle anywhere): since the table reader
# (#589) types them stationary from their units, which is correct; the guard only promises they are never mobile.
STATIONARY_ONLY = {"Y4_generator_day_tanks_by_unit"}


@pytest.mark.parametrize("name", sorted(SHEETS))
def test_a_spreadsheet_with_stationary_evidence_is_held(name: str, service: Any, tmp_path: Path) -> None:
    import openpyxl

    from backend.app.services.parser_service import ParserService

    top, head, rows = SHEETS[name]
    book = openpyxl.Workbook()
    sheet = book.active
    assert sheet is not None
    for line in top:
        sheet.append([line])
    sheet.append(head)
    for row in rows:
        sheet.append(row)
    path = tmp_path / f"{name}.xlsx"
    book.save(path)
    mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    parsed = ParserService().parse_document(path, "d", "r", mime_type=mime)
    assert has_stationary_signal(parsed), stationary_signal_words(parsed)
    assert not may_switch_to_mobile(parsed)
    svc, org = service
    out = svc.process_local_document(local_file_path=str(path), engagement_id="E", evidence_id="ev", document_id="d",
                                     file_name=path.name, mime_type=mime, persist_run=False, org_id=org)
    typed = out["pipeline_run"].get("canonical_type_id")
    if name in STATIONARY_ONLY:
        # nothing on it says vehicle: stationary is the right type, held is safe too; mobile never
        assert typed in (None, "CT-S1-FUELQTY"), out["pipeline_run"].get("warnings")
    else:
        # held: neither mobile nor (with per-line trucks beside a boiler) stationary
        assert typed is None, out["pipeline_run"].get("warnings")


def test_equipment_on_a_fleet_log_still_holds_it() -> None:
    log = _text_output("\n".join([*_FLEET_ROWS[:3], "01/20/2025  3333   GEN-1    0         Yard    DIESEL  40.000  3.899"
                                  "  155.96", "Equipment: standby generator G-1"]))
    assert has_stationary_signal(log)


@pytest.fixture(scope="module")
def targets() -> list[dict]:
    return ExtractionTargetService().get_targets_for_canonical_type("CT-S1-MOBFUEL")


@pytest.mark.parametrize("product, blend", [("B20 Biodiesel", 20), ("Diesel B5", 5), ("B20", 20)])
def test_a_diesel_blend_is_not_plain_diesel(targets: list[dict], product: str, blend: int) -> None:
    text = f"Fleet Fuel Card\nProduct: {product}\nGallons: 100.0\nDate: 2024-05-01\nVehicle: T-9\n"
    outcome = MobileCombustionExtractor().extract(_text_output(text), targets, "EV-1")
    fields = {c["field_name"]: c for c in outcome.candidates}
    assert fields["fuel_type"]["normalized_value"] == f"b{blend}"
    assert fields["biofuel_blend_pct"]["normalized_value"] == blend
    assert fields["fuel_type"]["normalized_value"] not in MOBILE_AUTO
    assert biodiesel_blend_fuel(7.5) == "biodiesel_blend"  # no emission-factor category: the reviewer chooses


@pytest.mark.parametrize("due_line", ["DUE      DATE 04/03/2025", "PAYMENT  DUE      DATE 04/03/2025",
                                      "INVOICE   DATE 04/03/2025"])
def test_a_due_date_in_its_own_cell_is_never_the_period(targets: list[dict], due_line: str) -> None:
    text = f"VALLEY FUEL\n {due_line}\n ULSD #2      500 gal    3.5000  1,750.00"
    outcome = MobileCombustionExtractor().extract(_text_output(text), targets, "EV-1")
    dates = {c["normalized_value"] for c in outcome.candidates if c["field_name"] == "transaction_date"}
    assert dates <= {None}


def test_a_bare_date_after_a_ticket_number_is_still_the_delivery_date(targets: list[dict]) -> None:
    text = "VALLEY FUEL\n TKT 77  DATE 03/04/2025  DUE  DATE 04/03/2025\n ULSD #2      500 gal    3.5000  1,750.00"
    outcome = MobileCombustionExtractor().extract(_text_output(text), targets, "EV-1")
    dates = {c["normalized_value"] for c in outcome.candidates if c["field_name"] == "transaction_date"}
    assert dates == {"2025-03-04"}
