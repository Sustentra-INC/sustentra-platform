"""PRO-161: showing a quantity as the document prints it moves no figure.

``figures_before.json`` holds what the recalculation gave for these documents on the commit before the change
(5b66d2da): each line's Step 1 total, Step 2 result and tCO2e with ``repr`` floats, and a digest of the
lines with their full working and the category and scope totals. Each document is
calculated in every unit a bill is printed in, with its record accepted, edited, accepted in bulk, read again, and
accepted one value at a time. Fictional data only.

To write the file again (only on purpose): ``AS_PRINTED_WRITE=1 pytest backend/tests/api/test_as_printed_figures.py``.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

import pytest

from backend.app.domain import fuel_units
from backend.app.services import ef_source
from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.tests.added_values_support import EVIDENCE, extraction_result, item
from backend.tests.api.test_document_total_sequences import ORG, MemoryDriver
from backend.tests.document_total_model import DOC, KENT

FILE = Path(__file__).parent.parent / "fixtures" / "as_printed" / "figures_before.json"
FUEL, POWER = "CT-S1-FUELQTY", "CT-S2-ELEC"
UNITS = {FUEL: ("therm", "Dth", "MMBtu", "kWh", "MWh", "GJ", "Btu", "ccf", "Mcf", "scf", "m3"), POWER: ("kWh", "MWh")}
MONTHS = (1284.0, 9781.0, 43067.3)
WAYS = ("accepted", "edited", "bulk", "read_again", "one_by_one", "one_record")
SHARE_FOLLOWS = "the consolidated share follows the consolidation approach confirmed in Methodology review"
SHOWN_ONLY = {"printed", "as_printed"}  # what the change adds beside the figures


def read(type_id: str, unit: str, months: tuple[float, ...] = MONTHS, heat: str | None = None) -> list[dict[str, Any]]:
    """What the reader makes of a sheet of months printed in ``unit``: the number as printed beside the stored figure."""

    out = []
    for index, printed in enumerate(months):
        if type_id == FUEL:
            stored = fuel_units.normalize_quantity(printed, unit) if fuel_units.canonical_unit(unit) else None
            value, to = (stored.value, stored.unit) if stored else (fuel_units.convert(printed, unit, "MMBtu"), "MMBtu")
        else:
            value, to = fuel_units.convert(printed, unit, "MWh"), "MWh"
        flags = ["unit_converted"] if to != unit else []
        number = None if len(months) == 1 else index
        rows = [("activity_quantity", value, to, flags, f"{printed:,.1f}"), ("activity_unit", to, None, flags, unit),
                ("service_period_start", f"2025-{index + 1:02d}-01", None, [], None),
                ("service_period_end", f"2025-{index + 1:02d}-28", None, [], None),
                ("facility_name", KENT, None, [], None),
                ("fuel_type", "natural_gas", None, [], None) if type_id == FUEL else ("energy_type", "electricity", None, [], None)]
        if heat is not None:
            rows.append(("heat_content", float(heat) * 0.1 / 100, "MMBtu/scf", ["unit_converted"], heat))
        for name, amount, amount_unit, marks, raw in rows:
            one = item(name, amount, amount_unit, record_index=number, document_id=DOC, flags=marks)
            if raw is not None:
                one["raw_value"] = raw
            if name == "heat_content":
                one["source_reference"]["text_snippet"] = f"CCF used 100 Therm factor {heat}"
            one["record_key"] = one["source_reference"]["record_key"] = f"r{index}:M{index}"
            out.append(one)
    return out


def store(driver: MemoryDriver, items: list[dict[str, Any]], type_id: str) -> None:
    driver.store.results.setdefault(DOC, []).append(extraction_result(
        copy.deepcopy(items), str(ORG), document_id=DOC, evidence_id=EVIDENCE, canonical_type_id=type_id))


def without_line_choices(value: dict[str, Any]) -> dict[str, Any]:
    """PRO-162 came after the file: a line's GWP set is a choice, and its source can be one Methodology did not accept. As
    the trace said it before (only what can be picked: no figure is in it)."""

    if isinstance(value.get("choices"), list):
        value = {**value, "choices": [c for c in value["choices"] if c["id"] != "gwp_set"]}
    if value.get("why_not") == SHARE_FOLLOWS:  # its words since 29 Dec: a share typed in Setup is no longer named
        value = {**value, "why_not": f"{SHARE_FOLLOWS} (or the share typed in Setup when none is)"}
    if value.get("id") == "ef_source" and "options" in value:
        named = [{**o, "label": ef_source.label_of(o["id"])} for o in value["options"]]  # not the panel's own name for Hub 2025
        value = {**value, "options": [o if o["id"] == value["chosen"] else {
            **{k: v for k, v in o.items() if k not in ("code", "why_unavailable")}, "available": False,
            "code": ef_source.NOT_ACCEPTED_FLAG, "why_unavailable": ef_source.not_accepted_why(o["id"])} for o in named]}
    return value


def figures(driver: MemoryDriver) -> Any:
    """The recalculation without the times and random ids it carries, and without what is only shown."""

    def plain(value: Any) -> Any:
        if isinstance(value, dict):
            value = without_line_choices(value)
            return {k: plain(v) for k, v in sorted(value.items()) if k not in SHOWN_ONLY}
        if isinstance(value, list):
            return [plain(v) for v in value]
        return repr(value) if isinstance(value, float) else re.sub(r"total-[0-9a-f-]+", "total-ID", value) if isinstance(value, str) else value

    service = EngagementRecalculationService(driver.store, driver.store, driver.store)
    result = service.recalculate(driver.engagement, lambda record: True, {DOC: driver.payload}, with_traces=True)
    kept = plain({k: result[k] for k in ("calculation_lines", "categories", "scope_totals")})
    lines = [[line["step1"]["total"], (line.get("step2") or {}).get("result"), (line.get("results") or {}).get("total_co2e_t")]
             for line in kept["calculation_lines"]]
    assert lines
    # the figures a person can read, and a digest of everything: the lines with their traces, and the totals
    return {"lines": lines, "all": hashlib.sha256(json.dumps(kept, sort_keys=True, default=str).encode()).hexdigest()}


def play(monkeypatch: pytest.MonkeyPatch, type_id: str, unit: str, way: str, heat: str | None = None) -> Any:
    driver = MemoryDriver(monkeypatch)
    driver.setup([{"facilityId": "F1", "name": KENT, "egridSubregion": "NWPP", "address": "1 Mill Road, Kent, WA 98032"}])
    items = read(type_id, unit, MONTHS[2:] if way == "one_record" else MONTHS, heat)
    store(driver, items, type_id)
    if way == "one_by_one":
        driver.accept_others(items)
    elif way == "bulk":
        assert driver.accept_all()[0] == 200
    else:
        shown = driver.show()
        assert "record" in shown, shown
        if way == "edited":
            record = {**shown["record"], "quantity": {**shown["record"]["quantity"], "number": "54,200.5", "unit": unit}}
            status, body = driver.save(record, shown["version"])
            assert status == 200, body
        status, body = driver.accept()
        assert status == 200, body
        if way == "read_again":
            store(driver, items, type_id)
    return figures(driver)


CASES = [(t, u, w, None) for t, units in UNITS.items() for u in units for w in WAYS] + [
    (FUEL, u, w, "1.0370") for u in ("therm", "ccf") for w in WAYS]


@pytest.mark.parametrize(("type_id", "unit", "way", "heat"), CASES)
def test_no_figure_moves(monkeypatch: pytest.MonkeyPatch, type_id: str, unit: str, way: str, heat: str | None) -> None:
    now = play(monkeypatch, type_id, unit, way, heat)
    name = "/".join((type_id, unit, way, *([heat] if heat else [])))
    if os.environ.get("AS_PRINTED_WRITE"):
        kept = json.loads(FILE.read_text()) if FILE.exists() else {}
        FILE.write_text(json.dumps({**kept, name: now}, sort_keys=True, indent=0) + "\n")
        return
    assert now == json.loads(FILE.read_text())[name]
