"""PRO-97: an existing engagement keeps the lines of every Level 2 that holds reviewer work; every other Level 2 goes to
its Company-wide line. Each engagement of ``pro97_before_0062`` is compared with what the code before the change showed
(figures, keys, counts, flags and the whole Evidence tree)."""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import quote

import pytest

from backend.app.reference.emission_factor_loader import default_emission_factor_reference
from backend.app.services import calculation_lines as cl
from backend.app.services import lines_before_0062 as before
from backend.app.services.comment_service import box_prefix
from backend.app.services.line_plan import read_plan
from backend.tests import pro97_before_0062 as scenes

pytestmark = pytest.mark.company_wide_default
BEFORE = json.loads(scenes.FIXTURE.read_text(encoding="utf-8"))
SCENARIOS = scenes.scenarios()
GAS, ELEC, REF = "stationary:natural-gas", "purchased_energy:electricity", "fugitive:r-410a"
# The Level 2s each engagement keeps: those its one piece of work is on, and no other.
KEPT = {"company_figure": [GAS], "factor_source": [ELEC], "line_decision": [GAS], "sign_off": [GAS],
        "examination": [REF], "note": [ELEC], "finding": [GAS], "request": [GAS],
        "user_line": ["stationary:propane"], "chosen_placement": [GAS], "chosen_facility": [REF],
        "accepted": [REF, ELEC, GAS], "no_work": [],
        "accepted_with_every_kind": [REF, ELEC, "stationary:propane", GAS],
        "cold_storage": ["fugitive:r-404a", REF, ELEC, "mobile:diesel-fuel", "mobile:motor-gasoline", GAS]}


def _migrated(name: str) -> dict[str, Any]:
    """The engagement's settings as migration 0062 leaves them."""

    scenario = SCENARIOS[name]
    store = scenario["store"]
    documents = [(d, store.results[d["document_id"]], store.reviews[d["document_id"]],
                  scenario["decisions"].get(d["document_id"])) for d in store.documents]
    kept = before.levels_of_work(scenario["settings"], scenario["work"], documents,
                                 default_emission_factor_reference())
    return {**scenario["settings"], **({before.SETTINGS_KEY: kept} if kept else {})}


def _lines(snapshot: dict[str, Any], level2: str) -> dict[str, Any]:
    return {key: line for key, line in snapshot["figures"]["lines"].items() if f":{level2}:" in key}


@pytest.mark.parametrize("name", SCENARIOS)
def test_the_level_2s_with_reviewer_work_are_the_ones_kept(name: str) -> None:
    assert _migrated(name).get(before.SETTINGS_KEY, []) == sorted(KEPT[name])


WHOLE = ("accepted", "accepted_with_every_kind", "cold_storage")


def _as_before(value: Any) -> Any:
    """The snapshot without what staging added to the tree after the fixture was written (group 3)."""

    if isinstance(value, list):
        return [_as_before(v) for v in value]
    if not isinstance(value, dict):
        return value
    out = {k: _as_before(v) for k, v in value.items() if k != "needsEvidence"}
    if "value_totals" in out:
        kept = {k: v for k, v in out.pop("value_totals").items() if k not in ("accepted", "to_review")}
        if kept:
            out["value_totals"] = kept
    return out


@pytest.mark.parametrize("name", WHOLE)
def test_an_engagement_with_work_on_every_level_2_is_identical(name: str) -> None:
    assert _as_before(scenes.snapshot(SCENARIOS[name], _migrated(name))) == BEFORE[name]


def _tree_lines(snapshot: dict[str, Any], level2: str) -> list[dict[str, Any]]:
    return [line for line in snapshot["tree"]["lines"] if f":{level2}:" in line["key"]]


@pytest.mark.parametrize("name", [n for n in SCENARIOS if n not in (*WHOLE, "no_work")])
def test_the_level_2_with_the_work_keeps_every_line_and_figure(name: str) -> None:
    now = scenes.snapshot(SCENARIOS[name], _migrated(name))
    for scoped in KEPT[name]:
        level2 = scoped.split(":")[1]
        assert _lines(now, level2) == _lines(BEFORE[name], level2)
        assert _tree_lines(now, level2) and _tree_lines(now, level2) == _tree_lines(BEFORE[name], level2)
    assert now["figures"]["scope_totals"] == BEFORE[name]["figures"]["scope_totals"]
    assert now["figures"]["categories"] == BEFORE[name]["figures"]["categories"]


def test_with_no_work_only_the_facility_lines_move() -> None:
    """What moves: each facility line of a fuel or energy type becomes its Company-wide line; totals do not."""

    now = scenes.snapshot(SCENARIOS["no_work"], _migrated("no_work"))
    old = BEFORE["no_work"]
    assert sorted(line["key"] for line in old["tree"]["lines"]) == [
        "s1:fugitive:r-410a:fac-kc01", "s1:fugitive:r-410a:fac-stl2", "s1:stationary:natural-gas:fac-kc01",
        "s1:stationary:natural-gas:fac-stl2", "s2:purchased_energy:electricity:fac-kc01",
        "s2:purchased_energy:electricity:fac-stl2"]
    assert sorted(line["key"] for line in now["tree"]["lines"]) == [
        "s1:fugitive:r-410a:company", "s1:stationary:natural-gas:company",
        "s2:purchased_energy:electricity:company"]
    assert now["figures"]["scope_totals"] == old["figures"]["scope_totals"]


def test_a_later_suggestion_splits_a_kept_level_2_like_any_other() -> None:
    plan = {"levels": {GAS: {"lines": [{"anchor_kind": "custom", "anchor_id": cl.named_anchor_id("custom", "Boiler house"),
                                        "label": "Boiler house",
                                        "members": []}]}}}
    settings = {**_migrated("accepted"), "calculationLines": plan}
    assert read_plan(settings).kept == {GAS, ELEC, REF}
    keys = {line["key"] for line in scenes.snapshot(SCENARIOS["accepted"], settings)["tree"]["lines"]}
    assert "s1:stationary:natural-gas:custom-boiler-house" in keys and "s1:stationary:natural-gas:fac-kc01" not in keys


def test_a_retracted_accept_and_a_suggestion_are_no_work() -> None:
    reviews = [{"review_decision_id": "a", "decision": "accepted", "candidate_id": "c"},
               {"review_decision_id": "b", "decision": "retracted", "retracts_review_decision_id": "a"}]
    assert not before.chosen_by_a_person({"documentId": "D", "placements": []}, reviews)
    assert before.chosen_by_a_person(None, reviews[:1])
    assert before.chosen_by_a_person({"placedOn": {GAS: "x"}}, [])


@pytest.mark.parametrize("work", ["note_on_a_box", "task"])
def test_a_note_on_a_calculation_box_and_a_task_about_a_line_are_work(work: str) -> None:
    scenario = SCENARIOS["no_work"]
    store = scenario["store"]
    documents = [(d, store.results[d["document_id"]], store.reviews[d["document_id"]], None) for d in store.documents]
    named = {"note_on_a_box": [f"{box_prefix(scenes.ELEC_KC)}:total.CO2"],
             "task": before.task_links([f"/?view=schedule&e=ENG-1&line={quote(scenes.ELEC_KC, safe='')}", None])}[work]
    assert before.levels_of_work(scenario["settings"], named, documents,
                                 default_emission_factor_reference()) == [ELEC]
