"""Figures in thousands or millions in the AI-first read, by scripted answers (made-up data): the readers' rule decides,
a figure the AI multiplied itself is not multiplied again, and a hold from either reader stays."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services import ai_first_extraction as af
from backend.app.services.ai_locator import row_lines
from backend.app.services.ai_scales import PageScales
from backend.app.services.extraction_service import ExtractionService
from backend.tests.services.test_ai_first_extraction import FakeAI, accept_all, pdf, rd, run, targets

HELD = "unit_ambiguous"
SPECS = ",".join(af.SPECS)
# type, unit, title, headings, the row's first cells, measure, (field, its text) of the row, document kind, stored / printed
KINDS: dict[str, tuple[Any, ...]] = {
    "gas": ("CT-S1-FUELQTY", "therms", "Quarry Lane natural gas usage 2025", ["Meter", "Start date", "End date"],
            ["M-7", "01/01/2025", "01/31/2025"], "activity_quantity",
            [("service_period_start", 1), ("service_period_end", 2)], "natural_gas_bill", 0.1),
    "fleet": ("CT-S1-MOBFUEL", "gallons", "Quarry Lane fleet diesel fuel log 2025", ["Vehicle", "Date", "Fuel type"],
              ["TRK-10", "01/01/2025", "Diesel"], "activity_quantity",
              [("transaction_date", 1), ("fuel_type", 2)], "fuel_log", 1),
    "electricity": ("CT-S2-ELEC", "kWh", "Quarry Lane electricity usage 2025", ["Meter", "Start date", "End date"],
                    ["E-7", "01/01/2025", "01/31/2025"], "activity_quantity",
                    [("service_period_start", 1), ("service_period_end", 2)], "electricity_bill", 0.001),
    "steam": ("CT-S2-THERMAL", "lb", "Quarry Lane district steam usage 2025", ["Meter", "Start date", "End date"],
              ["S-7", "01/01/2025", "01/31/2025"], "activity_quantity",
              [("service_period_start", 1), ("service_period_end", 2)], "thermal_bill", 1),
    "refrigerant": ("CT-S1-REFRSVC", "lb", "Quarry Lane refrigerant service log 2025", ["Service date", "Equipment", "Refrigerant"],
                    ["01/01/2025", "RTU-1", "R-410A"], "refrigerant_added",
                    [("service_date", 0), ("refrigerant_type", 2)], "service_record", 1),
}


def table(kind: str, heading: str, *, note: str | None = None) -> list[tuple[int, str]]:
    _, _, title, heads, lead, *_ = KINDS[kind]
    word = {"fleet": "Quantity", "steam": "Steam used", "refrigerant": "Refrigerant added"}.get(kind, "Usage")
    rows = [(1, title), (1, " | ".join([*heads, f"{word} ({heading})"])), (1, " | ".join([*lead, "1,250"]))]
    return [*rows, (1, note)] if note else rows


def read(kind: str, rows: list[tuple[int, str]], value: str, unit: str, *, quote: str = "1,250", line: str | None = None,
         rules_edit: Any = None) -> tuple[dict[str, Any], af.AiFirstOutcome]:
    """The quantity as persisted, when the AI answers ``value`` and ``unit`` for the row that prints 1,250."""

    type_id, _, title, _, lead, measure, others, document_kind, _ = KINDS[kind]
    at = {x.text: x.alias for x in row_lines(pdf(rows))}
    readings = [rd(measure, value, quote, line or at["1,250"], unit),
                *(rd(name, lead[i], lead[i], at[lead[i]]) for name, i in others)]
    outcome, _ = run(type_id, rows, FakeAI({"document_kind": document_kind, "kind_quote": title, "kind_line": "L1",
                                            "document_values": [], "records": [{"readings": readings}]}),
                     ai_first_types=SPECS, rules_edit=rules_edit)
    found = [i for i in outcome.outcome.result["items"] if i["field_name"] == measure and i["normalized_value"] is not None]
    assert len(found) == 1
    return found[0], outcome


def stored(kind: str, printed: float) -> Any:
    return pytest.approx(printed * KINDS[kind][-1])


ANSWERS = [("1,250", "{u}"), ("1,250", "'000 {u}"), ("1,250,000", "{u}"), ("1,250,000", "'000 {u}"), ("1250000", "{u}")]


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize(("value", "unit"), ANSWERS)
def test_a_heading_in_thousands_is_multiplied_once_however_the_ai_answers(kind: str, value: str, unit: str) -> None:
    u = KINDS[kind][1]
    item, outcome = read(kind, table(kind, f"'000 {u}"), value, unit.format(u=u))
    assert item["normalized_value"] == stored(kind, 1_250_000)
    assert HELD not in item["validation_flags"] and af.AI_DISAGREES not in item["validation_flags"]


@pytest.mark.parametrize("kind", KINDS)
def test_a_plain_column_stays_as_printed(kind: str) -> None:
    u = KINDS[kind][1]
    item, _ = read(kind, table(kind, u), "1,250", u)
    assert item["normalized_value"] == stored(kind, 1_250) and HELD not in item["validation_flags"]


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("value", ["1,250", "1,250,000"])
def test_a_note_never_multiplies_the_printed_number_is_kept_and_held(kind: str, value: str) -> None:
    u = KINDS[kind][1]
    item, outcome = read(kind, table(kind, u, note="All figures in thousands"), value, u)
    assert item["normalized_value"] == stored(kind, 1_250) and HELD in item["validation_flags"]
    plan = accept_all({**outcome.outcome.result, "canonical_type_id": KINDS[kind][0]})
    assert item["candidate_id"] not in [one.get("candidate_id") for one in plan.accept]


@pytest.mark.parametrize("kind", KINDS)
def test_a_scale_only_the_ai_states_is_held(kind: str) -> None:
    u = KINDS[kind][1]
    item, _ = read(kind, table(kind, u), "1,250", f"'000 {u}")
    assert item["normalized_value"] == stored(kind, 1_250) and HELD in item["validation_flags"]


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("value", ["1,250", "1,250,000"])
def test_a_quote_of_the_whole_line(kind: str, value: str) -> None:
    u = KINDS[kind][1]
    rows = table(kind, u)
    rows[-1] = (1, rows[-1][1].replace("1,250", f"1,250 thousand {u}"))
    cell = f"1,250 thousand {u}"
    item, _ = read(kind, rows, value, u, quote=cell, line={x.text: x.alias for x in row_lines(pdf(rows))}[cell])
    if kind == "steam":  # "thousand lb" is a unit of its own there (klb), and no scale
        assert (item["normalized_value"], item["unit"]) == (1_250, "klb")
    else:
        assert item["normalized_value"] == stored(kind, 1_250_000)
    assert HELD not in item["validation_flags"]
    assert af.AI_QUOTE_NOT_FOUND not in item["validation_flags"]


@pytest.mark.parametrize(("kind", "unit_cell", "said"), [
    ("gas", "kg", "metric_ton"), ("gas", "scf", "Mcf"), ("steam", "lb", "Mlb"), ("electricity", "kWh", "MWh")])
def test_a_scale_the_ai_put_in_its_unit_is_not_multiplied_again(kind: str, unit_cell: str, said: str) -> None:
    _, _, title, heads, lead, *_ = KINDS[kind]
    rows = [(1, title), (1, " | ".join([*heads, "Usage (000)", "Unit"])), (1, " | ".join([*lead, "1,250", unit_cell]))]
    item, _ = read(kind, rows, "1,250", said)
    assert item["normalized_value"] == 1_250 and HELD in item["validation_flags"]
    own, _ = read(kind, rows, "1,250", unit_cell)
    assert own["normalized_value"] == (1_250 if kind == "electricity" else 1_250_000)
    assert HELD not in own["validation_flags"]


def test_a_unit_the_page_does_not_print_is_not_multiplied() -> None:
    _, _, _, heads, lead, *_ = KINDS["electricity"]
    rows = [(1, "Quarry Lane usage 2025"), (1, " | ".join([*heads, "Usage (000)"])), (1, " | ".join([*lead, "1,250"]))]
    item, _ = read("electricity", rows, "1,250", "kWh")
    assert item["normalized_value"] == 1.25 and HELD in item["validation_flags"]


def test_a_hold_of_the_rules_stays_and_the_two_do_not_agree() -> None:
    def hold(result: dict[str, Any]) -> None:
        for item in result["items"]:
            if item["field_name"] == "activity_quantity":
                item["validation_flags"] = [*(item.get("validation_flags") or []), HELD]

    rows = table("gas", "'000 therms")
    clear, agreed = read("gas", rows, "1,250", "therms")
    item, outcome = read("gas", rows, "1,250", "therms", rules_edit=hold)
    assert HELD not in clear["validation_flags"] and HELD in item["validation_flags"]
    assert item["normalized_value"] == clear["normalized_value"]
    assert item["confidence"] <= clear["confidence"]


def test_a_mark_on_another_row_says_nothing_of_the_others() -> None:
    rows = [*table("gas", "therms"), (1, "Prior year usage ('000 therms) | 21")]
    item, _ = read("gas", rows, "1,250", "therms")
    assert item["normalized_value"] == stored("gas", 1_250)


# --- a scan whose text cannot be read: the quote and the unit alone ---------------------------------------------------

@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize(("value", "unit", "quote", "printed", "held"), [
    ("1,250", "{u}", "1,250 {u}", 1_250, False),
    ("1,250", "'000 {u}", "1,250", 1_250_000, False),
    ("1,250", "{u}", "1,250 thousand {u}", 1_250_000, False),
    ("1,250,000", "{u}", "1,250 thousand {u}", 1_250_000, False),  # the AI multiplied it
    ("1,250,000", "'000 {u}", "1,250", 1_250_000, False),
    ("3,700", "{u}", "1,250 thousand {u}", 3_700, True),  # not the quoted figure
    ("1,250", "million {u}", "1,250 thousand {u}", 1_250, True),  # two scales
    ("1,250", "{u}", "1,250 (000)", 1_250, True),  # a unit the quote does not print
])
def test_a_scan_without_text(kind: str, value: str, unit: str, quote: str, printed: int, held: bool) -> None:
    type_id, u, *_, measure, _, _, _ = KINDS[kind]
    parser_output = pdf([(1, "~ ~ ~")])
    lines = row_lines(parser_output)
    spec = af.specs_of(type_id)[0]
    target = next(t for t in af.asked_fields(targets(type_id), spec) if t["field_id"] == measure)
    got = af.check_value(
        af.SimpleNamespace(field_name=measure, value=value, unit=unit.format(u=u), quote=quote.format(u=u), line="L9"),
        target, lines, lines, lambda _: 0.9, False, "DOC-1", type_id, 1,
        PageScales(parser_output, thermal=kind == "steam"), spec, {"fuel_type": "natural_gas", "energy_type": "steam"})
    assert isinstance(got, af.Value) and not got.located
    assert got.normalized == stored(kind, printed) and (HELD in got.flags) is held


def test_a_saved_value_keeps_its_scale() -> None:
    value = af.Value("activity_quantity", "1250000", 125_000, "MMBtu", {}, 0.5, True, "therm", True, (HELD,), "1,250", True)
    saved = af._roundtrip(af._pack(("gas", "", ""), [value], [[value]], {}, 2))
    assert value in [v for part in vars(af._unpack(saved)).values() if isinstance(part, list) for v in part if isinstance(v, af.Value)]


def test_the_rules_and_the_ai_agree_on_a_multiplied_figure() -> None:
    rows = table("electricity", "'000 kWh")
    rule = ExtractionService().extract({"parser_output": pdf(rows), "extraction_targets": targets("CT-S2-ELEC"),
                                        "evidence_id": "EV-1"})
    figure = next(i for i in rule["items"] if i["field_name"] == "activity_quantity")
    item, _ = read("electricity", rows, "1,250", "kWh")
    assert item["normalized_value"] == figure["normalized_value"] == 1_250


@pytest.mark.parametrize("value", ["1,250", "1,250,000"])
@pytest.mark.parametrize("note", ["All quantities in thousands", "Usage shown in thousands of kWh"])
def test_a_note_above_an_electricity_table_multiplies_once_and_the_figure_waits(note: str, value: str) -> None:
    rows = table("electricity", "kWh")
    item, _ = read("electricity", [rows[0], (1, note), *rows[1:]], value, "kWh")
    assert item["normalized_value"] == pytest.approx(1_250) and HELD in item["validation_flags"]
    assert af.AI_DISAGREES not in item["validation_flags"]


@pytest.mark.parametrize("kind", [k for k in KINDS if k != "electricity"])
def test_a_note_above_another_table_keeps_the_printed_number(kind: str) -> None:
    rows, u = table(kind, KINDS[kind][1]), KINDS[kind][1]
    item, _ = read(kind, [rows[0], (1, "All quantities in thousands"), *rows[1:]], "1,250", u)
    assert item["normalized_value"] == stored(kind, 1_250) and HELD in item["validation_flags"]


def test_a_note_about_revenue_over_an_electricity_table_changes_nothing() -> None:
    rows = table("electricity", "kWh")
    item, _ = read("electricity", [rows[0], (1, "Revenue in thousands"), *rows[1:]], "1,250", "kWh")
    assert item["normalized_value"] == pytest.approx(1.25) and HELD not in item["validation_flags"]
