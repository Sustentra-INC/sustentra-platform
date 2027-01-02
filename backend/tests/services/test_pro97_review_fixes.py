"""PRO-97: what the review of the calculation lines' foundation asked for: keys that stay one line's, the gates on
lines and plans, and the rules no test held."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from backend.app.api.evidence_actions import _place_label
from backend.app.reference.emission_factor_loader import default_emission_factor_reference
from backend.app.services import calculation_lines as cl
from backend.app.services import line_fuel, line_plan, signoff_service
from backend.app.services.request_file_service import folders_of, read_facts
from backend.tests.services.test_calculation_lines import KC, STL, _elec, _gas
from backend.tests.services.test_engagement_recalculation_service import FakeStore
from backend.tests.services.test_line_plan import (
    COMPANY_KEY,
    _engagement,
    _entry,
    _gas_store,
    _named,
    _placed,
    _plan,
    _recalculate,
    _tree,
)

REF = default_emission_factor_reference()


def _line(category: str, level2: str, label: str, kind: str, anchor: str, name: str) -> cl.CalculationLine:
    return cl.make_line(category, level2, label, kind, anchor, name, created_by_user=False)


def _mine(label: str, category: str = "stationary", level2: str = "Propane") -> dict[str, Any]:
    return {"category": category, "level2_label": level2, "anchor_kind": "custom", "label": label}


def _check(entry: dict[str, Any]) -> None:
    cl.check_new_lines(cl.normalize_evidence_lines([entry]), stored_keys=set(), facilities=[KC], vehicle_groups=[])


def test_a_mobile_line_on_a_facility_gives_its_fuel_type() -> None:
    diesel = [_line("mobile", "diesel-fuel", "Diesel Fuel", kind, anchor, "x")
              for kind, anchor in (("facility", "fac-kc01"), ("company", cl.COMPANY_ANCHOR))]
    assert [line_fuel.single_fuel(line, REF, "mobile") for line in diesel] == ["Diesel Fuel", "Diesel Fuel"]
    gas = _line("stationary", "natural-gas", "Natural gas", "facility", "fac-kc01", "x")
    assert line_fuel.single_fuel(gas, REF, "stationary") == "Natural Gas"


# --- keys -----------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(("one", "other"), [
    ("Vans <3.5t", "Vans >3.5t"), ("Plant A+", "Plant A"), ("Region -1", "Region 1"), ("Vans (diesel)", "Vans diesel")])
def test_different_printed_names_never_share_a_key(one: str, other: str) -> None:
    for kind in ("custom", "entity"):
        assert cl.named_anchor_id(kind, one) != cl.named_anchor_id(kind, other)
    assert cl.user_anchor_id(one) != cl.user_anchor_id(other)


def test_the_same_name_keeps_one_key_however_it_is_encoded() -> None:
    composed, decomposed = "Caf\u00e9", "Cafe\u0301"
    assert cl.named_anchor_id("entity", composed) == cl.named_anchor_id("entity", decomposed)
    assert cl.named_anchor_id("entity", "North - East, Ltd.") == "entity-north-east-ltd"


def test_a_line_a_user_names_never_takes_a_key_of_the_plan() -> None:
    [mine] = cl.normalize_evidence_lines([_mine("North")])
    assert mine["anchor_id"] == "own-north" != cl.named_anchor_id("custom", "North")
    _check(_mine("North"))
    _check({**_mine("North"), "anchor_id": cl.user_anchor_id("North", 2)})
    for anchor in ("custom-north", "own-office"):
        with pytest.raises(ValueError, match="Leave out anchor_id"):
            _check({**_mine("North"), "anchor_id": anchor})
    long = cl.user_anchor_id("North " * 15, 12)
    assert len(long) <= 60 and long.endswith("-12")


@pytest.mark.parametrize(("category", "level2"), [
    ("contractual", "PPAs"), ("purchased_energy", "Steam"), ("biogenic", "Wood and Wood Residuals")])
def test_a_named_line_is_refused_where_lines_never_split(category: str, level2: str) -> None:
    with pytest.raises(ValueError, match="whole company|sits on a facility"):
        _check(_mine("North", category, level2))


@pytest.mark.parametrize("field", ["label", "level2_label"])
@pytest.mark.parametrize("kind", ["company", "custom", "facility", "vehicle_group"])
def test_a_null_character_is_refused_in_every_kind_of_line(kind: str, field: str) -> None:
    entry = {**_mine("North", "mobile", "Diesel Fuel"), "anchor_kind": kind,
             "anchor_id": {"custom": None, "facility": "fac-kc01", "vehicle_group": "vg-a", "company": None}[kind]}
    with pytest.raises(ValueError, match="null character"):
        cl.normalize_evidence_lines([{**entry, field: "a\x00b"}])


def test_a_company_line_is_always_named_company_wide() -> None:
    [mine] = cl.normalize_evidence_lines([{**_mine("Everything"), "anchor_kind": "company"}])
    assert mine["label"] == "Company-wide"
    stored = {line_plan.SETTINGS_KEY: _plan(stationary__natural_gas=[_entry(label="All sites")])}
    [planned] = line_plan.read_plan(stored).lines_for("stationary", "natural-gas")
    assert planned.label == "Company-wide"


# --- facilities and the plan ----------------------------------------------------------------------------------------
@pytest.mark.parametrize("anchor", ["FAC-KC01", "company", "own-north", "grid-camx", "custom-a", "entity-a"])
def test_a_plan_facility_line_takes_only_a_facility_anchor(anchor: str) -> None:
    with pytest.raises(ValueError):
        line_plan.normalize_plan(_plan(stationary__natural_gas=[_entry("facility", anchor, "KC")]))


def test_two_facilities_without_latin_letters_get_two_plan_anchors_and_keep_their_default_keys() -> None:
    tokyo, osaka = {"name": "東京工場"}, {"name": "大阪工場"}
    anchors = [cl.planned_facility_anchor(f) for f in (tokyo, osaka)]
    assert len(set(anchors)) == 2 and all(cl.slug(a) == a and a != "name-none" for a in anchors)
    assert cl.facility_anchor_id(tokyo) == "name-none"  # default lines are keyed as before
    assert cl.planned_facility_anchor(KC) == "fac-kc01"
    plan = [_entry("facility", anchor, f["name"]) for anchor, f in zip(anchors, (tokyo, osaka), strict=True)]
    lines = cl.default_lines([_placed("stationary", "natural-gas", "Natural gas")], [tokyo, osaka], [],
                             line_plan.read_plan({line_plan.SETTINGS_KEY: _plan(stationary__natural_gas=plan)}))
    assert sorted(line.label for line in lines) == ["大阪工場", "東京工場"]
    assert all(line.facility_id for line in lines)


def test_a_facility_renamed_when_the_list_is_accepted_keeps_its_planned_line() -> None:
    plan = [_entry("facility", "name-kansas-city-plant", "Kansas City Plant")]
    renamed = {**KC, "name": "KC Works", "listKey": "kansas city plant"}
    lines = cl.default_lines([_placed("stationary", "natural-gas", "Natural gas")], [renamed, STL], [],
                             line_plan.read_plan({line_plan.SETTINGS_KEY: _plan(stationary__natural_gas=plan)}))
    [line] = lines
    assert (line.anchor_id, line.facility_id, line.label) == ("name-kansas-city-plant", "fac-kc01", "KC Works")


def test_two_plan_lines_for_one_facility_are_not_a_split() -> None:
    twice = [_entry("facility", "fac-kc01", "KC"), _entry("facility", "name-kc", "kc")]
    with pytest.raises(ValueError, match="one facility"):
        line_plan.normalize_plan(_plan(stationary__natural_gas=twice))
    # one anchor by id, one by name: only the facility list shows they are one, so the plan is not used
    both = [_entry("facility", "fac-kc01", "Old name"), _entry("facility", "name-kc", "Kansas City Plant")]
    stored = {line_plan.SETTINGS_KEY: _plan(stationary__natural_gas=both)}
    placed = [_placed("stationary", "natural-gas", "Natural gas")]
    assert cl.default_lines(placed, [KC, STL], [], line_plan.read_plan(stored)) == cl.default_lines(placed, [KC, STL], [])


def test_two_facilities_with_one_name_leave_a_planned_line_without_a_facility() -> None:
    twins = [{**KC, "name": "Depot"}, {**STL, "name": "Depot"}]
    plan = [_entry("facility", "name-depot", "Depot")]
    [line] = cl.default_lines([_placed("stationary", "natural-gas", "Natural gas")], twins, [],
                              line_plan.read_plan({line_plan.SETTINGS_KEY: _plan(stationary__natural_gas=plan)}))
    assert line.facility_id is None


def test_only_mobile_fuel_is_split_by_vehicle_group() -> None:
    group = _entry("vehicle_group", "vgrp-fleet", "Fleet")
    assert line_plan.normalize_plan(_plan(mobile__diesel_fuel=[group]))
    for level in ("stationary__natural_gas", "purchased_energy__electricity", "fugitive__r_410a"):
        with pytest.raises(ValueError, match="takes no vehicle_group line"):
            line_plan.normalize_plan(_plan(**{level: [group]}))


def test_the_caps_of_a_plan() -> None:
    def refused(plan: dict[str, Any]) -> None:
        with pytest.raises(ValueError):
            line_plan.normalize_plan(plan)

    refused({"levels": {f"stationary:fuel-{n}": {"lines": [_entry()]} for n in range(line_plan.MAX_LEVELS + 1)}})
    lines = [_named("entity", f"E{n}") for n in range(line_plan.MAX_LINES_PER_LEVEL + 1)]
    refused(_plan(stationary__natural_gas=lines))
    assert line_plan.normalize_plan(_plan(stationary__natural_gas=lines[:-1]))
    member = [{"kind": "meter", "value": "1"}]
    refused(_plan(stationary__natural_gas=[_entry(members=member * (line_plan.MAX_MEMBERS + 1))]))
    assert line_plan.normalize_plan(_plan(stationary__natural_gas=[_entry(members=member * line_plan.MAX_MEMBERS)]))
    for name in ("read_documents", "dismissed"):
        refused({**_plan(), name: ["a"] * (line_plan.MAX_HASHES + 1)})


def test_the_plan_is_read_once_in_a_recalculation(monkeypatch: pytest.MonkeyPatch) -> None:
    read, calls = line_plan.read_plan, []
    monkeypatch.setattr(line_plan, "read_plan", lambda settings: calls.append(1) or read(settings))
    _recalculate(_gas_store(), _engagement(_plan(stationary__natural_gas=[_entry()])))
    assert len(calls) == 1


# --- a planned line linked to a facility it is not anchored on ------------------------------------------------------
NAMED_KEY = "s1:stationary:natural-gas:name-kansas-city-plant"


def _before_the_list(**settings: Any) -> dict[str, Any]:
    plan = _plan(stationary__natural_gas=[_entry("facility", "name-kansas-city-plant", "Kansas City Plant")],
                 purchased_energy__electricity=[_entry("facility", "name-kansas-city-plant", "Kansas City Plant")])
    return _engagement(plan, **settings)


def test_a_planned_lines_facility_and_not_its_anchor_decides_its_name_region_share_and_view() -> None:
    store = FakeStore()
    store.add_document("E", "CT-S2-ELEC", [_elec(100)])
    key = "s2:purchased_energy:electricity:name-kansas-city-plant"
    facility = {**KC, "name": "KC Works", "listKey": "kansas city plant"}
    engagement = _before_the_list(facilities=[facility, STL],
                                  recalculation={"grid_regions": {"KC Works": "NYUP", "Kansas City Plant": "NYUP"}})
    moved = {"E": {"placements": [{"from": cl.SUPPORTING_UNASSIGNED, "to": key}]}}
    [line] = _recalculate(store, engagement, moved)["calculation_lines"]
    assert (line["key"], line["facility_id"], line["label"]) == (key, "fac-kc01", "KC Works")
    assert line["results"]["total_co2e_t"] > 0
    view = _tree(store, engagement, moved, facility_id="fac-kc01")
    assert key in [ln["key"] for ln in view["lines"]]


def test_a_company_figure_on_a_planned_line_with_no_record_finds_its_facility() -> None:
    engagement = _before_the_list(recalculation={"reported_lines": {NAMED_KEY: 12}})
    response = _recalculate(FakeStore(), engagement)
    [line] = response["calculation_lines"]
    assert (line["key"], line["facility_id"]) == (NAMED_KEY, "fac-kc01")


def test_a_company_figure_needs_the_exact_refrigerant_of_a_planned_line() -> None:
    plan = _plan(fugitive__r_410a=[_entry()], fugitive__r410a=[_entry()])
    exact, loose = "s1:fugitive:r-410a:company", "s1:fugitive:r410a:company"
    response = _recalculate(FakeStore(), _engagement(plan, recalculation={"reported_lines": {exact: 1, loose: 1}}))
    assert [ln["key"] for ln in response["calculation_lines"]] == [exact]
    assert [e["key"] for e in response["calculation_line_inputs"]["unknown_line_keys"]] == [loose]


def test_a_request_file_is_put_on_the_facility_line_as_it_is_listed() -> None:
    listed = cl.planned_line("stationary", "natural-gas", "Natural gas",
                             line_plan.PlannedLine("facility", "name-kansas-city-plant", "Kansas City Plant"), [KC])
    items = [{"candidate_id": f"request-file:1:{name}", "field_name": name, "normalized_value": value, "unit": unit,
              "record_index": None, "source_reference": {"document_id": "request-file", "page_number": 1}}
             for name, (value, unit) in _gas().items() if name != "facility_name"]
    read = {"type_id": "CT-S1-FUELQTY", "items": items, "ai_used": True,
            "facility_suggestion": {"facility_id": "fac-kc01"}}
    loaded = SimpleNamespace(lines=[listed], facilities=[KC, STL])
    facts = read_facts(read, loaded=loaded, reference=REF, settings={}, company=None,  # type: ignore[arg-type]
                       file_name="bill.pdf", ai_allowed=True)
    assert facts is not None and facts.line_key == listed.key == NAMED_KEY


# --- company-wide outside contractual instruments -------------------------------------------------------------------
def test_a_company_wide_fuel_line_keeps_its_third_level_and_names_its_fuel_in_a_move() -> None:
    line = _line("stationary", "natural-gas", "Natural gas", "company", cl.COMPANY_ANCHOR, "Company-wide")
    loaded = SimpleNamespace(lines=[line], facilities=[])
    paths = {f.key: list(f.path) for f in folders_of(loaded, None)}  # type: ignore[arg-type]
    assert paths[COMPANY_KEY][-2:] == ["Natural gas", "Company-wide"]
    assert _place_label(loaded, COMPANY_KEY) == "Natural gas · Company-wide"  # type: ignore[arg-type]


def test_contractual_and_setup_vehicle_group_lines_hold_one_place_only() -> None:
    spans = cl.spans_facilities
    assert not spans(_line("contractual", "ppas", "PPAs", "company", cl.COMPANY_ANCHOR, "Company-wide"))
    for anchor in ("vg-heavy-trucks", "vgid-0123456789ab"):
        assert not spans(_line("mobile", "diesel-fuel", "Diesel Fuel", "vehicle_group", anchor, "Trucks"))
    assert spans(_line("mobile", "diesel-fuel", "Diesel Fuel", "vehicle_group", "vgrp-fleet", "Fleet"))
    assert spans(_line("stationary", "natural-gas", "Natural gas", "company", cl.COMPANY_ANCHOR, "Company-wide"))


# --- the sign-off ----------------------------------------------------------------------------------------------------
class _Rows(list[Any]):
    """No stored rows (the company column has no events), and the one row of the counted parts."""

    def one(self) -> dict[str, str]:
        return {name: "0" for name in ("methodology", "values", "lines", "documents")}


class _Db:
    async def execute(self, *_: Any) -> Any:
        return SimpleNamespace(mappings=_Rows)


def test_only_the_lines_of_the_plan_move_a_signed_figure() -> None:
    def basis(plan: Any = None) -> str:
        engagement = _engagement(plan)
        return asyncio.run(signoff_service.compute_basis(_Db(), engagement))["settings"]  # type: ignore[arg-type]

    without = basis()
    read_only = {"ran_at": "2026-12-27T00:00:00+00:00", "run_id": "run-2", "read_documents": ["b"],
                 "dismissed": ["c"], "levels": {}}
    assert basis(read_only) == without
    plan = _plan(stationary__natural_gas=[_entry()])
    assert basis(plan) != without
    assert basis({**plan, **{k: v for k, v in read_only.items() if k != "levels"}}) == basis(plan)
    retired = _engagement(retiredLineKeys=["s1:stationary:propane:own-a"])
    assert asyncio.run(signoff_service.compute_basis(_Db(), retired))["settings"] == without  # type: ignore[arg-type]
