"""PRO-97: what migration 0062 does to a document's saved moves."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[2] / "migrations" / "versions" / "0062_company_wide_lines.py"
_SPEC = importlib.util.spec_from_file_location("migration_0062", _PATH)
m = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(m)

GAS = "s1:stationary:natural-gas:"


@pytest.mark.parametrize("key", [
    GAS + "company", GAS + "own-boiler-room", "s1:mobile:diesel-fuel:vg-trucks", "s2:purchased_energy:steam:fac-kc01",
    "biogenic:biogenic:bagasse:fac-kc01", "s2:purchased_energy:electricity:grid-nyup", "stationary:general",
    "supporting:unassigned"])
def test_a_key_that_is_no_old_system_line_is_kept(key: str) -> None:
    assert m.company_key(key, set(), set()) == key


def test_old_facility_lines_become_the_company_line_unless_kept_or_planned() -> None:
    old = GAS + "fac-kc01"
    assert m.company_key(old, set(), set()) == GAS + "company"
    assert m.company_key("s2:purchased_energy:electricity:fac-kc01", set(), set()) == \
        "s2:purchased_energy:electricity:company"
    assert m.company_key(old, {old}, set()) == old
    assert m.company_key(old, set(), {"stationary:natural-gas"}) == old


def test_a_documents_moves_are_rewritten_and_the_old_ones_kept() -> None:
    kc, stl = GAS + "fac-kc01", GAS + "fac-stl2"
    noted = {stl: {"by": "A"}}
    payload = {"documentId": "D", "placements": [{"from": kc, "to": stl}], "placedOn": noted}
    out = m.rewritten(payload, set(), set())
    company = GAS + "company"
    assert out["placements"] == [{"from": company, "to": company}]  # still the person's pick
    assert out["placedOn"] == {company: {"by": "A", "picked": True}}
    assert out[m.BEFORE] == {"placements": payload["placements"], "placedOn": noted, "wrote": out["placements"]}


def test_a_move_out_of_general_is_marked_and_nothing_else_is_touched() -> None:
    to = GAS + "own-x"
    out = m.rewritten({"placements": [{"from": "stationary:general", "to": to}]}, {to}, set())
    assert out["placements"] == [{"from": "stationary:general", "to": to, "fromNoLine": True}]
    assert m.rewritten({"placements": [{"from": GAS + "company", "to": to}]}, {to}, set()) is None
    assert m.rewritten({"other": 1}, set(), set()) is None
