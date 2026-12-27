"""BE-14: the emission category lock (no database)."""

from __future__ import annotations

from typing import Any

import pytest

from backend.tests.residual_fixture import use_residual
from backend.app.services import calculation_lines as cl
from backend.app.services import category_lock
from backend.app.services.engagement_setup import SetupSettingsError, normalize_setup_settings, present_settings
from backend.app.services.request_tree_service import build_tree
from backend.app.services.signoff_service import SETTINGS_NOT_COUNTED
from backend.tests.services.test_engagement_recalculation_service import (
    FakeStore,
    _by_key,
    _elec,
    _engagement,
    _gas,
    _own,
    _service,
)

ALL = [key for key, _, _ in cl.CATEGORIES]


# --- the setting -----------------------------------------------------------------------------------------------
def test_absent_and_null_mean_every_category_is_enabled() -> None:
    for settings in (None, {}, {"enabledCategories": None}, {"enabledCategories": "junk"}):
        assert category_lock.enabled_categories(settings) is None
        assert category_lock.locked_set(settings) == frozenset()
        assert all(c["enabled"] for c in category_lock.categories_view(settings))
    assert [c["key"] for c in category_lock.categories_view({})] == ALL


def test_a_list_locks_everything_not_in_it() -> None:
    settings = {"enabledCategories": ["stationary"]}
    assert category_lock.locked_set(settings) == frozenset(ALL) - {"stationary"}
    view = {c["key"]: c for c in category_lock.categories_view(settings)}
    assert view["stationary"] == {"key": "stationary", "label": "Stationary combustion", "enabled": True}
    assert view["mobile"]["enabled"] is False and view["purchased_energy"]["enabled"] is False


def test_validation_codes() -> None:
    def code(value: Any, stored: Any = None) -> str:
        with pytest.raises(category_lock.EnabledCategoriesError) as err:
            category_lock.normalize(value, stored)
        return err.value.code

    assert code(["stationary", "nope"]) == "unknown_category"
    assert code(["Stationary"]) == "unknown_category"
    assert code(["stationary:general"]) == "unknown_category"
    assert code([]) == "no_category_enabled"
    assert code("stationary") == "invalid_enabled_categories"
    assert code({"stationary": True}) == "invalid_enabled_categories"
    assert code(["stationary", 3]) == "invalid_enabled_categories"
    assert code([None]) == "invalid_enabled_categories"
    assert code(["stationary"] * 5000) == "invalid_enabled_categories"  # a hostile size
    assert code(["x" * 100_000]) == "unknown_category"
    assert code(["ｓtationary"]) == "unknown_category"  # a look-alike letter
    assert category_lock.normalize(None) is None
    assert category_lock.normalize(["mobile", "stationary", "mobile"]) == ["stationary", "mobile"]  # tree order, no repeats


def test_a_stored_value_that_is_sent_back_unchanged_passes_even_if_no_longer_valid() -> None:
    stored = ["stationary", "retired_category"]
    assert category_lock.normalize(stored, stored) == stored
    with pytest.raises(category_lock.EnabledCategoriesError):
        category_lock.normalize(["stationary", "retired_category", "mobile"], stored)  # changed: checked again


def test_setup_settings_validate_and_store_the_setting() -> None:
    saved = normalize_setup_settings({"enabledCategories": ["mobile", "stationary"]}, {})
    assert saved["enabledCategories"] == ["stationary", "mobile"]
    assert "enabledCategories" not in normalize_setup_settings({"enabledCategories": None}, {"enabledCategories": ["mobile"]})
    for bad, expected in (([], "no_category_enabled"), (["x"], "unknown_category"), ("x", "invalid_enabled_categories")):
        with pytest.raises(SetupSettingsError) as err:
            normalize_setup_settings({"enabledCategories": bad}, {})
        assert err.value.code == expected
    assert present_settings({"enabledCategories": ["mobile"]}, "e")["enabledCategories"] == ["mobile"]
    assert "enabledCategories" not in present_settings({}, "e")  # an engagement that never set it reads as it did


def test_the_signoff_hash_counts_the_setting() -> None:
    assert "enabledCategories" not in SETTINGS_NOT_COUNTED  # BE-3 hashes every setting except this list


# --- where a place is ------------------------------------------------------------------------------------------
def test_category_of_target() -> None:
    assert category_lock.category_of_target("s1:stationary:natural-gas:fac-kc01") == "stationary"
    assert category_lock.category_of_target("s2:purchased_energy:electricity:fac-a") == "purchased_energy"
    assert category_lock.category_of_target("biogenic:biogenic:wood:fac-a") == "biogenic"
    assert category_lock.category_of_target("mobile:general") == "mobile"
    for none in (cl.BLOCK_SUMMARY, cl.BLOCK_UNASSIGNED, cl.SUPPORTING_UNASSIGNED, "", None, 5, "s1:nope:x:y",
                 "s2:stationary:x:y", "s1"):  # a category under the wrong scope is no place
        assert category_lock.category_of_target(none) is None
    settings = {"enabledCategories": ["stationary"]}
    assert category_lock.locked_in_slots(settings, [cl.BLOCK_UNASSIGNED, "s1:mobile:diesel:vg-1"]) == "mobile"
    assert category_lock.locked_in_slots(settings, ["s1:stationary:gas:fac-a"]) is None
    assert category_lock.locked_in_slots({}, ["s1:mobile:diesel:vg-1"]) is None


def test_require_unlocked_answers_409_with_the_code() -> None:
    from fastapi import HTTPException

    category_lock.require_unlocked({"enabledCategories": ["stationary"]}, "stationary")
    category_lock.require_unlocked({"enabledCategories": ["stationary"]}, None)
    with pytest.raises(HTTPException) as err:
        category_lock.require_unlocked({"enabledCategories": ["stationary"]}, "mobile")
    assert err.value.status_code == 409 and err.value.detail == "category_locked"


# --- the Requests tree -----------------------------------------------------------------------------------------
def test_requests_tree_category_nodes_say_locked() -> None:
    settings = {"enabledCategories": ["stationary"]}
    for tab, prefix in (("documents", ""), ("verification", "verification:")):
        nodes = {n["key"]: n for scope in build_tree(tab, settings, [])["nodes"] for n in scope["children"]}
        assert {k: n["locked"] for k, n in nodes.items() if k.removeprefix(prefix) in ALL} == {
            f"{prefix}{key}": key != "stationary" for key in ALL if f"{prefix}{key}" in nodes}
    plain = build_tree("documents", {}, [])
    assert all(n["locked"] is False for s in plain["nodes"] for n in s["children"] if "locked" in n)
    assert "locked" not in build_tree("methodology", settings, [])["nodes"][0]


# --- totals ----------------------------------------------------------------------------------------------------
def _store() -> FakeStore:
    store = FakeStore()
    store.add_document("GAS", "CT-S1-FUELQTY", [_gas(100)])
    store.add_document("ELEC", "CT-S2-ELEC", [_elec(1000, "Plant 1", "Albany, NY")])
    return store


GRID = {"recalculation": {"grid_regions": {"Plant 1": "NYUP"}, "reported": {"scope1_total": 5.0}}}


def test_without_the_setting_nothing_changes() -> None:
    result = _service(_store()).recalculate(_engagement(**GRID), _own)
    assert result["categories"]["purchased_electricity_location_based"] is not None
    assert result["categories"]["stationary_combustion"] is not None
    assert "locked_categories" not in result
    assert all(line["locked"] is False for line in result["calculation_lines"])  # every line says so


def test_a_locked_category_is_left_out_of_every_total_and_reported_as_locked() -> None:
    open_result = _service(_store()).recalculate(_engagement(**GRID), _own)
    stationary_total = open_result["categories"]["stationary_combustion"]["total_co2e"]
    assert stationary_total > 0
    settings = {**GRID, "enabledCategories": ["stationary"]}
    result = _service(_store()).recalculate(_engagement(**settings), _own)
    assert result["locked_categories"] == [k for k in ALL if k != "stationary"]
    # the enabled category counts as before; the locked one counts nowhere
    assert result["categories"]["stationary_combustion"]["total_co2e"] == pytest.approx(stationary_total)
    assert result["categories"]["purchased_electricity_location_based"] is None
    assert result["scope_totals"]["scope2_location"] is None
    assert result["scope_totals"]["scope1"]["total_co2e"] == pytest.approx(stationary_total)
    assert result["scope_totals"]["scope1"]["excludes_locked"] == ["mobile", "fugitive", "process"]
    # ... and it says "locked", never a figure or a clean zero
    points = _by_key(result)
    assert points["purchased_electricity_total"]["status"] == "locked"
    assert points["purchased_electricity_total"]["recalculated"] is None and points["purchased_electricity_total"]["locked"]
    assert points["stationary_combustion_total"]["locked"] is False
    assert points["scope2_location_total"]["excludes_locked"] == ["purchased_energy"]
    assert points["scope1_total"]["excludes_locked"] == ["mobile", "fugitive", "process"]
    assert points["scope1_total"]["status"] != "within_tolerance"  # a total that left categories out is not judged
    # the rollup names the locked sources
    sources = result["rollup"]["categories"]
    assert sources["purchased_electricity"]["status"] == "locked" and sources["purchased_electricity"]["locked"]
    assert sources["stationary_combustion"]["locked"] is False and sources["stationary_combustion"]["status"] != "locked"
    outputs = {o["key"]: o for o in result["rollup"]["final_outputs"]}
    assert outputs["purchased_electricity_total"]["status"] == "locked"
    # its documents raise no open item and are not "considered"
    assert not any(item.get("category") == "purchased_electricity" for item in result["needs_input"])
    assert result["documents_considered"] == 1
    by_key = {line["key"]: line for line in result["calculation_lines"]}
    assert by_key["s1:stationary:natural-gas:fac-plant-1"]["locked"] is False
    assert by_key["s2:purchased_energy:electricity:fac-plant-1"]["locked"] is True  # kept, not dropped


def test_locking_everything_but_electricity_leaves_the_fuel_out() -> None:
    result = _service(_store()).recalculate(_engagement(**{**GRID, "enabledCategories": ["purchased_energy"]}), _own)
    assert result["categories"]["stationary_combustion"] is None
    assert result["categories"]["purchased_electricity_location_based"] is not None
    assert _by_key(result)["stationary_combustion_total"]["status"] == "locked"


def test_unlocking_brings_the_figures_back() -> None:
    locked = _service(_store()).recalculate(_engagement(**{**GRID, "enabledCategories": ["stationary"]}), _own)
    again = _service(_store()).recalculate(_engagement(**{**GRID, "enabledCategories": ALL}), _own)
    plain = _service(_store()).recalculate(_engagement(**GRID), _own)
    assert locked["categories"]["purchased_electricity_location_based"] is None
    assert again["categories"]["purchased_electricity_location_based"]["total_co2e"] == pytest.approx(
        plain["categories"]["purchased_electricity_location_based"]["total_co2e"])
    assert "locked_categories" not in again  # every category enabled: the answer is the plain one


def test_decisions_on_a_locked_line_are_kept_and_not_orphaned() -> None:
    line_key = "s1:stationary:natural-gas:fac-plant-1"
    event = {"line_key": line_key, "stream": "choice:x", "target": "choice", "target_id": "x", "side": None,
             "record": {"decision": {"status": "accepted"}}}
    kept = _service(_store()).recalculate(
        _engagement(**{**GRID, "enabledCategories": ["purchased_energy"]}), _own, line_decisions=[event])
    report = kept["calculation_line_decisions"]
    assert report["orphaned"] == [] and report["held_by_lock"] == 1 and report["lines_with_decisions"] == 0


# --- review fixes: lines, nodes, certificates, fail closed ------------------------------------------------------
def test_lines_of_a_locked_category_stay_with_locked_true_and_no_figures() -> None:
    result = _service(_store()).recalculate(_engagement(**{**GRID, "enabledCategories": ["stationary"]}), _own)
    line = next(ln for ln in result["calculation_lines"] if ln["key"] == "s2:purchased_energy:electricity:fac-plant-1")
    assert line["locked"] is True and line["status"] == "locked" and line["results"] is None
    assert line["category"] == "purchased_energy" and line["records"] == 1
    assert all("locked" in ln for ln in result["calculation_lines"] + result["calculation_unplaced"])
    assert result["rollup"]["categories"]["purchased_electricity"]["status"] == "locked"  # still not counted


def test_rollup_nodes_and_inventory_totals_are_never_a_complete_zero() -> None:
    result = _service(_store()).recalculate(_engagement(**{**GRID, "enabledCategories": ["stationary"]}), _own)
    nodes = result["rollup"]["nodes"]
    s2 = nodes["scope2_location_total"]
    assert s2["status"] == "locked" and s2["locked"] is True and s2["co2e_t"] is None
    assert nodes["purchased_electricity_total"]["status"] == "locked"
    for key, left_out in (("inventory_location_total", ["mobile", "fugitive", "process", "purchased_energy"]),
                          ("inventory_market_total", ["mobile", "fugitive", "process", "purchased_energy",
                                                      "contractual"])):
        assert nodes[key]["status"] == "partial" and nodes[key]["excludes_locked"] == left_out
        assert nodes[key]["locked"] is False
    assert nodes["scope1_total"]["status"] == "partial" and nodes["scope1_total"]["excludes_locked"] == [
        "mobile", "fugitive", "process"]
    assert nodes["stationary_combustion_total"]["locked"] is False
    assert nodes["stationary_combustion_total"].get("excludes_locked") is None
    assert not any(n["status"] == "complete" and n.get("excludes_locked") for n in nodes.values())
    outputs = {o["key"]: o for o in result["rollup"]["final_outputs"]}
    assert outputs["scope2_location_total"]["excludes_locked"] == ["purchased_energy"]
    assert result["scope_totals"]["scope2_market"] is None


def test_inventory_total_prefixes_match_the_rollup_keys() -> None:
    locked = frozenset({"purchased_energy", "contractual"})
    assert category_lock._excluded_from_total("inventory_location_total", locked) == ["purchased_energy"]
    assert category_lock._excluded_from_total("inventory_market_total", locked) == ["purchased_energy", "contractual"]
    assert category_lock._excluded_from_total("scope1_total", locked) == []


def test_nothing_locked_leaves_the_nodes_alone() -> None:
    result = _service(_store()).recalculate(_engagement(**GRID), _own)
    assert all("locked" not in n and "excludes_locked" not in n for n in result["rollup"]["nodes"].values())


CERT = {"recalculation": {**GRID["recalculation"], "certificates": [{"label": "REC", "mwh": 500.0}]}}


def test_certificates_do_not_apply_while_contractual_is_locked(monkeypatch: pytest.MonkeyPatch) -> None:
    use_residual(monkeypatch)
    every = [k for k in ALL if k != "contractual"]
    plain = _service(_store()).recalculate(_engagement(**CERT), _own)
    nocert = _service(_store()).recalculate(_engagement(**GRID), _own)
    locked = _service(_store()).recalculate(_engagement(**{**CERT, "enabledCategories": every}), _own)
    market = lambda r: r["categories"]["purchased_electricity_market_based"]["total_co2e"]  # noqa: E731
    assert market(plain) < market(nocert)  # the certificate halves it when it applies
    assert market(locked) == pytest.approx(market(nocert))  # and does nothing once contractual is locked
    assert locked["scope_totals"]["scope2_market"]["excludes_locked"] == ["contractual"]
    assert market(locked) == pytest.approx(
        locked["categories"]["purchased_electricity_location_based"]["total_co2e"])


def test_a_stored_list_of_only_unknown_keys_fails_closed() -> None:
    settings = {"enabledCategories": ["retired", 3]}
    assert category_lock.locked_set(settings) == frozenset(ALL)
    assert category_lock.enabled_categories(settings) == []
    assert category_lock.is_locked(settings, "stationary")
    assert category_lock.locked_set({"enabledCategories": []}) == frozenset(ALL)
    assert category_lock.locked_set({"enabledCategories": "junk"}) == frozenset()  # not a list: as it was


def test_every_key_is_the_same_as_null() -> None:
    assert category_lock.normalize(list(reversed(ALL))) is None
    assert category_lock.normalize([*ALL, *ALL]) is None
    assert category_lock.normalize(ALL, ALL) is None
    assert category_lock.normalize(ALL[:-1]) == ALL[:-1]
    saved = normalize_setup_settings({"enabledCategories": ALL}, {"enabledCategories": ["stationary"]})
    assert "enabledCategories" not in saved  # stored as absent: the sign-off hash does not move


# --- second review: outputs, terms, stray data, parity ---------------------------------------------------------
def test_final_outputs_and_terms_never_show_a_zero_for_a_locked_node() -> None:
    reported = {"scope1_total": 5.0, "scope2_location_total": 7.0, "scope2_co2": 7.0, "scope2_market_total": 7.0}
    grid = {"recalculation": {**GRID["recalculation"], "reported": reported}}
    result = _service(_store()).recalculate(_engagement(**{**grid, "enabledCategories": ["stationary"]}), _own)
    outputs = {o["key"]: o for o in result["rollup"]["final_outputs"]}
    for key in ("scope2_location_total", "scope2_market_total", "scope2_co2", "scope2_market_ch4", "scope2_hfcs"):
        out = outputs[key]
        if key in ("scope2_hfcs",):  # structural zero, nothing of it can be locked: left alone
            continue
        assert out["status"] == "locked" and out["locked"] is True, key
        assert out["recalculated"] is None and out["difference"] is None and out["difference_pct"] is None, key
        assert out["completeness"] == "locked"
    assert outputs["scope1_total"]["completeness"] == "partial"
    assert outputs["scope1_total"]["excludes_locked"] == ["mobile", "fugitive", "process"]
    assert outputs["scope1_total"]["status"] != "within_tolerance"
    nodes = result["rollup"]["nodes"]
    assert nodes["purchased_electricity_total"]["gases"] is None and nodes["purchased_electricity_total"]["lower_bound"] is None
    for key in ("inventory_location_total", "inventory_market_total"):
        terms = {t["ref"]: t for t in nodes[key]["terms"]}
        assert terms["node:scope1_total"]["status"] == "partial"
        assert terms["node:scope1_total"]["excludes_locked"]
        other = next(t for r, t in terms.items() if r != "node:scope1_total")
        assert other["status"] == "locked" and other["co2e_t"] is None


def test_a_stored_list_with_a_non_string_item_does_not_raise() -> None:
    assert category_lock._all_means_none([{}]) == [{}]  # type: ignore[list-item]
    assert category_lock.locked_set({"enabledCategories": [{}]}) == frozenset(ALL)
    assert category_lock.locked_set({"enabledCategories": [{}, ["x"], "stationary"]}) == frozenset(ALL) - {"stationary"}


def test_the_builders_order_of_the_other_lines_is_kept() -> None:
    store = _store()
    store.add_document("GAS2", "CT-S1-FUELQTY", [_gas(50)])
    plain = _service(store).recalculate(_engagement(**GRID), _own)["calculation_lines"]
    locked = _service(store).recalculate(
        _engagement(**{**GRID, "enabledCategories": ["stationary"]}), _own)["calculation_lines"]
    kept = [ln["key"] for ln in locked if not ln["locked"]]
    assert kept == [ln["key"] for ln in plain if ln["key"] in kept]


def _parity(store: FakeStore, settings: dict, decisions: dict | None = None) -> None:
    from backend.app.services.evidence_tree_service import EvidenceTreeService

    service = EvidenceTreeService(store, store, store)
    engagement = {"id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
                  "settings": settings}
    loaded = service.load(engagement, _own, decisions)
    assert loaded.docs
    for doc in loaded.docs:
        alone = service.document_targets(
            engagement, doc.document, store.list_extraction_results_by_document(doc.document_id),
            store.list_by_document(doc.document_id), (decisions or {}).get(doc.document_id))
        assert sorted(alone) == sorted(s.target for s in doc.slots), doc.document_id


def _mobile_rec(facility: str = "Kansas City Plant") -> dict:
    return {"fuel_type": ("diesel", None), "activity_quantity": (50, "gal"), "activity_unit": ("gal", None),
            "transaction_date": ("2025-02-03", None), "facility_name": (facility, None)}


def test_one_document_reads_the_same_places_as_the_whole_tree() -> None:
    kc = {"facilityId": "fac-kc01", "name": "Kansas City Plant", "address": "100 Main Street, Kansas City, MO 64105",
          "accountNumber": "ACC-1", "meterNumber": "M-1"}
    stl = {"facilityId": "fac-stl2", "name": "St Louis Plant", "address": "200 Oak Avenue, St Louis, MO 63101",
           "accountNumber": "ACC-1", "meterNumber": "M-1"}  # the same identifier on two facilities
    group = lambda label: {"fuel": "Diesel Fuel", "vehicle_type": "Medium- and Heavy-Duty Vehicles",  # noqa: E731
                           "factor_fuel_type": "Diesel", "on_road": True, "label": label}
    store = FakeStore()
    store.add_document("M1", "CT-S1-MOBFUEL", [_mobile_rec()])  # a fuel shared by two vehicle groups
    store.add_document("M2", "CT-S1-MOBFUEL", [_mobile_rec()])
    store.add_document("G1", "CT-S1-FUELQTY", [{**_gas(100), "facility_name": (None, None),
                                                 "account_number": ("ACC-1", None), "meter_number": ("M-1", None)}])
    store.add_document("E1", "CT-S2-ELEC", [_elec(10, "Kansas City Plant", "100 Main Street, Kansas City, MO 64105")])
    settings = {"facilities": [kc, stl],
                "recalculation": {"vehicle_groups": [group("Delivery trucks"), group("Yard equipment")]}}
    _parity(store, settings)
    moved = {"M2": {"placements": [{"from": cl.SUPPORTING_UNASSIGNED, "to": "mobile:general"}]},
             "G1": {"facilityId": "fac-stl2"}}
    _parity(store, settings, moved)


def test_excludes_locked_comes_with_display_names_in_the_same_order() -> None:
    """DA-11: every ``excludes_locked`` has an ``excludes_locked_names`` beside it (labels, same order)."""

    result = _service(_store()).recalculate(_engagement(**{**GRID, "enabledCategories": ["stationary"]}), _own)
    nodes = result["rollup"]["nodes"]
    assert nodes["inventory_market_total"]["excludes_locked_names"] == [
        "Mobile combustion", "Fugitive emissions", "Process emissions", "Purchased energy", "Contractual instruments"]
    assert nodes["scope1_total"]["excludes_locked_names"] == [
        "Mobile combustion", "Fugitive emissions", "Process emissions"]
    totals = result["scope_totals"]["scope1"]
    assert totals["excludes_locked_names"] == ["Mobile combustion", "Fugitive emissions", "Process emissions"]
    outputs = {o["key"]: o for o in result["rollup"]["final_outputs"]}
    assert outputs["scope2_location_total"]["excludes_locked_names"] == ["Purchased energy"]
    assert outputs["scope1_total"]["excludes_locked_names"] == ["Mobile combustion", "Fugitive emissions", "Process emissions"]
    # nothing is left to carry the keys alone: everywhere a list of keys is, the names are too
    carriers = [*nodes.values(), *result["rollup"]["final_outputs"], *result["scope_totals"].values(),
                *(t for n in nodes.values() for t in n.get("terms") or []), *result["comparisons"]]
    seen = 0
    for item in carriers:
        if isinstance(item, dict) and "excludes_locked" in item:
            seen += 1
            assert len(item["excludes_locked_names"]) == len(item["excludes_locked"])
            assert item["excludes_locked_names"] == [category_lock.LABELS[k] for k in item["excludes_locked"]]
    assert seen > 10
    # the keys are unchanged
    assert nodes["scope1_total"]["excludes_locked"] == ["mobile", "fugitive", "process"]


def test_nothing_locked_adds_no_names() -> None:
    result = _service(_store()).recalculate(_engagement(**GRID), _own)
    assert "excludes_locked_names" not in str(result["rollup"]) and "excludes_locked_names" not in str(result["scope_totals"])


def test_market_scope_names_the_contractual_instruments() -> None:
    every = [k for k in ALL if k != "contractual"]
    locked = _service(_store()).recalculate(_engagement(**{**CERT, "enabledCategories": every}), _own)
    assert locked["scope_totals"]["scope2_market"]["excludes_locked_names"] == ["Contractual instruments"]
