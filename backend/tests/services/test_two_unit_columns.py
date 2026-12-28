"""A gas table with each row's usage in CCF and in therms is one quantity a row, therms first (PRO-144)."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services import stationary_combustion_extractor as gas
from backend.app.services.ai_extraction import AI_DISAGREES
from backend.app.services.ai_first_extraction import AI_DID_NOT_READ
from backend.tests.services.test_ai_first_extraction import GAS, FakeAI, aliases, by, rd, run
from backend.tests.services.test_utility_bill_layouts import _records

HEAD = "Harbor Gas Cooperative\nNatural gas usage download\n"
COLUMNS = "Period start\tPeriod end\tCCF used\tTherms per CCF\tTherms billed\n"
ROWS = ["01/01/2025\t01/31/2025\t1,000\t1.05\t1,050\n", "02/01/2025\t02/28/2025\t900\t1.04\t936\n",
        "03/01/2025\t03/31/2025\t800\t1.05\t840\n"]


def _read(text: str) -> list[dict[str, dict]]:
    return _records(gas.StationaryCombustionExtractor(), gas.CANONICAL_TYPE_ID, text)


def _values(records: list[dict[str, dict]], field: str) -> list[Any]:
    return [r[field]["normalized_value"] if field in r else None for r in records]


@pytest.mark.parametrize("columns,rows", [
    (COLUMNS, ROWS),
    ("Period start\tPeriod end\tUsage (CCF)\tUsage (therms)\n",
     [r.replace("\t1.05", "").replace("\t1.04", "") for r in ROWS]),  # no factor column: the ratio holds on every row
])
def test_a_paired_row_is_one_record_in_therms_with_the_ccf_beside_it(columns: str, rows: list[str]) -> None:
    records = _read(HEAD + columns + "".join(rows))
    assert _values(records, "activity_quantity") == [105, 93.6, 84]
    assert _values(records, "alternate_quantity") == [1000, 900, 800]


@pytest.mark.parametrize("columns,rows", [
    (COLUMNS, [ROWS[0], ROWS[1].replace("936", "1,400"), ROWS[2]]),  # one row is not at its factor
    ("Period start\tPeriod end\tNorth CCF\tSouth therms\n",
     [r.replace("\t1.05", "").replace("\t1.04", "") for r in ROWS]),  # two usages, not one in two units
    ("Period start\tPeriod end\tCCF used\tTherms billed\n",
     ["01/01/2025\t01/31/2025\t1,000\t900\n", "02/01/2025\t02/28/2025\t900\t1,080\n"]),  # no steady ratio
])
def test_columns_that_are_not_proved_one_usage_are_left_as_they_were(columns: str, rows: list[str]) -> None:
    text = HEAD + columns + "".join(rows)
    extractor = gas.StationaryCombustionExtractor()
    parsed = {"pages": [{"page_number": 1, "text": text}], "tables": [], "text_blocks": [
        {"block_id": "b1", "page_number": 1, "text": text}]}
    assert extractor._pair_unit_columns(extractor._rows(parsed))[1] == []
    assert not any(_values(_read(text), "alternate_quantity"))


def test_the_ai_read_of_a_month_matches_the_rule_read_of_it() -> None:
    rows = [(1, "Harbor Gas Cooperative - Natural Gas Annual Statement"), (1, "Account Number NW-4410-2291"),
            (1, "Period start | Period end | CCF used | Therms per CCF | Therms billed"),
            *[(1, r.strip().replace("\t", " | ")) for r in ROWS]]
    at = aliases(rows)
    reply = {"document_kind": "natural_gas_bill", "kind_quote": "Natural Gas Annual Statement", "kind_line": "L1",
             "document_values": [], "records": [{"readings": [
                 rd("service_period_start", start, start, at[start]), rd("service_period_end", end, end, at[end]),
                 rd("activity_quantity", billed, billed, at[billed], "therm")]}
                 for start, end, *_, billed in (r.strip().split("\t") for r in ROWS)]}
    outcome, _ = run(GAS, rows, FakeAI(reply))
    items = outcome.outcome.result["items"]
    assert outcome.outcome.result["record_count"] == 3
    assert {i: q["normalized_value"] for i, q in by(items, "activity_quantity").items()} == {1: 105, 2: 93.6, 3: 84}
    assert {i: q["normalized_value"] for i, q in by(items, "alternate_quantity").items()} == {1: 1000, 2: 900, 3: 800}
    read = [i for i in items if i["field_name"] in ("activity_quantity", "service_period_start", "service_period_end")]
    assert not any(set(i["validation_flags"]) & {AI_DISAGREES, AI_DID_NOT_READ} for i in read)
