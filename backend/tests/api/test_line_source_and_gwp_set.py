"""PRO-162 part two (Claire's calculation panel spec, rows 13, 14, 41 and 42): Methodology's accepted source and GWP set are
every stationary line's default, and a person may pick another on a line. Through the app, on the real engine."""

from __future__ import annotations

import io
from typing import Any
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.services import activity_log, ef_source, line_totals, methodology_gate, workpaper_export_service
from backend.tests.api.conftest import ORG_A
from backend.tests.api.test_calculation_line_review import BASE, Rows, rows  # noqa: F401 - the fixtures
from backend.tests.api.test_ef_source_choice import CFR, HUB24, HUB25, LINES, add_fuel, stationary
from backend.tests.api.test_recalculation import wired  # noqa: F401 - the fixture
from backend.tests.methodology_gate_support import ef_accepted, gwp_accepted
from backend.tests.services.test_engagement_recalculation_service import FakeStore

GWP = {"AR4": {"CO2": 1, "CH4": 25, "N2O": 298}, "AR5": {"CO2": 1, "CH4": 28, "N2O": 265},
       "AR6": {"CO2": 1, "CH4": 27.0, "N2O": 273}}


def methodology(monkeypatch: pytest.MonkeyPatch, gwp_set: str | None = "AR5", sources: tuple[str, ...] = (HUB25,)) -> None:
    """What is accepted on Methodology review from now on (None, (): nothing)."""

    from backend.app.services import methodology_gwp

    async def attach(db: Any, engagement: dict[str, Any]) -> dict[str, Any]:  # noqa: ANN401
        return {**engagement, "methodology_ef_sources": ef_accepted(s1=sources),
                "methodology_gwp": gwp_accepted(gwp_set) if gwp_set else methodology_gwp.no_choice()}

    monkeypatch.setattr(methodology_gwp, "attach_choice", attach)


class Page:
    def __init__(self, client: TestClient) -> None:
        self.client = client

    def body(self) -> dict[str, Any]:
        return self.client.get(LINES).json()

    def line(self, fuel: str) -> dict[str, Any]:
        return stationary(self.client, fuel)

    def trace(self, key: str) -> dict[str, Any]:
        return self.client.get(f"{LINES}/lines/{key}/trace").json()

    def choice(self, key: str, choice_id: str) -> dict[str, Any]:
        return next(c for c in self.trace(key)["trace"]["choices"] if c["id"] == choice_id)

    def pick(self, key: str, choice_id: str, option: str, reason: str | None = "The company reports on it", status: int = 200
             ) -> dict[str, Any]:
        posted = self.client.post(f"{BASE}/{key}/choices/{choice_id}",
                                  json={"action": "choose", "option_id": option, **({"reason": reason} if reason else {})})
        assert posted.status_code == status, posted.text
        return posted.json()

    def revert(self, key: str, choice_id: str) -> None:
        assert self.client.post(f"{BASE}/{key}/choices/{choice_id}", json={"action": "revert"}).status_code == 200

    def edit(self, key: str, input_id: str, value: float) -> None:
        unit = self.trace(key)["trace"]["inputs"][input_id]["recomputed"].get("unit")
        posted = self.client.post(f"{BASE}/{key}/inputs/{quote(input_id)}/recomputed", json={
            "action": "edit", "value": value, "reason": "checked", **({"unit": unit} if unit else {})})
        assert posted.status_code == 200, posted.text

    def take_back(self, key: str, input_id: str) -> None:
        posted = self.client.post(f"{BASE}/{key}/inputs/{quote(input_id)}/recomputed", json={"action": "revert"})
        assert posted.status_code == 200, posted.text

    def total(self) -> float:
        return self.body()["categories"]["stationary_combustion"]["total_co2e"]


@pytest.fixture
def page(act_as, rows: Rows, wired: FakeStore) -> Any:  # noqa: ANN001, ANN401, F811
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        yield Page(client)


def by_hand(line: dict[str, Any], gwp_set: str) -> float:
    """The line before its share: its masses x the set's own GWPs (biogenic CO2 is not in ``mass_t``)."""

    return sum(line["results"]["mass_t"][gas] * GWP[gwp_set][gas] for gas in GWP[gwp_set])


def assert_adds_up(body: dict[str, Any]) -> None:
    """Every total that holds stationary combustion is what its lines say, gas by gas."""

    category = body["categories"]["stationary_combustion"]
    lines = [ln for ln in body["calculation_lines"] if ln["counts_toward"] == "stationary" and ln["results"]]
    assert category["total_co2e"] == pytest.approx(sum(ln["results"]["total_co2e_t"] for ln in lines), rel=1e-12)
    for gas in ("CO2", "CH4", "N2O"):
        assert category["total_co2e_t"][gas] == pytest.approx(
            sum(ln["results"]["share_adjusted"]["co2e_t"][gas] for ln in lines), rel=1e-12)
    # the results' fuel rows (``recalculationResultsAdapter.lineCo2e``): each mass at the category's GWP, and what the lines'
    # own GWPs add to that fuel, a typed one too
    own = category["details"].get("line_gwp") or []
    fuels = [sum(mass * category["gwp"][gas]["value"] for gas, mass in row["mass_t"].items())
             + sum(e["co2e_t"] for e in own if e.get("category_line") == i) for i, row in enumerate(category["lines"])]
    assert category["total_co2e"] == pytest.approx(sum(fuels), rel=1e-12)
    others = sum((c or {}).get("total_co2e") or 0.0 for k, c in body["categories"].items()
                 if k in ("mobile_combustion", "fugitive_refrigerants"))
    assert body["scope_totals"]["scope1"]["total_co2e"] == pytest.approx(category["total_co2e"] + others, rel=1e-12)


# --- the GWP set --------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("gwp_set", ["AR6", "AR4"])
def test_a_line_takes_another_gwp_set_for_every_gas_and_every_total_follows(page: Page, wired: FakeStore,  # noqa: F811
                                                                           gwp_set: str) -> None:
    add_fuel(wired, "natural_gas", 1000, "MMBtu", "GAS")
    add_fuel(wired, "Distillate Fuel Oil No. 2", 1000, "gallon", "OIL")
    key, before = page.line("natural-gas")["key"], page.body()
    shown = page.choice(key, "gwp_set")
    assert (shown["chosen"], shown["chosen_by"], shown["depends_on"]) == ("AR5", "default", ["gwp_set"])
    assert [(o["id"], o["label"], o["available"]) for o in shown["options"]] == [
        ("AR6", "IPCC AR6", True), ("AR5", "IPCC AR5", True), ("AR4", "IPCC AR4", True)]
    page.pick(key, "gwp_set", gwp_set)
    line = page.line("natural-gas")
    assert line["gwp_set"] == {"id": gwp_set, "scope_default": "AR5", "chosen_by": "reviewer"}
    assert line["results"]["sum_co2e_t"] == pytest.approx(by_hand(line, gwp_set), rel=1e-12)
    inputs = page.trace(key)["trace"]["inputs"]
    for gas, value in GWP[gwp_set].items():
        assert inputs[f"gwp.{gas}"]["recomputed"]["value"] == value
        assert gwp_set in inputs[f"gwp.{gas}"]["recomputed"]["source"]["citation"]
    after = page.body()
    assert_adds_up(after)
    oil = next(ln for ln in after["calculation_lines"] if "distillate" in ln["key"])
    assert oil == next(ln for ln in before["calculation_lines"] if "distillate" in ln["key"])  # the other line stays
    step = next(s for s in after["categories"]["stationary_combustion"]["steps"] if key in s["inputs"]
                and s["label"] == "Total CH4 emissions, in CO2e")
    assert step["inputs"][key]["source"] == f"GWP {GWP[gwp_set]['CH4']:g}, IPCC {gwp_set}"  # the Working sheet names it
    chosen = page.choice(key, "gwp_set")
    assert (chosen["chosen"], chosen["chosen_by"], chosen["decision"]["value"]) == (gwp_set, "reviewer", gwp_set)
    page.revert(key, "gwp_set")
    again = page.body()
    for body in (before, again):  # what says a decision was made and taken back
        body.pop("calculation_line_decisions", None)
        for ln in body["calculation_lines"]:
            ln.pop("decisions", None)
    assert again == before


def test_picking_the_accepted_set_follows_methodology_again(page: Page, wired: FakeStore) -> None:  # noqa: F811
    add_fuel(wired, "natural_gas", 1000, "MMBtu", "GAS")
    key, total = page.line("natural-gas")["key"], page.total()
    page.pick(key, "gwp_set", "AR6")
    assert page.total() != total
    assert page.pick(key, "gwp_set", "AR5", reason=None)["decision"]["value"] == "follow_scope"
    assert page.total() == total and "gwp_set" not in page.line("natural-gas")


def test_the_default_changing_later_moves_only_the_lines_that_follow_it(
        page: Page, wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    add_fuel(wired, "natural_gas", 1000, "MMBtu", "GAS")
    add_fuel(wired, "Petroleum Coke (Solid)", 1000, "MMBtu", "COKE")
    key = page.line("natural-gas")["key"]
    page.pick(key, "gwp_set", "AR4")
    page.pick(key, "ef_source", HUB24)
    kept = page.line("natural-gas")["results"]
    methodology(monkeypatch, "AR6", (CFR,))
    assert page.line("natural-gas")["results"] == kept
    coke = page.line("petroleum-coke")
    assert coke["results"]["sum_co2e_t"] == pytest.approx(by_hand(coke, "AR6"), rel=1e-12)
    assert coke["ef_source"]["id"] == CFR and "gwp_set" not in coke
    assert_adds_up(page.body())


def test_nothing_is_worked_or_offered_while_no_set_is_accepted(
        page: Page, wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    add_fuel(wired, "natural_gas", 1000, "MMBtu", "GAS")
    key = page.line("natural-gas")["key"]
    page.pick(key, "gwp_set", "AR6")
    methodology(monkeypatch, None)
    line = page.line("natural-gas")
    assert line["results"]["total_co2e_t"] is None and page.body()["categories"]["stationary_combustion"] is None
    shown = page.choice(key, "gwp_set")
    assert shown["chosen"] == "" and not any(o["available"] for o in shown["options"])
    refused = page.pick(key, "gwp_set", "AR4", status=409)
    assert methodology_gate.MESSAGES[methodology_gate.GWP].rstrip(".") in refused["detail"]


def test_a_typed_gwp_is_the_line_s_only_under_the_set_it_was_typed_over(page: Page, wired: FakeStore) -> None:  # noqa: F811
    add_fuel(wired, "natural_gas", 1000, "MMBtu", "GAS")
    key = page.line("natural-gas")["key"]
    page.edit(key, "gwp.CH4", 30)
    typed = page.line("natural-gas")["results"]["sum_co2e_t"]
    page.pick(key, "gwp_set", "AR6")
    line, traced = page.line("natural-gas"), page.trace(key)
    assert line["results"]["sum_co2e_t"] == pytest.approx(by_hand(line, "AR6"), rel=1e-12)  # the set's own
    side = traced["trace"]["inputs"]["gwp.CH4"]["recomputed"]
    assert side["value"] == 27.0 and side["source"]["kind"] == "reference" and "AR6" in side["source"]["citation"]
    said = next(n for n in traced["decisions"]["not_applied"] if n["id"] == "gwp.CH4")
    assert "changed from IPCC AR5 to IPCC AR6" in said["message"]
    assert said["entered"]["value"] == 30  # what the panel's note names
    assert_adds_up(page.body())
    # typed over the line's own set it counts, and says a person entered it
    page.edit(key, "gwp.CH4", 40)
    line, side = page.line("natural-gas"), page.trace(key)["trace"]["inputs"]["gwp.CH4"]["recomputed"]
    assert side["value"] == 40 and side["source"]["kind"] == "entered"
    assert line["results"]["sum_co2e_t"] == pytest.approx(
        by_hand(line, "AR6") + line["results"]["mass_t"]["CH4"] * (40 - 27.0), rel=1e-12)
    assert_adds_up(page.body())
    page.take_back(key, "gwp.CH4")  # the 30 of AR5 is on the line again, and not used under AR6
    page.revert(key, "gwp_set")  # back on the set it was typed over: it counts again
    assert page.line("natural-gas")["results"]["sum_co2e_t"] == typed
    assert_adds_up(page.body())


def test_a_typed_factor_is_never_the_other_source_s(page: Page, wired: FakeStore) -> None:  # noqa: F811
    add_fuel(wired, "natural_gas", 1000, "MMBtu", "GAS")
    key = page.line("natural-gas")["key"]
    page.edit(key, "ef.CO2", 60)
    typed = page.line("natural-gas")["results"]
    page.pick(key, "ef_source", CFR)
    traced = page.trace(key)
    side = traced["trace"]["inputs"]["ef.CO2"]["recomputed"]
    assert side["value"] != 60 and side["source"]["kind"] == "reference" and "98" in side["source"]["citation"]
    assert "emission factor source changed" in next(
        n for n in traced["decisions"]["not_applied"] if n["id"] == "ef.CO2")["message"]
    assert_adds_up(page.body())
    page.revert(key, "ef_source")
    assert page.line("natural-gas")["results"] == typed


def test_a_line_of_two_units_and_a_share_takes_its_set_once(page: Page, wired: FakeStore) -> None:  # noqa: F811
    add_fuel(wired, "natural_gas", 6500, "therm", "GAS-1")
    add_fuel(wired, "natural_gas", 100000, "scf", "GAS-2")
    add_fuel(wired, "Distillate Fuel Oil No. 2", 1000, "gallon", "OIL")
    key, before = page.line("natural-gas")["key"], page.total()
    page.pick(key, "gwp_set", "AR6")
    traced = page.trace(key)["trace"]
    assert [c["id"] for c in traced["choices"]].count("gwp_set") == 1
    assert not any(c["id"].startswith("gwp_set#") for c in traced["choices"])
    assert next(c for c in traced["choices"] if c["id"] == "gwp_set")["chosen"] == "AR6"
    line = page.line("natural-gas")
    assert line["results"]["sum_co2e_t"] == pytest.approx(by_hand(line, "AR6"), rel=1e-12)
    assert_adds_up(page.body())
    page.edit(key, "share", 50)
    line = page.line("natural-gas")
    assert line["results"]["total_co2e_t"] == pytest.approx(by_hand(line, "AR6") / 2, rel=1e-12)
    assert_adds_up(page.body())
    tagged = next(i for i in page.trace(key)["trace"]["inputs"] if i.startswith("ef.CH4#"))
    side = page.trace(key)["trace"]["inputs"][tagged]["recomputed"]
    page.edit(key, tagged, side["value"] * 3)  # one part decided, the other as calculated
    line = page.line("natural-gas")
    assert line["results"]["total_co2e_t"] == pytest.approx(by_hand(line, "AR6") / 2, rel=1e-12)
    assert_adds_up(page.body())
    page.edit(key, "gwp.N2O", 300)
    assert_adds_up(page.body())
    for change in ("gwp.N2O", tagged, "share"):
        page.take_back(key, change)
    page.revert(key, "gwp_set")
    assert page.total() == before


@pytest.mark.parametrize(("choice_id", "first", "second"), [("gwp_set", "AR6", "AR4"), ("ef_source", CFR, HUB24)])
def test_a_pick_is_one_click_and_is_the_line_s_own_with_no_reason(  # noqa: PLR0913
        choice_id: str, first: str, second: str, page: Page, wired: FakeStore,  # noqa: F811
        monkeypatch: pytest.MonkeyPatch) -> None:
    """Claire's calculation panel spec, note L5: "in one click"."""

    add_fuel(wired, "Petroleum Coke (Solid)", 1000, "MMBtu", "COKE")
    add_fuel(wired, "Wood and Wood Residuals", 1000, "MMBtu", "WOOD")
    for fuel in ("petroleum-coke", "wood"):
        key = next(ln["key"] for ln in page.body()["calculation_lines"] if fuel in ln["key"])
        page.pick(key, choice_id, first, reason=None)
        shown = page.choice(key, choice_id)
        assert (shown["chosen"], shown["chosen_by"], shown["decision"]["value"]) == (first, "reviewer", first)
        page.pick(key, choice_id, second, reason=None)
        page.revert(key, choice_id)  # to the pick before it, not to Methodology's
        assert page.choice(key, choice_id)["chosen"] == first
        moves = page.client.get(f"{BASE}/{key}/history").json()["history"]
        assert [m["new_value"] for m in moves] == [first, second, first]
        assert all(m["by"] and m["at"] and m["reason"] is None for m in moves)
        picked = page.trace(key)["trace"]["result"]["recomputed"]
        methodology(monkeypatch, "AR4", (HUB24,))
        assert page.trace(key)["trace"]["result"]["recomputed"] is not None
        assert page.choice(key, choice_id)["chosen"] == first
        methodology(monkeypatch, "AR5", (HUB25,))
        assert page.trace(key)["trace"]["result"]["recomputed"] == picked
        page.pick(key, choice_id, second, reason="Said anyway")  # a caller may still say why
        assert page.client.get(f"{BASE}/{key}/history").json()["history"][0]["reason"] == "Said anyway"
    assert_adds_up(page.body())


def test_a_typed_factor_not_in_use_is_named_and_the_two_hubs_read_alike(page: Page, wired: FakeStore) -> None:  # noqa: F811
    add_fuel(wired, "natural_gas", 1000, "MMBtu", "GAS")
    key = page.line("natural-gas")["key"]
    page.edit(key, "ef.CH4", 7)
    page.pick(key, "ef_source", CFR)
    said = next(n for n in page.trace(key)["decisions"]["not_applied"] if n["id"] == "ef.CH4")
    assert said["entered"]["value"] == 7 and said["entered"]["unit"]
    assert [o["label"] for o in page.choice(key, "ef_source")["options"]][:2] == [  # Claire's spec, row 13
        "EPA GHG Emission Factors Hub 2025", "EPA GHG Emission Factors Hub 2024"]


@pytest.mark.parametrize("choice_id", ["gwp_set", "ef_source"])
def test_an_old_pick_with_no_reason_still_follows_methodology(choice_id: str) -> None:
    from backend.app.services import ef_source, line_gwp

    module, value = (line_gwp, "AR6") if choice_id == "gwp_set" else (ef_source, HUB24)
    old = {"status": "edited", "value": value}
    assert module.line_override({f"choice|{choice_id}|": {"decision": old}}) is None
    assert module.line_override({f"choice|{choice_id}|": {"decision": {**old, "reason": "x"}}}) == value
    assert module.line_override({f"choice|{choice_id}|": {"decision": {**old, "kind": line_gwp.PICKED}}}) == value


def test_a_source_picked_on_a_line_of_two_units_shows_as_picked(page: Page, wired: FakeStore) -> None:  # noqa: F811
    add_fuel(wired, "natural_gas", 6500, "therm", "GAS-1")
    add_fuel(wired, "natural_gas", 100000, "scf", "GAS-2")
    key = page.line("natural-gas")["key"]
    page.pick(key, "ef_source", HUB24)
    shown = page.choice(key, "ef_source")
    assert (shown["chosen"], shown["chosen_by"]) == (HUB24, "reviewer") and shown["decision"]["value"] == HUB24
    assert "depends_on" not in shown
    assert_adds_up(page.body())


def test_a_biomass_line_keeps_its_co2_apart_under_another_set(page: Page, wired: FakeStore) -> None:  # noqa: F811
    add_fuel(wired, "natural_gas", 1000, "MMBtu", "GAS")
    add_fuel(wired, "Wood and Wood Residuals", 1000, "MMBtu", "WOOD")
    lines = [ln for ln in page.body()["calculation_lines"] if ln["results"] and ln["results"]["biogenic_co2_t"]]
    if not lines:
        pytest.skip("this store places no biomass line")
    key = lines[0]["key"]
    page.pick(key, "gwp_set", "AR6")
    line = next(ln for ln in page.body()["calculation_lines"] if ln["key"] == key)
    assert line["results"]["biogenic_co2_t"] == lines[0]["results"]["biogenic_co2_t"]
    assert line["results"]["sum_co2e_t"] == pytest.approx(by_hand(line, "AR6"), rel=1e-12)  # methane from biomass: non-fossil
    assert_adds_up(page.body())


# --- the source ----------------------------------------------------------------------------------------------------------

def test_the_panel_s_three_sources_are_all_there_and_one_with_no_factor_says_so(page: Page, wired: FakeStore) -> None:  # noqa: F811
    add_fuel(wired, "natural_gas", 1000, "MMBtu", "GAS")
    add_fuel(wired, "Distillate Fuel Oil No. 2", 1000, "gallon", "OIL")
    gas, oil = page.line("natural-gas")["key"], page.line("distillate")["key"]
    assert [(o["id"], o["available"]) for o in page.choice(gas, "ef_source")["options"]] == [
        (HUB25, True), (HUB24, True), (CFR, True)]
    options = {o["id"]: o for o in page.choice(oil, "ef_source")["options"]}
    assert options[HUB24]["available"] and not options[CFR]["available"]
    assert "per-MMBtu factors only" in options[CFR]["why_unavailable"]
    refused = page.pick(oil, "ef_source", CFR, status=409)
    assert "per-gallon factor" in refused["detail"]
    page.pick(oil, "ef_source", HUB24)
    body = page.body()
    assert page.line("distillate")["ef_source"] == {"id": HUB24, "scope_default": HUB25, "chosen_by": "reviewer"}
    assert {s["id"] for s in body["ef_sources_used"]["categories"]["stationary_combustion"]} == {HUB25, HUB24}
    assert_adds_up(body)


def test_no_source_is_offered_before_one_is_accepted(page: Page, wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    add_fuel(wired, "natural_gas", 1000, "MMBtu", "GAS")
    key = page.line("natural-gas")["key"]
    page.pick(key, "ef_source", HUB24)
    methodology(monkeypatch, sources=())
    assert page.body()["categories"]["stationary_combustion"] is None
    assert page.line("natural-gas")["results"]["total_co2e_t"] is None
    assert not any(o["available"] for o in page.choice(key, "ef_source")["options"])
    page.pick(key, "ef_source", CFR, status=409)


@pytest.mark.parametrize("adds_up, said", [
    (False, "GWP set: this category's lines do not add up to its total, so a change on one line cannot be counted. Check the "
            "lines marked as not calculated."),
    (True, "GWP set: the decision could not be counted in the totals. Try again, and report it if it persists.")])
def test_a_set_that_could_not_be_counted_says_so_as_any_decision_does(  # noqa: PLR0913
        page: Page, wired: FakeStore, monkeypatch: pytest.MonkeyPatch, adds_up: bool, said: str) -> None:  # noqa: F811
    add_fuel(wired, "natural_gas", 1000, "MMBtu", "GAS")
    page.pick(page.line("natural-gas")["key"], "gwp_set", "AR6")

    def broken(*args: Any, **kwargs: Any) -> bool:  # noqa: ANN401
        if adds_up:
            raise ValueError("x")
        return False

    monkeypatch.setattr(line_totals, "adds_up", broken)
    item = next(n for n in page.body()["needs_input"] if n["kind"] == "line_gwp_set")
    assert item["message"] == said


# --- what is said about it ------------------------------------------------------------------------------------------------

def test_history_activity_log_and_workpaper_name_what_the_line_is_on(page: Page, rows: Rows, wired: FakeStore) -> None:  # noqa: F811
    add_fuel(wired, "natural_gas", 1000, "MMBtu", "GAS")
    add_fuel(wired, "Distillate Fuel Oil No. 2", 1000, "gallon", "OIL")
    key = page.line("natural-gas")["key"]

    def summary_rows() -> dict[str, Any]:
        openpyxl = pytest.importorskip("openpyxl")
        content = workpaper_export_service.build_workbook(engagement={"name": "E", "settings": {}}, recalculation=page.body(),
                                                          register={}, items=[], exported_by="T")
        sheet = openpyxl.load_workbook(io.BytesIO(content))["Summary"]
        return {str(r[0]): r[1] for r in sheet.iter_rows(values_only=True) if r[0]}

    plain = summary_rows()
    page.pick(key, "gwp_set", "AR6")
    page.pick(key, "ef_source", CFR)
    history = page.client.get(f"{BASE}/{key}/history").json()["history"]
    assert {(e["id"], e["new_value"]) for e in history} == {("gwp_set", "AR6"), ("ef_source", CFR)}
    assert all(e["by"] and e["at"] and e["reason"] for e in history)
    context = activity_log.Context("E", {}, {}, {key: "Natural Gas"}, {})
    said = [activity_log._summary(a["event_type"], "Claire", a["metadata"], context, automatic=False) for a in rows.audit]
    assert said == ["Claire chose an option for Natural Gas: IPCC AR6",
                    f"Claire chose an option for Natural Gas: {ef_source.label_of(CFR)}"]
    assert "reports on it" not in repr(rows.audit)
    named = summary_rows()
    added = {k: v for k, v in named.items() if k not in plain}
    assert len(added) == 2 and all("Natural gas" in k for k in added)
    assert any("AR6" in str(v) for v in added.values()) and any("98" in str(v) for v in added.values())
    page.revert(key, "gwp_set")
    page.revert(key, "ef_source")
    assert summary_rows() == plain
