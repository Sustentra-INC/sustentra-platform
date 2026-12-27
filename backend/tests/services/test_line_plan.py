"""PRO-97: the plan of calculation lines (``line_plan``), its anchors and keys, and the lines made from it."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.api.engagements import _check_settings, settings_too_large
from backend.app.reference.emission_factor_loader import default_emission_factor_reference
from backend.app.services import calculation_lines as cl
from backend.app.services import line_fuel, line_plan
from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.app.services.evidence_tree_service import EvidenceTreeService
from backend.tests import pro97_golden_support as golden
from backend.tests.services import test_golden_pro97 as world
from backend.tests.services.test_calculation_lines import GAS_KC, KC, STL, _elec, _gas
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _own

GAS = "stationary:natural-gas"
COMPANY_KEY = "s1:stationary:natural-gas:company"


def _entry(kind: str = "company", anchor: str = "company", label: str = "Company-wide",
           **extra: Any) -> dict[str, Any]:
    return {"anchor_kind": kind, "anchor_id": anchor, "label": label, "members": [], **extra}


def _named(kind: str, name: str) -> dict[str, Any]:
    return _entry(kind, cl.named_anchor_id(kind, name), name)


def _plan(**levels: list[dict[str, Any]]) -> dict[str, Any]:
    """Level 2 ids are given with ``__`` for ``:`` and ``_`` for ``-``."""

    return {"ran_at": "2026-12-27T00:00:00+00:00", "run_id": "run-1", "read_documents": ["a" * 64], "dismissed": [],
            "levels": {k.replace("__", ":").replace("_", "-").replace("purchased-energy", "purchased_energy"):
                       {"lines": v} for k, v in levels.items()}}


def _engagement(plan: Any = None, facilities: list[dict[str, Any]] | None = None, **settings: Any) -> dict[str, Any]:
    full = {"facilities": [KC, STL] if facilities is None else facilities, **settings}
    if plan is not None:
        full[line_plan.SETTINGS_KEY] = plan
    return {"id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
            "settings": full}


def _gas_store(*plants: str) -> FakeStore:
    store = FakeStore()
    for index, plant in enumerate(plants or ("Kansas City Plant",)):
        store.add_document(f"G{index}", "CT-S1-FUELQTY", [_gas(plant=plant)])
    return store


def _tree(store: FakeStore, engagement: dict[str, Any], decisions: dict | None = None, **kwargs: Any) -> dict:
    return EvidenceTreeService(store, store, store).tree(engagement, _own, decisions, **kwargs)


def _recalculate(store: FakeStore, engagement: dict[str, Any], decisions: dict | None = None) -> dict:
    return EngagementRecalculationService(store, store, store).recalculate(engagement, _own, decisions)


def _placed(category: str, level2: str, label: str, kind: str = "facility") -> cl.RecordPlacement:
    return cl.RecordPlacement(category, level2, label, kind, None)


# --- the default ----------------------------------------------------------------------------------------------------
PLACEMENTS = [_placed("stationary", "natural-gas", "Natural gas"),
              _placed("mobile", "diesel-fuel", "Diesel Fuel", "vehicle_group"),
              _placed("purchased_energy", "electricity", "Electricity"),
              _placed("purchased_energy", "steam", "Steam"),
              _placed("biogenic", "wood-and-wood-residuals", "Wood and Wood Residuals"),
              _placed("biogenic", "biodiesel-100", "Biodiesel (100%)", "vehicle_group"),
              _placed("fugitive", "r-410a", "R-410A")]


def test_company_wide_by_default_keeps_steam_and_stationary_biomass_per_facility() -> None:
    lines = cl.default_lines(PLACEMENTS, [KC, STL], [], company_wide_by_default=True)
    assert sorted(line.key for line in lines) == [
        "biogenic:biogenic:biodiesel-100:company",
        "biogenic:biogenic:wood-and-wood-residuals:fac-kc01", "biogenic:biogenic:wood-and-wood-residuals:fac-stl2",
        "s1:fugitive:r-410a:company", "s1:mobile:diesel-fuel:company", "s1:stationary:natural-gas:company",
        "s2:purchased_energy:electricity:company", "s2:purchased_energy:steam:fac-kc01",
        "s2:purchased_energy:steam:fac-stl2"]
    company = [line for line in lines if line.anchor_kind == "company"]
    assert {(line.label, line.facility_id) for line in company} == {("Company-wide", None)}
    assert {line.category: line.family for line in company} == {
        "biogenic": "mobile", "fugitive": "fugitive", "mobile": "mobile", "stationary": "stationary",
        "purchased_energy": "electricity"}


def test_the_default_without_the_argument_is_still_one_line_per_facility() -> None:
    lines = cl.default_lines(PLACEMENTS, [KC, STL], [])
    assert {line.anchor_kind for line in lines} == {"facility"}
    assert cl.default_lines(PLACEMENTS, [KC, STL], [], line_plan.LinePlan()) == lines


# --- a plan that names today's lines moves nothing -------------------------------------------------------------------
def _facility_plan() -> dict[str, Any]:
    lines = [_entry("facility", f["facilityId"], f["name"]) for f in world.FACILITIES]
    return _plan(stationary__natural_gas=lines, purchased_energy__electricity=lines, fugitive__r_410a=lines)


@pytest.mark.parametrize(("short", "approach"), golden.APPROACHES)
def test_a_facility_plan_gives_the_same_keys_and_figures(short: str, approach: str | None) -> None:
    build, settings, decisions = world.SCENARIOS["energy"]
    store = build()
    engagement = world._engagement({**settings, line_plan.SETTINGS_KEY: _facility_plan()}, approach)
    assert len(line_plan.read_plan(engagement["settings"]).levels) == 3
    golden.check(f"energy_{short}", golden.figures(_recalculate(store, engagement, decisions)))
    if approach is None:
        golden.check("energy_tree", golden.tree_lines(_tree(store, engagement, decisions)))


# --- plans, facilities and pages -------------------------------------------------------------------------------------
def test_a_plan_for_a_level_with_no_record_makes_no_line() -> None:
    plan = _plan(stationary__propane=[_entry()], process__cement=[_entry()])
    assert [line["key"] for line in _tree(_gas_store(), _engagement(plan))["lines"]] == [
        line["key"] for line in _tree(_gas_store(), _engagement())["lines"]]


def test_a_company_line_of_the_plan_replaces_the_facility_lines_and_shows_in_each_facilitys_view() -> None:
    store = _gas_store("Kansas City Plant", "St Louis Plant")
    engagement = _engagement(_plan(stationary__natural_gas=[_entry()]))
    decisions = {d: {"placements": [{"from": cl.SUPPORTING_UNASSIGNED, "to": COMPANY_KEY}]} for d in ("G0", "G1")}
    [line] = _tree(store, engagement, decisions)["lines"]
    assert (line["key"], line["label"], line["facility_id"], line["family"]) == (
        COMPANY_KEY, "Company-wide", None, "stationary")
    view = _tree(store, engagement, decisions, facility_id=STL["facilityId"])
    assert [ln["key"] for ln in view["lines"]] == [COMPANY_KEY]
    stationary = view["blocks"]["supporting"]["scopes"][0]["categories"][0]
    [entry] = stationary["level2s"][0]["lines"]
    assert [d["document_id"] for d in entry["documents"]] == ["G1"]
    # a facility with nothing on it does not get the line
    empty = _tree(store, _engagement(_plan(stationary__natural_gas=[_entry()]), facilities=[KC, STL, world.CHI]),
                  decisions, facility_id=world.CHI["facilityId"])
    assert empty["lines"] == []


def test_a_renamed_facility_keeps_its_key_and_takes_the_new_name() -> None:
    plan = _plan(stationary__natural_gas=[_entry("facility", "fac-kc01", "Kansas City Plant")])
    renamed = {**KC, "name": "KC Works"}
    [line] = _tree(_gas_store("KC Works"), _engagement(plan, facilities=[renamed]))["lines"]
    assert (line["key"], line["label"], line["facility_id"]) == (GAS_KC, "KC Works", "fac-kc01")


def test_a_facility_named_before_the_list_was_accepted_is_linked_by_its_name_and_never_rekeyed() -> None:
    entry = _entry("facility", "name-kansas-city-plant", "kansas city  plant")
    plan = _plan(stationary__natural_gas=[entry])
    key = "s1:stationary:natural-gas:name-kansas-city-plant"
    before = cl.default_lines(PLACEMENTS[:1], [], [], line_plan.read_plan({line_plan.SETTINGS_KEY: plan}))
    assert [(ln.key, ln.label, ln.facility_id) for ln in before] == [(key, "kansas city  plant", None)]
    after = cl.default_lines(PLACEMENTS[:1], [KC, STL], [], line_plan.read_plan({line_plan.SETTINGS_KEY: plan}))
    assert [(ln.key, ln.label, ln.facility_id) for ln in after] == [(key, "Kansas City Plant", "fac-kc01")]
    # a share follows the linked facility, not the anchor
    engagement = world._engagement({line_plan.SETTINGS_KEY: plan}, "Equity Share")
    move = {"G0": {"placements": [{"from": cl.SUPPORTING_UNASSIGNED, "to": key}]}}
    response = _recalculate(_gas_store("St Louis Plant"), engagement, move)
    [line] = response["calculation_lines"]
    assert (line["facility_id"], line["consolidated_share_pct"]) == ("fac-kc01", 100)


def test_a_removed_facility_leaves_the_planned_line_without_one() -> None:
    plan = _plan(stationary__natural_gas=[_entry("facility", "fac-gone", "Closed Plant")])
    engagement = _engagement(plan)
    [line] = _tree(_gas_store(), engagement)["lines"]
    assert (line["key"], line["facility_id"]) == ("s1:stationary:natural-gas:fac-gone", None)
    assert _tree(_gas_store(), engagement, facility_id="fac-kc01")["lines"] == []
    _recalculate(_gas_store(), engagement)


def test_a_reported_figure_on_a_planned_line_with_no_record_shows_a_line_of_zero() -> None:
    engagement = _engagement(_plan(stationary__natural_gas=[_entry()]),
                             recalculation={"reported_lines": {COMPANY_KEY: 12}})
    response = _recalculate(FakeStore(), engagement)
    [line] = response["calculation_lines"]
    assert (line["key"], line["reported_total_co2e_t"]) == (COMPANY_KEY, 12)
    assert response["calculation_line_inputs"]["unknown_line_keys"] == []


# --- hostile names --------------------------------------------------------------------------------------------------
LONG = "North Eastern Distribution and Cold Storage Region " * 2
NAMES = [LONG + "Alpha", LONG + "Beta", "!!!", "???", "東京工場", "大阪工場", "Zürich", "Zárich", "None",
         "x" * 55 + "ab", "x" * 55 + "cd", "Unit 1", "Unit 2", "../../etc", "a:b:c"]


@pytest.mark.parametrize("kind", sorted(cl.ANCHOR_PREFIX))
def test_two_names_never_share_a_key_and_every_key_is_usable(kind: str) -> None:
    category, level2 = {"vehicle_group": ("mobile", "diesel-fuel"),
                        "grid_region": ("purchased_energy", "electricity")}.get(kind, ("stationary", "natural-gas"))
    anchors = [cl.named_anchor_id(kind, name) for name in NAMES]
    keys = [cl.line_key(cl.CATEGORY_SCOPE[category], category, level2, kind, anchor) for anchor in anchors]
    assert len(set(keys)) == len(NAMES)
    for anchor, key in zip(anchors, keys):
        assert cl.slug(anchor) == anchor and key.endswith(f":{anchor}") and cl.LINE_KEY.match(key)
        assert not cl.GROUP_ID.match(anchor)  # never a Setup vehicle group's id


def test_case_and_spacing_do_not_make_a_second_key_and_the_label_is_the_documents_text() -> None:
    assert cl.named_anchor_id("entity", "ACME East") == cl.named_anchor_id("entity", "acme  east")
    assert cl.named_anchor_id("entity", "ZÜRICH") == cl.named_anchor_id("entity", "zürich")
    stored = {line_plan.SETTINGS_KEY: _plan(stationary__natural_gas=[_named("entity", " ACME  East ")])}
    [line] = cl.default_lines(PLACEMENTS[:1], [], [], line_plan.read_plan(stored))
    assert line.label == " ACME  East "


def test_the_keys_of_facility_and_company_lines_are_unchanged() -> None:
    assert cl.line_key("s1", "stationary", "Natural Gas", "facility", "FAC-KC01") == GAS_KC
    assert cl.line_key("s1", "stationary", "natural-gas", "company", "anything") == COMPANY_KEY
    assert cl.facility_anchor_id({"name": "Müller Käserei – Zürich"}) == "name-m-ller-k-serei-z-rich"


# --- a stored plan that is wrong -------------------------------------------------------------------------------------
BAD_LINES = [
    [], [_entry(), _named("entity", "B")], [_named("entity", "A+"), _named("entity", "A-")], "lines", [None],
    [_entry("planet")], [_entry("entity", "custom-a", "A")], [_entry("entity", "entity-A B", "A")],
    [_entry(anchor="someone")], [_entry(label="")], [_entry(label="x" * 121)], [_entry(label="a\x00b")],
    [_entry(label="\ud800")], [_entry(members=[{"kind": "card", "value": "1"}])],
    [_entry(members=[{"kind": "meter"}])], [_entry(total=1)], [_named("grid_region", "CAMX")],
]
BAD_PLANS: list[Any] = [None, 1, "x", [], {"levels": []}, {"levels": {"stationary:natural-gas": None}},
                        {"levels": {"nonsense": {"lines": [_entry()]}}},
                        {"levels": {"biogenic:wood": {"lines": [_entry()]}}},
                        {"levels": {"purchased_energy:steam": {"lines": [_entry()]}}},
                        {"levels": {"contractual:ppas": {"lines": [_entry("facility", "fac-kc01", "KC")]}}},
                        *[{"levels": {GAS: {"lines": lines}}} for lines in BAD_LINES]]


@pytest.mark.parametrize("stored", BAD_PLANS)
def test_a_corrupt_plan_is_left_out_and_the_pages_still_load(stored: Any) -> None:
    engagement = _engagement()
    engagement["settings"][line_plan.SETTINGS_KEY] = stored
    assert line_plan.read_plan(engagement["settings"]).levels == {}
    assert [ln["key"] for ln in _tree(_gas_store(), engagement)["lines"]] == [
        ln["key"] for ln in _tree(_gas_store(), _engagement())["lines"]]
    assert _recalculate(_gas_store(), engagement)["calculation_lines"][0]["key"] == GAS_KC
    if isinstance(stored, dict):
        with pytest.raises(ValueError):
            line_plan.normalize_plan(stored)


def test_one_bad_line_voids_its_level_only() -> None:
    plan = _plan(stationary__natural_gas=[_named("entity", "A"), _entry("planet")],
                 purchased_energy__electricity=[_entry()])
    assert list(line_plan.read_plan({line_plan.SETTINGS_KEY: plan}).levels) == ["purchased_energy:electricity"]


def test_an_oversized_plan_keeps_only_when_it_ran() -> None:
    members = [{"kind": "vehicle", "value": f"TRUCK-{n:05d}" + "x" * 150} for n in range(2000)]
    plan = _plan(stationary__natural_gas=[_entry(members=members)])
    read = line_plan.read_plan({line_plan.SETTINGS_KEY: plan})
    assert (read.levels, read.ran_at, read.run_id) == ({}, plan["ran_at"], "run-1")
    with pytest.raises(ValueError, match="size limit"):
        line_plan.normalize_plan(plan)


def test_a_good_plan_is_stored_as_given_and_read_back() -> None:
    plan = _plan(stationary__natural_gas=[_named("entity", "東京工場")],
                 mobile__diesel_fuel=[_entry("vehicle_group", "vgrp-fleet", "Fleet",
                                             members=[{"kind": "vehicle", "value": "T-1"}])])
    assert line_plan.normalize_plan(plan) == plan
    read = line_plan.read_plan({line_plan.SETTINGS_KEY: plan})
    assert (read.ran_at, read.read_documents) == (plan["ran_at"], ("a" * 64,))
    assert read.lines_for("mobile", "diesel-fuel")[0].members == (line_plan.Member("vehicle", "T-1"),)


def test_a_settings_save_never_writes_the_plan_and_it_has_its_own_cap() -> None:
    assert _check_settings({line_plan.SETTINGS_KEY: _plan(), "facilities": []}) == {"facilities": []}
    assert not settings_too_large({line_plan.SETTINGS_KEY: {"x": "y" * 70_000}})


# --- the gates ------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("kind", ["company", "country", "entity", "custom"])
def test_a_line_of_any_anchor_feeds_the_calculation_its_fuel_does(kind: str) -> None:
    ref = default_emission_factor_reference()
    anchor = "company" if kind == "company" else cl.named_anchor_id(kind, "North")
    gas = cl.make_line("stationary", "natural-gas", "Natural gas", kind, anchor, "North", created_by_user=False)
    assert (gas.family, gas.facility_id, cl.line_type_id(gas)) == ("stationary", None, "CT-S1-FUELQTY")
    assert line_fuel.single_fuel(gas, ref, "stationary") == "Natural Gas"
    assert line_fuel.single_fuel(gas, ref, "mobile") is None
    diesel = cl.make_line("mobile", "diesel-fuel", "Diesel Fuel", kind, anchor, "North", created_by_user=False)
    assert (diesel.family, cl.line_type_id(diesel)) == ("mobile", "CT-S1-MOBFUEL")
    assert line_fuel.single_fuel(diesel, ref, "mobile") == "Diesel Fuel"
    process = cl.make_line("process", "cement", "Cement", kind, anchor, "North", created_by_user=False)
    assert process.family is None


def test_a_line_the_user_names_gets_its_anchor_from_the_server() -> None:
    mine = {"category": "stationary", "level2_label": "Propane", "anchor_kind": "custom", "label": "Kitchen"}
    [line] = cl.normalize_evidence_lines([mine])
    assert line["key"] == "s1:stationary:propane:custom-kitchen"

    def check(entry: dict[str, Any]) -> None:
        cl.check_new_lines(cl.normalize_evidence_lines([entry]), stored_keys=set(), facilities=[KC], vehicle_groups=[])

    check(mine)
    with pytest.raises(ValueError, match="Leave out anchor_id"):
        check({**mine, "anchor_id": "custom-office"})
    for kind in ("country", "entity", "grid_region"):
        with pytest.raises(ValueError, match="type a name"):
            check({**mine, "anchor_kind": kind, "anchor_id": "x"})


def test_electricity_of_a_planned_company_line_is_calculated() -> None:
    store = FakeStore()
    store.add_document("E", "CT-S2-ELEC", [_elec(100)])
    key = "s2:purchased_energy:electricity:company"
    engagement = _engagement(_plan(purchased_energy__electricity=[_entry()]),
                             recalculation={"grid_regions": {"Kansas City Plant": "NYUP"}})
    response = _recalculate(store, engagement, {"E": {"placements": [{"from": cl.SUPPORTING_UNASSIGNED, "to": key}]}})
    [line] = response["calculation_lines"]
    assert line["key"] == key and line["results"]["total_co2e_t"] > 0
