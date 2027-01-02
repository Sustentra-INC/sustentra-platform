"""PRO-132, the review of 0d4cbc29: a heat content (HHV) entered for one fuel of a line is never used for another one, it can
be changed and taken back when a second fuel joins its line, and a factor saved for the gallons is never shown or used on a
part that comes later. Choosing the bills' heat content is not refused because another change is saved on the line.

Hand-worked (Subpart C, GWP AR5 28 / 265). Distillate: 73.96 kg CO2, kerosene 75.20, both 3 g CH4 and 0.6 g N2O per MMBtu.
1,000 gal x 0.138 = 138 MMBtu; 300 MMBtu; 700 gal of kerosene x 0.135 = 94.5 MMBtu.
"""

from __future__ import annotations

import copy
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.api import evidence_tree
from backend.app.main import app
from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.tests.api.test_bill_hhv_choice import add_bills
from backend.tests.api.test_calculation_line_review import BASE, Rows, rows  # noqa: F401 - the fixtures
from backend.tests.api.test_ef_source_choice import LINES, add_fuel, stationary
from backend.tests.api.test_heat_content_box import OIL, _box, _enter, _id, _served, subpart_c  # noqa: F401
from backend.tests.api.test_heat_content_keeps_changes import _as_saved_before, _change_ef
from backend.tests.api.test_recalculation import wired  # noqa: F401 - the fixture
from backend.tests.services.company_column import test_company_method as company
from backend.tests.services.test_engagement_recalculation_service import FakeStore

OTHER = 3e-6 * 28 + 0.6e-6 * 265  # CH4 and N2O, t CO2e per MMBtu
DISTILLATE, KEROSENE = 73.96e-3 + OTHER, 75.20e-3 + OTHER
GALLONS, ENERGY, KERO = 138 * DISTILLATE, 300 * DISTILLATE, 94.5 * KEROSENE
KEY = "s1:stationary:distillate-fuel-oil-no-2:"


@pytest.fixture
def line(subpart_c: FakeStore, monkeypatch: pytest.MonkeyPatch) -> FakeStore:  # noqa: F811
    """Every kerosene bill is on the distillate line (moved there by a reviewer)."""

    async def moved(db: Any, engagement: dict[str, Any]) -> dict[str, Any]:  # noqa: ANN401
        place = stationary_place["anchor"]
        return {d["document_id"]: {"placements": [{"from": f"s1:stationary:kerosene:{place}", "to": KEY + place}]}
                for d in subpart_c.documents if str(d["document_id"]).startswith("K")}

    stationary_place = {"anchor": ""}
    with TestClient(app) as client:
        add_fuel(subpart_c, OIL, 1, "MMBtu", "PROBE")
        stationary_place["anchor"] = stationary(client, "distillate")["key"].removeprefix(KEY)
    subpart_c.documents.clear()
    monkeypatch.setattr(evidence_tree, "document_decisions", moved)
    return subpart_c


def _remove(store: FakeStore, document: str) -> None:
    store.documents[:] = [d for d in store.documents if d["document_id"] != document]


GAL, KGAL = "#distillate-fuel-oil-no-2.gal", "#kerosene.gal"  # PRO-128: each part's inputs name it


def _revert(client: TestClient, key: str, part: str = GAL) -> Any:
    return client.post(f"{BASE}/{key}/inputs/{_id(client, key, 'hhv', part[1:])}/recomputed", json={"action": "revert"})


def _emitted(found: dict[str, Any]) -> float:
    """What the line's calculated parts add up to (its total stays empty while one part waits)."""

    return sum(row["co2e_t"] for row in found["step3"]["gases"])


def _not_applied(shown: dict[str, Any]) -> list[tuple[str, str]]:
    return [(n["id"], n["reason"]) for n in (shown.get("decisions") or {}).get("not_applied", [])]


@pytest.mark.parametrize("removed_first", [False, True], ids=["joins then removed", "removed then joins"])
def test_a_heat_content_is_never_used_for_the_fuel_that_replaces_its_own(line: FakeStore, rows: Rows,  # noqa: F811
                                                                         removed_first: bool) -> None:
    add_fuel(line, OIL, 1000, "gallon", "OIL")
    add_fuel(line, OIL, 300, "MMBtu", "OIL-E")
    with TestClient(app) as client:
        key = stationary(client, "distillate")["key"]
        assert _enter(client, key, 0.138).status_code == 200
        assert _served(client)[2] == pytest.approx(GALLONS + ENERGY, rel=1e-12)
        if removed_first:
            _remove(line, "OIL")
        add_fuel(line, "Kerosene", 700, "gallon", "K")
        _remove(line, "OIL")

        found, shown, scope1 = _served(client)
        tag = KGAL
        assert scope1 is None and found["results"]["total_co2e_t"] is None
        assert _emitted(found) == pytest.approx(ENERGY, rel=1e-12)
        terms, mass = _box(shown["trace"], f"emissions.CO2{tag}")
        assert terms[:3] == [("activity", 700.0), ("hhv", None), ("ef", 75.2)] and mass is None
        assert _not_applied(shown) == [(f"hhv{GAL}", "not_on_this_line")] and (shown["decisions"]["applied"] == [])
        assert shown["decisions"]["not_applied"][0]["message"] == "This input is no longer part of the line's working."
        box = shown["trace"]["inputs"][f"hhv{KGAL}"]
        assert box["recomputed"]["value"] is None and box["decidable"]

        assert _enter(client, key, 0.135).status_code == 200  # kerosene's own
        found, shown, scope1 = _served(client)
        gone = [(f"hhv{GAL}", "not_on_this_line")]  # the distillate's stays said, counted on nothing
        assert scope1 == pytest.approx(KERO + ENERGY, rel=1e-12) and _not_applied(shown) == gone
        assert found["results"]["total_co2e_t"] == pytest.approx(KERO + ENERGY, rel=1e-12)
        terms, mass = _box(shown["trace"], f"emissions.CO2{tag}")
        assert terms[:3] == [("activity", 700.0), ("hhv", 0.135), ("ef", 75.2)]
        assert mass == pytest.approx(94.5 * 75.2e-3, rel=1e-12)

        assert _revert(client, key, KGAL).status_code == 200  # the distillate's is still not the kerosene's
        _, shown, scope1 = _served(client)
        assert scope1 is None and _not_applied(shown) == gone


@pytest.mark.parametrize("energy", [True, False], ids=["with MMBtu", "gallons only"])
def test_a_heat_content_can_be_changed_and_taken_back_when_a_second_fuel_has_joined(line: FakeStore, rows: Rows,  # noqa: F811
                                                                                    energy: bool) -> None:
    add_fuel(line, OIL, 1000, "gallon", "OIL")
    if energy:
        add_fuel(line, OIL, 300, "MMBtu", "OIL-E")
    with TestClient(app) as client:
        key = stationary(client, "distillate")["key"]
        assert _enter(client, key, 0.138).status_code == 200
        add_fuel(line, "Kerosene", 700, "gallon", "K")
        known = ENERGY if energy else 0.0
        found, shown, scope1 = _served(client)
        assert scope1 is None and _emitted(found) == pytest.approx(GALLONS + known, rel=1e-12)
        assert shown["trace"]["inputs"][f"hhv{GAL}"]["decidable"]

        preview = client.post(f"{LINES}/lines/{key}/preview", json={"changes": [
            {"target": "input", "id": f"hhv{GAL}", "side": "recomputed", "action": "edit", "value": 0.14, "unit": "MMBtu/gal",
             "reason": "supplier's certificate"}]})
        assert preview.status_code == 200, preview.text
        changed = _enter(client, key, 0.14)
        assert changed.status_code == 200, changed.text
        found, shown, scope1 = _served(client)
        assert scope1 is None and _emitted(found) == pytest.approx(140 * DISTILLATE + known, rel=1e-12)
        assert preview.json()["trace"]["steps"] == shown["trace"]["steps"]
        assert shown["trace"]["inputs"][f"hhv{GAL}"]["recomputed"]["value"] == 0.14

        assert _revert(client, key).status_code == 200
        assert _emitted(_served(client)[0]) == pytest.approx(GALLONS + known, rel=1e-12)
        assert _revert(client, key).status_code == 200
        found, shown, scope1 = _served(client)
        assert scope1 is None and _emitted(found) == pytest.approx(ENERGY if energy else 0.0, rel=1e-12)
        inputs = shown["trace"]["inputs"]  # two fuels need one now: each has its own box (PRO-128)
        assert inputs[f"hhv{GAL}"]["recomputed"]["value"] is None and inputs[f"hhv{KGAL}"]["recomputed"]["value"] is None


def test_a_heat_content_saved_before_the_deploy_stays_used_for_whatever_joins(line: FakeStore, rows: Rows) -> None:  # noqa: F811
    """It says no fuel: nothing already saved moves."""

    add_fuel(line, OIL, 1000, "gallon", "OIL")
    add_fuel(line, OIL, 300, "MMBtu", "OIL-E")
    with TestClient(app) as client:
        key = stationary(client, "distillate")["key"]
        assert _enter(client, key, 0.138).status_code == 200
        _as_saved_before(rows)
        add_fuel(line, "Kerosene", 700, "gallon", "K")
        before = GALLONS + ENERGY + 700 * 0.138 * KEROSENE
        assert _served(client)[2] == pytest.approx(before, rel=1e-12)
        _remove(line, "OIL")
        assert _served(client)[2] == pytest.approx(ENERGY + 700 * 0.138 * KEROSENE, rel=1e-12)


def test_a_factor_saved_for_the_gallons_is_not_shown_or_used_on_a_later_part(line: FakeStore, rows: Rows) -> None:  # noqa: F811
    """Distillate in gallons, its heat content and factor saved; the heat content taken back, kerosene and an MMBtu bill
    join: no part can take a heat content, and the MMBtu part keeps the source's factor."""

    add_fuel(line, OIL, 1000, "gallon", "OIL")
    with TestClient(app) as client:
        key = stationary(client, "distillate")["key"]
        assert _enter(client, key, 0.138).status_code == 200 and _change_ef(client, key).status_code == 200
        assert _revert(client, key).status_code == 200
        add_fuel(line, "Kerosene", 700, "gallon", "K")
        add_fuel(line, OIL, 300, "MMBtu", "OIL-E")
        found, shown, scope1 = _served(client)
        assert scope1 is None and _emitted(found) == pytest.approx(ENERGY, rel=1e-12)
        terms, mass = _box(shown["trace"], "emissions.CO2")
        assert [t for t in terms if t[0] in ("activity", "ef")] == [("activity", 300.0), ("ef", 73.96)]
        assert mass == pytest.approx(300 * 73.96e-3, rel=1e-12)
        # PRO-128: it stays the gallons', which wait for their heat content
        assert _not_applied(shown) == [(f"ef.CO2{GAL}", "line_has_no_working")] and shown["decisions"]["applied"] == []


GAS = 412 * (53.06e-3 + 1e-6 * 28 + 0.1e-6 * 265)  # 4,000 ccf on the bills' 0.103 MMBtu/ccf
SAVED: dict[str, tuple[str, float, str | None, float]] = {  # input, value, unit, the line's CO2e with it
    "ef": ("ef.CO2", 55.0, "kg/MMBtu", 412 * (55e-3 + 1e-6 * 28 + 0.1e-6 * 265)),
    "gwp": ("gwp.CH4", 30.0, "t CO2e/t", 412 * (53.06e-3 + 1e-6 * 30 + 0.1e-6 * 265)),
    "total": ("activity.total", 5000.0, "ccf", GAS * 5 / 4),
    "conversion": ("unit_conversion", 0.104, "MMBtu/ccf", GAS * 104 / 103),
    "share": ("share", 50.0, "%", GAS / 2),
}


def _bills(client: TestClient, key: str, option: str = "bill") -> Any:
    return client.post(f"{BASE}/{key}/choices/hhv_source", json={"action": "choose", "option_id": option,
                                                                 "reason": "the bills' heat content"})


@pytest.mark.parametrize("name", list(SAVED))
def test_the_bills_heat_content_can_be_chosen_when_another_change_is_saved(subpart_c: FakeStore, rows: Rows,  # noqa: F811
                                                                           name: str) -> None:
    add_bills(subpart_c, ("B1", 1000, (1.03, "therm/ccf")), ("B2", 3000, (1.03, "therm/ccf")))
    input_id, value, unit, expected = SAVED[name]
    with TestClient(app) as client:
        key = stationary(client, "natural-gas")["key"]
        assert _enter(client, key, 0.00103, "MMBtu/scf").status_code == 200
        saved = client.post(f"{BASE}/{key}/inputs/{input_id}/recomputed", json={
            "action": "edit", "value": value, "unit": unit, "reason": "checked with the plant"})
        assert saved.status_code == 200, saved.text
        assert _served(client, "natural-gas")[2] == pytest.approx(expected, rel=1e-9)
        assert _revert(client, key).status_code == 200
        assert _served(client, "natural-gas")[2] is None

        chosen = _bills(client, key)
        assert chosen.status_code == 200, chosen.text
        found, shown, scope1 = _served(client, "natural-gas")
        assert _not_applied(shown) == [] and scope1 == pytest.approx(expected, rel=1e-9)
        assert found["results"]["total_co2e_t"] == pytest.approx(expected, rel=1e-9)
        terms = dict(_box(shown["trace"], "emissions.CO2")[0])
        assert terms["ef"] == (55.0 if name == "ef" else 53.06)
        if name != "conversion":  # one a reviewer changed gives the energy itself (verification.md)
            assert terms["hhv"] == pytest.approx(0.00103, rel=1e-12)


def test_the_bills_heat_content_is_not_a_choice_of_a_mixed_line(subpart_c: FakeStore, rows: Rows) -> None:  # noqa: F811
    """As before: a change saved on the MMBtu part can't be stopped by it."""

    add_bills(subpart_c, ("B1", 4000, (1.03, "therm/ccf")))
    add_fuel(subpart_c, "natural_gas", 500, "MMBtu", "GAS-E")
    with TestClient(app) as client:
        key = stationary(client, "natural-gas")["key"]
        assert _change_ef(client, key).status_code == 200
        before, saved = _served(client, "natural-gas"), copy.deepcopy(rows.events)
        assert _bills(client, key).status_code == 404
        assert rows.events == saved and _served(client, "natural-gas") == before


@pytest.mark.parametrize("theirs", [None, "found", "accepted", "out of band"])
def test_a_fuel_on_the_line_never_drops_out_of_the_total(line: FakeStore, rows: Rows,  # noqa: F811
                                                         monkeypatch: pytest.MonkeyPatch, theirs: str | None) -> None:
    """A heat content saved before parts were named, a second fuel, and the company's own heat content: the kerosene
    counts, whatever the company's workbook gives."""

    line.documents.clear()
    add_fuel(line, OIL, 1000, "gallon", "OIL")
    add_fuel(line, OIL, 300, "MMBtu", "OIL-E")
    with TestClient(app) as client:
        key = stationary(client, "distillate")["key"]
        assert _enter(client, key, 0.138).status_code == 200
        _as_saved_before(rows)
        add_fuel(line, "Kerosene", 700, "gallon", "K")
        found = {"found": company.seen(company.cells(hhv=0.139)), "accepted": company.ok(company.cells(hhv=0.139)),
                 "out of band": company.ok(company.cells(hhv=0.9))}.get(theirs or "")
        worked = EngagementRecalculationService.recalculate

        def with_theirs(self: Any, engagement: Any, *args: Any, **kwargs: Any) -> Any:
            return worked(self, {**engagement, company.method.ATTACHED: {key: found}} if found else engagement,
                          *args, **kwargs)

        monkeypatch.setattr(EngagementRecalculationService, "recalculate", with_theirs)
        body = client.get(LINES).json()
    shown = next(ln for ln in body["calculation_lines"] if ln["key"] == key)
    assert shown["results"]["total_co2e_t"] == pytest.approx(39.7887078, rel=1e-9)
    assert body["scope_totals"]["scope1"]["total_co2e"] == pytest.approx(39.7887078, rel=1e-9)


def _saved_before_then_kerosene(line: FakeStore, rows: Rows, client: TestClient) -> str:  # noqa: F811
    key = stationary(client, "distillate")["key"]
    assert _enter(client, key, 0.138).status_code == 200
    _as_saved_before(rows)
    add_fuel(line, "Kerosene", 700, "gallon", "K")
    return str(key)


GAL_BY_HAND, KERO_AT_134 = 138 * DISTILLATE, 93.8 * KEROSENE  # 700 gal x 0.134
KERO_AT_138 = 96.6 * KEROSENE  # the heat content saved before parts were named stays used for what joins
ENERGY_AT_75 = 300 * (75e-3 + OTHER)
EDITS = {
    "kerosene heat content": (lambda c, k: _enter_part(c, k, 0.134, KGAL), GAL_BY_HAND + ENERGY + KERO_AT_134),
    "factor on the MMBtu": (_change_ef, GAL_BY_HAND + ENERGY_AT_75 + KERO_AT_138),
}


def _enter_part(client: TestClient, key: str, value: float, part: str) -> Any:
    return client.post(f"{BASE}/{key}/inputs/{_id(client, key, 'hhv', part[1:])}/recomputed", json={
        "action": "edit", "value": value, "unit": "MMBtu/gal", "reason": "supplier's certificate"})


def _total(client: TestClient) -> tuple[float | None, float | None]:
    found, _, scope1 = _served(client)
    return found["results"]["total_co2e_t"], scope1


@pytest.mark.parametrize("edit", list(EDITS))
def test_a_save_after_a_fuel_joined_never_drops_a_part(line: FakeStore, rows: Rows, edit: str) -> None:  # noqa: F811
    """Open flag 332: a heat content saved before parts were named, a second fuel, then a save on the line."""

    save, by_hand = EDITS[edit]
    line.documents.clear()
    add_fuel(line, OIL, 1000, "gallon", "OIL")
    add_fuel(line, OIL, 300, "MMBtu", "OIL-E")
    with TestClient(app) as client:
        key = _saved_before_then_kerosene(line, rows, client)
        start = GAL_BY_HAND + ENERGY + KERO_AT_138
        assert _total(client) == pytest.approx((start, start), rel=1e-9)
        assert save(client, key).status_code == 200
        assert _total(client) == pytest.approx((by_hand, by_hand), rel=1e-9)


def test_a_second_save_and_undoing_both_keep_every_part(line: FakeStore, rows: Rows) -> None:  # noqa: F811
    line.documents.clear()
    add_fuel(line, OIL, 1000, "gallon", "OIL")
    add_fuel(line, OIL, 300, "MMBtu", "OIL-E")
    with TestClient(app) as client:
        key = _saved_before_then_kerosene(line, rows, client)
        start = GAL_BY_HAND + ENERGY + KERO_AT_138
        assert _enter_part(client, key, 0.134, KGAL).status_code == 200
        assert _change_ef(client, key).status_code == 200
        both = GAL_BY_HAND + ENERGY_AT_75 + KERO_AT_134
        assert _total(client) == pytest.approx((both, both), rel=1e-9)
        assert _revert(client, key, KGAL).status_code == 200
        one = GAL_BY_HAND + ENERGY_AT_75 + KERO_AT_138
        assert _total(client) == pytest.approx((one, one), rel=1e-9)
        ef = _id(client, key, "ef.CO2", ".MMBtu")
        assert client.post(f"{BASE}/{key}/inputs/{ef}/recomputed", json={"action": "revert"}).status_code == 200
        assert _total(client) == pytest.approx((start, start), rel=1e-9)


@pytest.mark.parametrize("theirs", ["found", "accepted", "out of band"])
@pytest.mark.parametrize("edit", list(EDITS))
def test_a_save_beside_the_companys_heat_content_never_drops_a_part(line: FakeStore, rows: Rows,  # noqa: F811
                                                                    monkeypatch: pytest.MonkeyPatch, theirs: str,
                                                                    edit: str) -> None:
    save, by_hand = EDITS[edit]
    line.documents.clear()
    add_fuel(line, OIL, 1000, "gallon", "OIL")
    add_fuel(line, OIL, 300, "MMBtu", "OIL-E")
    with TestClient(app) as client:
        key = _saved_before_then_kerosene(line, rows, client)
        found = {"found": company.seen(company.cells(hhv=0.139)), "accepted": company.ok(company.cells(hhv=0.139)),
                 "out of band": company.ok(company.cells(hhv=0.9))}[theirs]
        worked = EngagementRecalculationService.recalculate

        def with_theirs(self: Any, engagement: Any, *args: Any, **kwargs: Any) -> Any:
            return worked(self, {**engagement, company.method.ATTACHED: {key: found}}, *args, **kwargs)

        monkeypatch.setattr(EngagementRecalculationService, "recalculate", with_theirs)
        assert save(client, key).status_code == 200
        assert _total(client) == pytest.approx((by_hand, by_hand), rel=1e-9)
