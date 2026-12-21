"""AI-first for refrigerant service records (invoices, work orders, leak and maintenance logs: the ``refrigerant`` spec of
``CT-S1-REFRSVC``, which the fluorinated-gas types fold into).

Fake AI only: no network, no paid call, no database. Every document here is fictional, written for these tests."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services import ai_first_extraction as af
from backend.app.services import refrigerant_extractor as rx
from backend.app.services.ai_extraction import AI_DISAGREES, AI_SUGGESTED
from backend.tests.services.test_ai_first_extraction import FakeAI, accept_all, by, pdf, rules, run, settings
from backend.tests.services.test_ai_first_other_fuels import Doc
from backend.tests.services.test_ai_first_type_specs import GATE_SAMPLES

REF = af.REFRIGERANT_TYPE
ON = {"ai_first_types": "refrigerant"}

# Service Date | Unit | Refrigerant | Description | Added (lb) | Recovered (lb)
HEAD = [(1, "Polar Cool Mechanical - Service Invoice"), (1, "Invoice Number PC-20871"),
        (1, "Service Address 4 Quay Road, Harbor City"),
        (1, "Service Date | Unit | Refrigerant | Description | Added (lb) | Recovered (lb)")]
RTU1 = (1, "03/04/2025 | RTU-1 | R-410A | Leak repair | 12.5 | 0")
RTU2 = (1, "03/04/2025 | RTU-2 | R-410A | Top-off | 8.0 | 1.0")  # same day, same gas, another unit
CHILLER = (1, "03/11/2025 | Chiller-A | R-134a | Compressor repair | 22.0 | 3.5")  # added and recovered on one line
LABOUR = (1, "03/11/2025 | Labour | Technician labour 5.5 hrs")
PARTS = (1, "03/11/2025 | Parts | Filter drier x2")
TOTAL = (1, "Total | 42.5 | 3.5")
INVOICE = [*HEAD, RTU1, RTU2, CHILLER, LABOUR, PARTS, TOTAL]
FIRST = len(HEAD)


def service(doc: Doc, r: int, *, gas: str | None = None, added: str | None = None, recovered: str | None = None,
            unit: str = "lb", equipment: str | None = None, date_col: int = 0) -> dict[str, Any]:
    """One record the AI reads from row ``r`` of the invoice: date, unit, gas, and the gas added and recovered."""

    return {"readings": [
        doc.reading("service_date", r, date_col), doc.reading("equipment_id", r, 1, value=equipment),
        doc.reading("refrigerant_type", r, 2, value=gas), doc.reading("refrigerant_added", r, 4, unit, value=added),
        doc.reading("refrigerant_recovered", r, 5, unit, value=recovered)]}


def invoice_reply(rows: list[tuple[int, str]], wanted: list[int], *, kind: str = "service_record",
                  extra: list[dict[str, Any]] | None = None, **over: dict[str, Any]) -> dict[str, Any]:
    doc = Doc(rows)
    return {"document_kind": kind, "kind_quote": rows[0][1], "kind_line": "L1", "document_values": [],
            "records": [service(doc, r, **over.get(str(r), {})) for r in wanted] + (extra or [])}


def invoice_run(rows: list[tuple[int, str]], reply: dict[str, Any], **over: Any) -> tuple[af.AiFirstOutcome, dict[str, Any]]:
    return run(REF, rows, FakeAI(reply), **{**ON, **over})


GOOD = invoice_reply(INVOICE, [FIRST, FIRST + 1, FIRST + 2])  # the three gas lines, not the labour, parts or total


def items_of(outcome: af.AiFirstOutcome, field: str) -> list[dict[str, Any]]:
    return [i for i in outcome.outcome.result["items"] if i["field_name"] == field]


# --- the spec ---------------------------------------------------------------------------------------------------

def test_the_spec_is_its_own_opt_in_spec_of_the_refrigerant_type() -> None:
    spec = af.REFRIGERANT_SPEC
    assert (spec.type_id, spec.spec_id, spec.aliases, spec.opt_in) == (REF, "refrigerant", ("refrigerant",), True)
    assert af.specs_of(REF) == [spec]
    assert spec.period == ("service_date",) and not spec.merge and not spec.pair_last
    assert spec.kind_value == af.FROM_RECORD and spec.kind_field == "refrigerant_type"
    assert spec.kinds == {"service_record", "refrigerant_log"} and not spec.reopens_halts
    assert spec.identity == ("equipment_id",) and spec.fit_fields == ("equipment_id",)
    assert spec.contradictions == ("kind", "kind_value", "fuel", "meter") and spec.meter_field == "equipment_id"
    assert spec.measures == ("refrigerant_added", "refrigerant_recovered")


@pytest.mark.parametrize(("value", "chosen"), [
    ("CT-S1-REFRSVC", set()),  # the type id never switches it on
    ("CT-S1-FUELQTY,CT-S2-ELEC,CT-S1-REFRSVC", {af.GAS_TYPE, af.ELECTRICITY_TYPE}),
    ("refrigerant", {"refrigerant"}), ("REFRIGERANT", {"refrigerant"}),
    ("natural_gas, fleet_fuel, refrigerant", {af.GAS_TYPE, "fleet_fuel", "refrigerant"}),
])
def test_only_its_own_name_switches_it_on(value: str, chosen: set[str]) -> None:
    assert af.chosen_specs(settings(ai_first_types=value)) == chosen


def test_the_type_id_does_not_read_an_invoice_and_the_alias_does() -> None:
    po = pdf(INVOICE)
    refrigerant_rules = rules(REF, po)
    assert not af.wanted(settings(ai_first_types="CT-S1-REFRSVC"), REF, refrigerant_rules, po)
    assert not af.wanted(settings(ai_first_types=""), REF, refrigerant_rules, po)
    assert af.wanted(settings(**ON), REF, refrigerant_rules, po)


def test_the_gate_set_stays_exclusive_with_the_refrigerant_samples_added() -> None:
    po = pdf(INVOICE)
    samples = [*GATE_SAMPLES, (REF, rules(REF, po), po)]
    assert af.overlapping_gates(samples) == []
    assert af.spec_for(REF, rules(REF, po), po) is af.REFRIGERANT_SPEC
    assert [af.spec_for(*s) for s in samples if s[0] == REF] == [af.REFRIGERANT_SPEC] * 3  # type: ignore[arg-type]
    assert [s.spec_id for s in af.specs_of(REF)] == ["refrigerant"]


def test_a_rules_halt_stays_even_with_the_spec_on() -> None:
    narrative = [(1, "Polar Cool Mechanical - Service Invoice"), (1, "Customer Harbor Cold Storage"),
                 (1, "Replaced the thermostat and cleaned the coils.")]
    po = pdf(narrative)
    halted = rules(REF, po)
    assert halted.get("halt_reason")
    assert not af.wanted(settings(**ON), REF, halted, po)


def test_the_prompt_asks_for_one_record_per_service_event_and_leaves_out_labour_parts_and_totals() -> None:
    ai = FakeAI(GOOD)
    run(REF, INVOICE, ai, **ON)
    system = ai.calls[0]["system"]
    assert "refrigerant service record, work order, invoice or log" in system
    assert "one record per refrigerant service event of one piece of equipment" in system
    assert "never two records" in system and "labour, parts" in system and "totals" in system
    assert "service_record, refrigerant_log, supplier_invoice, or other" in system
    assert "refrigerant_added: Refrigerant added (unit, one of: lb, kg, oz, g)" in system
    assert "Claude" not in system
    assert "technician" not in system  # a person's name is never asked
    assert "service_period_start" not in system and "activity_quantity" not in system


# --- the read ------------------------------------------------------------------------------------------------------

def test_an_invoice_with_several_units_and_gases_is_one_record_per_unit_and_agrees_with_the_rules() -> None:
    outcome, ctx = invoice_run(INVOICE, GOOD)
    assert outcome.ran and outcome.held is None and not ctx["fallback"]
    items = outcome.outcome.result["items"]
    added = by(items, "refrigerant_added")
    assert sorted(added) == [1, 2, 3]
    assert [(added[i]["normalized_value"], added[i]["unit"]) for i in (1, 2, 3)] == [(12.5, "lb"), (8, "lb"), (22, "lb")]
    gases = by(items, "refrigerant_type")
    assert [gases[i]["normalized_value"] for i in (1, 2, 3)] == ["R-410A", "R-410A", "HFC-134a"]
    assert [by(items, "equipment_id")[i]["normalized_value"] for i in (1, 2, 3)] == ["RTU-1", "RTU-2", "Chiller-A"]
    assert [by(items, "service_date")[i]["normalized_value"] for i in (1, 2, 3)] == ["2025-03-04", "2025-03-04", "2025-03-11"]
    for item in items:
        assert AI_DISAGREES not in item["validation_flags"] and af.POSSIBLE_DOUBLE_COUNT not in item["validation_flags"]
    assert added[1]["source_reference"]["bounding_box"] is not None


def test_gas_recovered_is_read_beside_the_gas_added_on_the_same_record() -> None:
    outcome, _ = invoice_run(INVOICE, GOOD)
    recovered = by(outcome.outcome.result["items"], "refrigerant_recovered")
    assert [(recovered[i]["normalized_value"], recovered[i]["unit"]) for i in (1, 2, 3)] == [(0, "lb"), (1, "lb"), (3.5, "lb")]
    added = by(outcome.outcome.result["items"], "refrigerant_added")
    assert {i for i in added} == {i for i in recovered}  # the same three records: recovery is never its own record


def test_labour_parts_and_a_total_row_the_ai_reads_as_records_are_dropped_and_the_service_lines_stand() -> None:
    doc = Doc(INVOICE)
    labour = {"readings": [doc.reading("service_date", FIRST + 3, 0), doc.reading("equipment_id", FIRST + 3, 1),
                           doc.reading("refrigerant_type", FIRST + 3, 2, value="Labour"),
                           doc.reading("refrigerant_added", FIRST + 3, 2, "hrs", value="5.5")
                           | {"quote": "Technician labour 5.5 hrs", "line": "L1"}]}
    parts = {"readings": [doc.reading("refrigerant_type", FIRST + 4, 2, value="Filter drier x2"),
                          doc.reading("refrigerant_added", FIRST + 4, 2, "ea", value="2")]}
    total = {"readings": [doc.reading("equipment_id", FIRST + 5, 0, value="Total"),
                          doc.reading("refrigerant_added", FIRST + 5, 1, "lb")]}
    reply = invoice_reply(INVOICE, [FIRST, FIRST + 1, FIRST + 2], extra=[labour, parts, total])
    outcome, _ = invoice_run(INVOICE, reply)
    assert outcome.held is None
    assert sorted(by(outcome.outcome.result["items"], "refrigerant_added")) == [1, 2, 3]
    summary = " ".join(str(w) for w in outcome.outcome.warnings)
    assert "non_refrigerant_line 2" in summary and "total_row 1" in summary


@pytest.mark.parametrize("printed", ["Labour", "Parts", "Filter drier", "Travel", "Freight", "Sales tax", "Subtotal",
                                     "Diagnostic fee", "Compressor oil", "Hours"])
def test_a_line_that_names_no_gas_and_is_labour_parts_or_a_fee_is_never_a_record(printed: str) -> None:
    assert af.drop_non_refrigerant_line({"refrigerant_type": printed}) in ("non_refrigerant_line", "total_row")


@pytest.mark.parametrize("printed", ["R-410A", "R-410A (labour included)", "Refrigerant R-22", "FM-200", "SF6", "R-1234yf",
                                     "Nitrogen", "ZX-77 blend", ""])
def test_a_gas_line_is_kept_and_an_unknown_gas_is_not_called_labour(printed: str) -> None:
    assert af.drop_non_refrigerant_line({"refrigerant_type": printed}) is None


def test_a_total_in_the_equipment_column_or_the_gas_column_is_dropped() -> None:
    assert af.drop_non_refrigerant_line({"equipment_id": "Grand total"}) == "total_row"
    assert af.drop_non_refrigerant_line({"refrigerant_type": "Total"}) == "total_row"
    assert af.drop_non_refrigerant_line({"equipment_id": "Total Cooling Tower"}) is None


# --- the gases the rules read -------------------------------------------------------------------------------------

@pytest.mark.parametrize(("printed", "stored"), [
    ("R-410A", "R-410A"), ("R410A", "R-410A"), ("r-410a", "R-410A"), ("Puron", "R-410A"), ("R-22", "HCFC-22"),
    ("R-134a", "HFC-134a"), ("HFC134a", "HFC-134a"), ("R-404A", "R-404A"), ("R-407C", "R-407C"),
    ("FM-200", "HFC-227ea"), ("SF6", "SF6"), ("R-454B", "R-454B"), ("R-1234yf", "R-1234yf"), ("R-717", "R-717 (ammonia)"),
])
def test_gas_names_as_the_refrigerant_rules_store_them(printed: str, stored: str) -> None:
    assert af.refrigerant_of(printed) == stored
    assert af.refrigerant_allowed(stored)


@pytest.mark.parametrize("printed", ["Nitrogen", "ZX-77 blend", "R-9999", "refrigerant", "Oil", ""])
def test_what_the_rules_do_not_read_as_a_gas_is_outside_the_allowed_set(printed: str) -> None:
    assert af.refrigerant_of(printed) is None
    assert not af.refrigerant_allowed(printed)
    assert not af.refrigerant_allowed(printed.lower().replace(" ", "_").replace("-", "_"))


def test_an_unknown_gas_is_kept_as_printed_and_holds_the_document() -> None:
    rows = [*HEAD, RTU1, (1, "03/09/2025 | RTU-9 | ZX-77 blend | Top-off | 5.0 | 0")]
    reply = invoice_reply(rows, [FIRST, FIRST + 1])
    outcome, _ = invoice_run(rows, reply)
    assert outcome.held and "refrigerant other than" in outcome.held and "Claude" not in outcome.held
    gases = by(outcome.outcome.result["items"], "refrigerant_type")
    assert gases[2]["normalized_value"] == "zx_77_blend" and gases[2]["raw_value"] == "ZX-77 blend"
    assert "value_not_in_allowed_values" in gases[2]["validation_flags"]
    assert "value_not_in_allowed_values" not in gases[1]["validation_flags"]
    assert accept_all(outcome.outcome.result).accept == []


def test_a_montreal_gas_is_read_like_any_other_gas_the_rules_flag_it_themselves() -> None:
    rows = [*HEAD, (1, "03/09/2025 | AHU-3 | R-22 | Top-off | 4.0 | 0")]
    outcome, _ = invoice_run(rows, invoice_reply(rows, [FIRST]))
    assert outcome.held is None
    gas = items_of(outcome, "refrigerant_type")[0]
    assert gas["normalized_value"] == "HCFC-22"
    assert "montreal_protocol_gas" in gas["validation_flags"]  # the rules' flag, carried


# --- units as the rules store them --------------------------------------------------------------------------------

@pytest.mark.parametrize(("number", "unit", "expected"), [
    (12.5, "lb", (12.5, "lb", False)), (12.5, "lbs", (12.5, "lb", False)), (3, "kg", (3, "kg", False)),
    (72, "oz", (4.5, "lb", True)), (16, "oz", (1, "lb", True)), (2500, "g", (2.5, "kg", True)),
])
def test_quantities_are_stored_as_the_refrigerant_rules_store_them(number: float, unit: str, expected: tuple[Any, ...]) -> None:
    assert af.canonical_quantity(REF, number, unit) == expected


@pytest.mark.parametrize("unit", ["gal", "hrs", "ea", "kWh", "therm", "ton", ""])
def test_a_unit_that_is_no_refrigerant_mass_is_refused(unit: str) -> None:
    with pytest.raises(ValueError):
        af.canonical_quantity(REF, 5, unit)


LOG = [(1, "Riverside Market Maintenance Log"), (1, "Date | Asset | Gas | Work | Added (oz)"),
       (1, "07/08/2025 | WIC-1 | R-410A | Recharge | 72"), (1, "07/22/2025 | WIC-2 | R-410A | Recharge | 40")]


def log_reply(rows: list[tuple[int, str]], first: int, unit: str = "oz") -> dict[str, Any]:
    doc = Doc(rows)
    records = [{"readings": [doc.reading("service_date", r, 0), doc.reading("equipment_id", r, 1),
                             doc.reading("refrigerant_type", r, 2), doc.reading("refrigerant_added", r, 4, unit)]}
               for r in range(first, len(rows))]
    return {"document_kind": "refrigerant_log", "kind_quote": rows[0][1], "kind_line": "L1", "document_values": [],
            "records": records}


def test_ounces_become_pounds_as_the_rules_do_and_agree_with_them() -> None:
    outcome, _ = invoice_run(LOG, log_reply(LOG, 2))
    assert outcome.held is None
    added = by(outcome.outcome.result["items"], "refrigerant_added")
    assert [(added[i]["normalized_value"], added[i]["unit"]) for i in (1, 2)] == [(4.5, "lb"), (2.5, "lb")]
    assert added[1]["raw_value"] == "72" and "unit_converted" in added[1]["validation_flags"]
    assert AI_DISAGREES not in added[1]["validation_flags"] and AI_DISAGREES not in added[2]["validation_flags"]


def test_a_wrong_unit_is_not_kept_and_a_unit_only_the_heading_prints_is_the_one_the_ai_gives() -> None:
    outcome, _ = invoice_run(LOG, log_reply(LOG, 2, unit="gal"))
    summary = " ".join(str(w) for w in outcome.outcome.warnings)
    assert "unit_not_allowed 2" in summary
    assert not any(i["field_name"] == "refrigerant_added" and i["normalized_value"] in (72, 40, 4.5, 2.5)
                   and "ai_suggested" in i["validation_flags"] for i in outcome.outcome.result["items"])
    assert outcome.held is None


def test_pounds_and_kilograms_are_both_kept_never_converted_into_each_other() -> None:
    rows = [*HEAD[:3], (1, "Service Date | Unit | Refrigerant | Description | Added (kg) | Recovered (kg)"),
            (1, "03/04/2025 | RTU-1 | R-410A | Leak repair | 5.5 | 0")]
    outcome, _ = invoice_run(rows, invoice_reply(rows, [3 + 1], **{"4": {"unit": "kg"}}))
    added = items_of(outcome, "refrigerant_added")[0]
    assert (added["normalized_value"], added["unit"]) == (5.5, "kg") and "unit_converted" not in added["validation_flags"]


# --- the service type ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("printed", "stored"), [
    ("Leak repair", "service"), ("Top-off", "service"), ("New unit installed", "installation"),
    ("Installation", "installation"), ("Unit decommissioned", "disposal"), ("Disposal", "disposal"),
])
def test_service_types_as_the_refrigerant_rules_store_them(printed: str, stored: str) -> None:
    assert af.service_type_reader(printed) == stored


def test_a_service_type_the_rules_would_not_classify_is_dropped_not_kept_as_printed() -> None:
    assert af.service_type_reader("Annual walk-through") is None
    doc = Doc(INVOICE)
    record = service(doc, FIRST)
    record["readings"].append(doc.reading("service_type", FIRST, 3, value="Annual walk-through"))
    reply = {**GOOD, "records": [record]}
    outcome, _ = invoice_run(INVOICE, reply)
    assert "service_type_not_recognised 1" in " ".join(str(w) for w in outcome.outcome.warnings)


def test_a_service_type_is_read_as_the_rules_store_it() -> None:
    doc = Doc(INVOICE)
    record = service(doc, FIRST)
    record["readings"].append(doc.reading("service_type", FIRST, 3))  # "Leak repair"
    outcome, _ = invoice_run(INVOICE, {**GOOD, "records": [record]})
    kind = items_of(outcome, "service_type")[0]
    assert kind["normalized_value"] == "service" and AI_DISAGREES not in kind["validation_flags"]


# --- the rules check ----------------------------------------------------------------------------------------------

def test_a_different_amount_keeps_the_ais_flagged_with_the_rules_value_and_accept_all_skips_it() -> None:
    def rules_say_20(result: dict[str, Any]) -> None:
        for item in result["items"]:
            if item["field_name"] == "refrigerant_added" and item["normalized_value"] == 22:
                item["normalized_value"] = 20

    outcome, _ = run(REF, INVOICE, FakeAI(GOOD), rules_edit=rules_say_20, **ON)
    added = next(i for i in items_of(outcome, "refrigerant_added") if i["normalized_value"] == 22)
    assert AI_DISAGREES in added["validation_flags"] and added["ai_alternative"]["value"] == 20
    assert added["candidate_id"] not in {c["candidate_id"] for c in accept_all(outcome.outcome.result).accept}


def test_a_line_the_ai_misses_is_kept_from_the_rules_and_flagged() -> None:
    reply = invoice_reply(INVOICE, [FIRST, FIRST + 2])  # RTU-2 is missed
    outcome, _ = invoice_run(INVOICE, reply)
    missed = [i for i in items_of(outcome, "refrigerant_added") if i["normalized_value"] == 8]
    assert missed and "ai_did_not_read" in missed[0]["validation_flags"]
    assert missed[0]["candidate_id"] not in {c["candidate_id"] for c in accept_all(outcome.outcome.result).accept}
    assert len(items_of(outcome, "refrigerant_added")) == 3


def test_a_service_line_only_the_ai_read_is_a_suggestion_for_a_person() -> None:
    rows = [*INVOICE[:-3], (1, "03/20/2025 | RTU-3 | R-410A | Top-off | 9.9 | 0")]  # the rules never see it
    ai_rows = rows

    def drop_last(result: dict[str, Any]) -> None:
        result["items"] = [i for i in result["items"] if i.get("record_index") != 4]

    reply = invoice_reply(ai_rows, [FIRST, FIRST + 1, FIRST + 2, FIRST + 3])
    outcome, _ = run(REF, ai_rows, FakeAI(reply), rules_edit=drop_last, **ON)
    suggested = [i for i in items_of(outcome, "refrigerant_added") if i["normalized_value"] == 9.9]
    assert suggested and AI_SUGGESTED in suggested[0]["validation_flags"]


def test_a_different_gas_than_the_rules_holds_the_document() -> None:
    def rules_say_r22(result: dict[str, Any]) -> None:
        for item in result["items"]:
            if item["field_name"] == "refrigerant_type" and item["record_index"] == 1:
                item["normalized_value"] = "HCFC-22"

    outcome, _ = run(REF, INVOICE, FakeAI(GOOD), rules_edit=rules_say_r22, **ON)
    assert outcome.held and "different refrigerant" in outcome.held
    assert accept_all(outcome.outcome.result).accept == []


def test_a_different_equipment_than_the_rules_is_never_one_record_so_the_lines_stand_apart_and_flag() -> None:
    def rules_say_other(result: dict[str, Any]) -> None:
        for item in result["items"]:
            if item["field_name"] == "equipment_id" and item["record_index"] == 3:
                item["normalized_value"] = "Chiller-B"  # the same day, gas and amounts; another unit

    outcome, _ = run(REF, INVOICE, FakeAI(GOOD), rules_edit=rules_say_other, **ON)
    assert outcome.outcome.result["record_count"] == 4  # the AI's Chiller-A and the rules' Chiller-B: two records
    doubled = [i for i in items_of(outcome, "refrigerant_added") if i["normalized_value"] == 22]
    assert len(doubled) == 2 and all(af.POSSIBLE_DOUBLE_COUNT in i["validation_flags"] for i in doubled)
    assert all(i["candidate_id"] not in {c["candidate_id"] for c in accept_all(outcome.outcome.result).accept} for i in doubled)


def test_equipment_read_differently_on_a_record_the_other_reader_paired_by_day_and_gas_holds() -> None:
    ai = _row("2025-03-04", "RTU-1", "R-410A", 12.5, "a")
    rule = _rule("2025-03-04", "RTU-7", "R-410A", 12.5)
    read = af.Read(kinds=[("service_record", "Invoice", "L1")], records=[ai], spec=af.REFRIGERANT_SPEC)
    reasons = af.AiFirstExtraction._contradiction(read, [rule], [(0, 0)], af.REFRIGERANT_SPEC)
    assert reasons == ["the two readers read a different equipment for the same record"]
    same = af.AiFirstExtraction._contradiction(read, [_rule("2025-03-04", "RTU 1", "R-410A", 12.5)], [(0, 0)],
                                               af.REFRIGERANT_SPEC)
    assert same == []  # case and punctuation are not a different unit


def test_a_document_the_ai_does_not_read_as_a_service_record_or_log_is_held() -> None:
    outcome, _ = invoice_run(INVOICE, invoice_reply(INVOICE, [FIRST, FIRST + 1, FIRST + 2], kind="other"))
    assert outcome.held and "did not read all of this document as a refrigerant" in outcome.held


def test_a_supplier_invoice_the_ai_reads_is_held_for_a_person() -> None:
    outcome, _ = invoice_run(INVOICE, invoice_reply(INVOICE, [FIRST, FIRST + 1, FIRST + 2], kind="supplier_invoice"))
    assert outcome.held and "did not read all of this document" in outcome.held


def test_a_kind_word_of_another_spec_is_refused_by_the_reply_schema() -> None:
    from pydantic import ValidationError

    from backend.tests.services.test_ai_first_extraction import targets

    names = tuple(str(f["field_id"]) for f in af.asked_fields(targets(REF), af.REFRIGERANT_SPEC))
    model = af.output_model(names, af.REFRIGERANT_SPEC.document_kinds)
    with pytest.raises(ValidationError):
        model.model_validate({**GOOD, "document_kind": "fuel_log"})


# --- what the rules decided on purpose stays ---------------------------------------------------------------------

@pytest.mark.parametrize("note", [rx.RECOVERED_ONLY_NOTE, rx.RECOVERY_BILLING_NOTE, rx.RECOVERY_HELD_NOTE])
def test_gas_recovered_with_none_added_stays_the_rules_hold(note: str) -> None:
    def add_note(result: dict[str, Any]) -> None:
        result["notes"] = [note]

    outcome, _ = run(REF, INVOICE, FakeAI(GOOD), rules_edit=add_note, **ON)
    assert outcome.held and "recovered" in outcome.held and "Claude" not in outcome.held
    assert accept_all(outcome.outcome.result).accept == []


def test_a_supplier_invoice_stays_the_rules_hold() -> None:
    def add_note(result: dict[str, Any]) -> None:
        result["notes"] = [rx.PURCHASE_NOTE]

    outcome, _ = run(REF, INVOICE, FakeAI(GOOD), rules_edit=add_note, **ON)
    assert outcome.held and "supplier invoice" in outcome.held
    assert accept_all(outcome.outcome.result).accept == []


def test_a_note_the_rules_leave_for_the_reviewer_alone_is_no_hold() -> None:
    def add_note(result: dict[str, Any]) -> None:
        result["notes"] = [rx.TOTALS_NOTE, rx.POSSIBLE_SUMMARY_NOTE]

    outcome, _ = run(REF, INVOICE, FakeAI(GOOD), rules_edit=add_note, **ON)
    assert outcome.held is None


def test_the_rules_halts_all_stay() -> None:
    assert af.REFRIGERANT_SPEC.reopens_halts is False


# --- a technician is never asked ---------------------------------------------------------------------------------

def test_the_technician_is_never_asked_and_the_rules_reading_of_it_stays_untouched() -> None:
    ai = FakeAI(GOOD)

    def add_technician(result: dict[str, Any]) -> None:
        for item in result["items"]:
            if item["field_name"] == "technician":
                item["normalized_value"] = item["raw_value"] = "Jo Example"  # the rules read a technician on each record

    outcome, _ = run(REF, INVOICE, ai, rules_edit=add_technician, **ON)
    assert "technician" not in ai.calls[0]["system"]
    technicians = [i for i in outcome.outcome.result["items"] if i["field_name"] == "technician"]
    assert len(technicians) == 3 and all(i["normalized_value"] == "Jo Example" for i in technicians)
    assert all("ai_did_not_read" not in i["validation_flags"] for i in technicians)
    assert "Jo Example" not in str(outcome.outcome.warnings)


# --- pairing never crosses equipment ids ---------------------------------------------------------------------------

def _row(day: str, equipment: str | None, gas: str, added: float, line: str, recovered: float | None = None) -> af.AiRecord:
    record = af.AiRecord()
    for name, value in (("service_date", day), ("refrigerant_type", gas)) + ((("equipment_id", equipment),) if equipment else ()):
        record.add(af.Value(name, str(value), value, None, {}, 0.8, True))
    record.add(af.Value("refrigerant_added", str(added), added, "lb", {"source_reference_id": line}, 0.8, True))
    if recovered is not None:
        record.add(af.Value("refrigerant_recovered", str(recovered), recovered, "lb", {"source_reference_id": line + "r"}, 0.8, True))
    return record


def _rule(day: str, equipment: str | None, gas: str, added: float, recovered: float | None = None) -> dict[str, dict[str, Any]]:
    def item(value: Any, unit: str | None = None) -> dict[str, Any]:
        return {"normalized_value": value, "unit": unit, "raw_value": str(value), "validation_flags": []}

    out = {"service_date": item(day), "refrigerant_type": item(gas), "refrigerant_added": item(added, "lb")}
    if equipment:
        out["equipment_id"] = item(equipment)
    if recovered is not None:
        out["refrigerant_recovered"] = item(recovered, "lb")
    return out


def test_service_lines_of_one_day_never_pair_across_two_different_equipment_ids() -> None:
    ai = [_row("2025-03-04", "RTU-2", "R-410A", 12.5, "a")]
    rule = [_rule("2025-03-04", "RTU-1", "R-410A", 12.5)]  # the same day, gas and amount: another unit
    assert sorted(af.match(ai, rule, af.REFRIGERANT_SPEC), key=str) == [(0, None), (None, 0)]
    swapped_ai = [_row("2025-03-04", "RTU-2", "R-410A", 12.5, "a"), _row("2025-03-04", "RTU-1", "R-410A", 8, "b")]
    swapped_rules = [_rule("2025-03-04", "RTU-1", "R-410A", 12.5), _rule("2025-03-04", "RTU-2", "R-410A", 8)]
    # the amounts say one thing, the equipment another: a unit's own row is the one that is paired
    assert dict(af.match(swapped_ai, swapped_rules, af.REFRIGERANT_SPEC)) == {0: 1, 1: 0}


def test_same_day_lines_of_two_units_pair_by_equipment_then_by_the_amounts() -> None:
    ai = [_row("2025-03-04", "RTU-1", "R-410A", 12.5, "a"), _row("2025-03-04", "RTU-2", "R-410A", 8, "b", 1)]
    rule = [_rule("2025-03-04", "RTU-2", "R-410A", 8, 1), _rule("2025-03-04", "RTU-1", "R-410A", 12.5)]
    assert dict(af.match(ai, rule, af.REFRIGERANT_SPEC)) == {0: 1, 1: 0}


def test_a_line_with_the_same_equipment_and_day_pairs_by_the_gas_added_and_recovered_together() -> None:
    ai = [_row("2025-03-04", "RTU-1", "R-410A", 12.5, "a", 3), _row("2025-03-04", "RTU-1", "R-410A", 12.5, "b", 0)]
    rule = [_rule("2025-03-04", "RTU-1", "R-410A", 12.5, 0), _rule("2025-03-04", "RTU-1", "R-410A", 12.5, 3)]
    assert dict(af.match(ai, rule, af.REFRIGERANT_SPEC)) == {0: 1, 1: 0}


def test_an_equipment_the_rules_did_not_read_does_not_pull_another_units_row() -> None:
    ai = [_row("2025-03-04", "RTU-9", "R-410A", 99, "a"), _row("2025-03-04", "RTU-2", "R-410A", 5, "b")]
    rule = [_rule("2025-03-04", "RTU-2", "R-410A", 5)]
    pairs = af.match(ai, rule, af.REFRIGERANT_SPEC)
    assert (1, 0) in pairs and (0, None) in pairs


def test_one_record_left_on_each_side_is_never_paired_when_the_equipment_differs() -> None:
    pairs = af.match([_row("2025-03-04", "RTU-1", "R-410A", 12.5, "a")], [_rule("2025-03-09", "RTU-2", "R-410A", 12.5)],
                     af.REFRIGERANT_SPEC)
    assert sorted(pairs, key=str) == [(0, None), (None, 0)]


def test_a_line_with_no_equipment_on_one_side_still_pairs_on_day_and_amounts() -> None:
    pairs = af.match([_row("2025-03-04", None, "R-410A", 12.5, "a")], [_rule("2025-03-04", "RTU-1", "R-410A", 12.5)],
                     af.REFRIGERANT_SPEC)
    assert pairs == [(0, 0)]


def test_other_specs_pair_as_before() -> None:
    def record(start: str, quantity: float) -> af.AiRecord:
        r = af.AiRecord()
        r.add(af.Value("service_period_start", start, start, None, {}, 0.8, True))
        r.add(af.Value("service_period_end", start, start, None, {}, 0.8, True))
        r.add(af.Value("activity_quantity", str(quantity), quantity, "therm", {}, 0.8, True))
        return r

    rule = {"service_period_start": {"normalized_value": "2025-01-01"}, "service_period_end": {"normalized_value": "2025-01-01"},
            "activity_quantity": {"normalized_value": 5, "unit": "therm"}}
    assert af.match([record("2025-01-01", 5)], [rule]) == [(0, 0)]


def test_a_line_printed_on_both_sides_of_a_part_boundary_is_counted_once_and_two_genuine_lines_stay_two() -> None:
    spec = af.REFRIGERANT_SPEC
    same = af.merge_records([[_row("2025-03-04", "RTU-1", "R-410A", 12.5, "p1:l9")],
                             [_row("2025-03-04", "RTU-1", "R-410A", 12.5, "p1:l9")]], spec)
    assert len(same) == 1 and not same[0].conflicts
    two = af.merge_records([[_row("2025-03-04", "RTU-1", "R-410A", 12.5, "p1:l9")],
                            [_row("2025-03-04", "RTU-1", "R-410A", 12.5, "p2:l1")]], spec)
    assert len(two) == 2  # two services of one unit the same day, on two printed lines


def test_a_gas_the_ai_read_with_no_amount_is_no_record() -> None:
    doc = Doc(INVOICE)
    record = {"readings": [doc.reading("service_date", FIRST, 0), doc.reading("equipment_id", FIRST, 1),
                           doc.reading("refrigerant_type", FIRST, 2)]}
    outcome, _ = invoice_run(INVOICE, {**GOOD, "records": [record]})
    assert "record_without_quantity 1" in " ".join(str(w) for w in outcome.outcome.warnings)


def test_the_equipments_full_charge_is_a_reading_but_no_record_by_itself() -> None:
    doc = Doc(INVOICE)
    record = {"readings": [doc.reading("service_date", FIRST, 0), doc.reading("refrigerant_type", FIRST, 2),
                           doc.reading("equipment_capacity", FIRST, 4, "lb")]}
    outcome, _ = invoice_run(INVOICE, {**GOOD, "records": [record]})
    assert "record_without_quantity 1" in " ".join(str(w) for w in outcome.outcome.warnings)


# --- the golden entry, the other specs, the harness ---------------------------------------------------------------

def test_the_spec_is_in_the_harness_run() -> None:
    from backend.tools.accuracy import ai_first_compare as cmp

    assert "refrigerant" in cmp.switched_on().split(",")
    assert "refrigerant" in af.chosen_specs(settings(ai_first_types=cmp.switched_on()))


# --- nothing is silently lost -------------------------------------------------------------------------------------

@pytest.mark.parametrize("printed", ["—", "??", "n/a", "-"])
def test_a_gas_text_that_is_no_word_is_kept_as_printed_flagged_and_holds_the_document(printed: str) -> None:
    rows = [*HEAD, RTU1, (1, f"03/09/2025 | RTU-9 | {printed} | Top-off | 5.0 | 0")]
    outcome, _ = invoice_run(rows, invoice_reply(rows, [FIRST, FIRST + 1]))
    gas = by(outcome.outcome.result["items"], "refrigerant_type")[2]
    assert gas["raw_value"] == printed and gas["normalized_value"] == printed
    assert "value_not_in_allowed_values" in gas["validation_flags"]
    assert outcome.held and "refrigerant other than" in outcome.held
    assert "fuel_not_recognised" not in " ".join(str(w) for w in outcome.outcome.warnings)
    assert accept_all(outcome.outcome.result).accept == []


def test_a_truly_empty_gas_cell_stays_empty() -> None:
    doc = Doc(INVOICE)
    record = service(doc, FIRST)
    record["readings"] = [r for r in record["readings"] if r["field_name"] != "refrigerant_type"]
    record["readings"].append({**doc.reading("refrigerant_type", FIRST, 2), "value": " "})
    outcome, _ = invoice_run(INVOICE, {**GOOD, "records": [record]})
    assert "empty_value 1" in " ".join(str(w) for w in outcome.outcome.warnings)
    assert not any(i["field_name"] == "refrigerant_type" and i["normalized_value"] == " " for i in outcome.outcome.result["items"])


@pytest.mark.parametrize("readings", [
    {"refrigerant_type": "R-410A top-up incl. parts", "refrigerant_added": "4.2", "refrigerant_added:unit": "lb"},
    {"refrigerant_type": "Parts incl. R-22 charge"}, {"refrigerant_type": "Labour + HFC-134a"},
    {"refrigerant_type": "Fee for HFO-1234yf"}, {"refrigerant_type": "Freight SF6 cylinder"},
    {"refrigerant_type": "Parts and FM-200"}, {"refrigerant_type": "R-9999 labour"},
    {"refrigerant_type": "Parts", "refrigerant_added": "4.2", "refrigerant_added:unit": "lb"},
    {"refrigerant_type": "Travel", "refrigerant_recovered": "2", "refrigerant_recovered:unit": "kg"},
])
def test_a_line_with_a_gas_token_or_a_weight_of_gas_is_never_dropped(readings: dict[str, str]) -> None:
    assert af.drop_non_refrigerant_line(readings) is None


@pytest.mark.parametrize("readings", [
    {"refrigerant_type": "Parts - filter drier"}, {"refrigerant_type": "Parts – filter drier"},
    {"refrigerant_type": "Labour", "refrigerant_added": "5.5", "refrigerant_added:unit": "hrs"},
    {"refrigerant_type": "Travel"}, {"refrigerant_type": "Sales tax"}, {"refrigerant_type": "Environmental fee"},
])
def test_only_pure_labour_parts_fee_tax_and_travel_lines_are_dropped(readings: dict[str, str]) -> None:
    assert af.drop_non_refrigerant_line(readings) == "non_refrigerant_line"
