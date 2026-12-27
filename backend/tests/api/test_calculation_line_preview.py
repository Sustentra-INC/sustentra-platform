"""BE-11n through the app: the "try it out" preview of a calculation line. It recalculates the line with proposed
changes (the shapes the decision routes take) and saves nothing; accepting the same changes through the decision routes
gives the same numbers bit for bit. The engine runs for real on a fake store, the decision rows live in a list that
behaves like the add-only table (as ``test_calculation_line_review``)."""

from __future__ import annotations

import copy
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.services import ef_source
from backend.tests.methodology_gate_support import ef_accepted
from backend.app.core.config import get_settings
from backend.app.core.rate_limit import limiter
from backend.app.main import app
from backend.app.services import evidence_cache
from backend.tests.api.conftest import ORG_A, ORG_B
from backend.tests.api.test_calculation_line_review import BASE, Rows, rows  # noqa: F401 - the fixtures
from backend.tests.api.test_recalculation import ENGAGEMENT, wired  # noqa: F401 - the fixture
from backend.tests.services.test_engagement_recalculation_service import FakeStore

HUB25, CFR = "epa_ghg_hub_2025", "epa_40cfr98_subpart_c"
PLANT = {"facility_name": ("Facility A", None), "service_period_start": ("2025-01-01", None),
         "service_period_end": ("2025-12-31", None)}
RUN = "/v1/engagements/ENG-1/recalculation"
HHV_UNIT = "MMBtu/short_ton"


@pytest.fixture(autouse=True)
def fresh_limit() -> None:
    limiter.reset()


def add_fuel(store: FakeStore, fuel: str, quantity: float, unit: str, document: str) -> None:
    store.add_document(document, "CT-S1-FUELQTY", [{**PLANT, "fuel_type": (fuel, None), "activity_quantity": (quantity, unit),
                                                   "activity_unit": (unit, None)}], org_id=str(ORG_A))


def line_of(client: TestClient, fuel: str) -> dict[str, Any]:
    lines = client.get(RUN).json()["calculation_lines"]
    return next(ln for ln in lines if ":stationary:" in ln["key"] and fuel in ln["key"])


def totals(client: TestClient) -> dict[str, Any]:
    body = client.get(RUN).json()
    return {part: body[part] for part in ("categories", "scope_totals", "comparisons", "rollup")}


def preview(client: TestClient, key: str, *changes: dict[str, Any]) -> Any:
    return client.post(f"{RUN}/lines/{key}/preview", json={"changes": list(changes)})


def edit(input_id: str, value: Any, unit: str, side: str = "recomputed", reason: str = "Corrected from invoice"
         ) -> dict[str, Any]:
    return {"target": "input", "id": input_id, "side": side, "action": "edit", "value": value, "unit": unit,
            "reason": reason}


def choose(choice_id: str, option: str, reason: str | None = None) -> dict[str, Any]:
    return {"target": "choice", "id": choice_id, "action": "choose", "option_id": option, "reason": reason}


def accept(client: TestClient, key: str, *changes: dict[str, Any]) -> None:
    """The same changes through the decision routes, one POST each."""

    for c in changes:
        if c["target"] == "choice":
            posted = client.post(f"{BASE}/{key}/choices/{c['id']}", json={
                "action": c["action"], "option_id": c.get("option_id"), "reason": c.get("reason")})
        else:
            posted = client.post(f"{BASE}/{key}/inputs/{c['id']}/{c['side']}", json={
                "action": c["action"], "value": c.get("value"), "unit": c.get("unit"), "reason": c.get("reason")})
        assert posted.status_code == 200, posted.text


def same_numbers(shown: dict[str, Any], client: TestClient, key: str, fuel: str) -> None:
    """What the preview showed is what the recalculation, the trace and the totals now say: equal, not nearly."""

    after = totals(client)
    now = line_of(client, fuel)
    assert shown["after"]["line_total_co2e_t"] == now["results"]["total_co2e_t"]
    assert shown["after"]["categories"] == {k: v["total_co2e"] for k, v in after["categories"].items()
                                            if v and k in shown["after"]["categories"]}
    assert shown["after"]["scope_totals"] == {k: (v["total_co2e"] if v else None) for k, v in
                                              client.get(RUN).json()["scope_totals"].items()}
    accepted = client.get(f"{RUN}/lines/{key}/trace").json()
    assert shown["trace"]["result"] == accepted["trace"]["result"]
    assert shown["trace"]["steps"] == accepted["trace"]["steps"]
    assert untimed(shown["trace"]["inputs"]) == untimed(accepted["trace"]["inputs"])
    assert untimed(shown["trace"]["choices"]) == untimed(accepted["trace"]["choices"])
    assert untimed(shown.get("decisions")) == untimed(accepted.get("decisions"))


def untimed(node: Any) -> Any:
    """The same with the moment of each decision removed (a preview's decision was made now, the accepted one a moment later)."""

    if isinstance(node, dict):
        return {k: untimed(v) for k, v in node.items() if k not in ("at", "decided_at")}
    if isinstance(node, list):
        return [untimed(v) for v in node]
    return node


def persisted(store: Rows) -> tuple[int, int, str]:
    return len(store.events), len(store.audit), repr((store.events, store.audit))


def test_an_input_edit_is_previewed_with_its_effect_and_saves_nothing_then_accept_gives_the_same_numbers(  # noqa: ANN001
        act_as, rows: Rows, wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    add_fuel(wired, "natural_gas", 1000, "MMBtu", "GAS")
    add_fuel(wired, "Petroleum Coke (Solid)", 1000, "MMBtu", "COKE")
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        original = totals(client)
        key = line_of(client, "natural-gas")["key"]
        before_line = copy.deepcopy(line_of(client, "natural-gas"))
        trace = client.get(f"{RUN}/lines/{key}/trace").json()["trace"]
        unit = trace["inputs"]["activity.total"]["recomputed"]["unit"]
        held = persisted(rows)
        puts: list[Any] = []
        real_put = evidence_cache.RECALCULATION.put
        monkeypatch.setattr(evidence_cache.RECALCULATION, "put", lambda *a, **k: puts.append(a) or real_put(*a, **k))

        change = edit("activity.total", 2000, unit)
        shown = preview(client, key, change)
        assert shown.status_code == 200, shown.text
        body = shown.json()
        # 1,000 MMBtu of natural gas: 53.06 t CO2 + 1 g/MMBtu CH4 (x28) + 0.1 g/MMBtu N2O (x265)
        one = 53.06 + 0.001 * 28 + 0.0001 * 265
        assert body["preview"] is True and body["persisted"] is False and body["line_key"] == key
        assert body["before"]["line_total_co2e_t"] == pytest.approx(one, rel=1e-12)
        assert body["after"]["line_total_co2e_t"] == pytest.approx(2 * one, rel=1e-12)
        assert body["difference"]["line_total_co2e_t"] == pytest.approx(one, rel=1e-12)
        assert body["difference"]["categories"]["stationary_combustion"] == pytest.approx(one, rel=1e-12)
        assert body["difference"]["scope_totals"]["scope1"] == pytest.approx(one, rel=1e-12)
        assert body["difference"]["scope_totals"]["scope2_location"] == 0
        assert body["trace"]["inputs"]["activity.total"]["recomputed"]["value"] == 2000
        assert body["trace"]["inputs"]["activity.total"]["recomputed"]["decision"]["value"] == 2000  # as it would be
        assert body["changes"] == [{"target": "input", "id": "activity.total", "side": "recomputed",
                                    "action": "edit", "status": "edited"}]

        # nothing was written or kept: no rows, no audit, no cache entry, and the line and totals are as they were
        assert persisted(rows) == held and puts == []
        assert totals(client) == original and line_of(client, "natural-gas") == before_line
        assert client.get(f"{RUN}/lines/{key}/trace").json()["trace"] == trace

        # accepting the same change gives the numbers the preview showed, to the bit
        accept(client, key, change)
        same_numbers(body, client, key, "natural-gas")
        assert len(rows.events) == 1 and len(rows.audit) == 1


def test_a_record_edit_previews_and_accepts_to_the_same_numbers(act_as, rows: Rows, wired: FakeStore) -> None:  # noqa: ANN001, F811
    add_fuel(wired, "natural_gas", 1000, "MMBtu", "GAS")
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        key = line_of(client, "natural-gas")["key"]
        trace = client.get(f"{RUN}/lines/{key}/trace").json()["trace"]
        item = trace["inputs"]["activity.total"]
        row = item["rows"][0]["id"]
        change = edit(f"activity.total/{row}", 400, item["recomputed"]["unit"], reason="Meter was read twice")
        shown = preview(client, key, change)
        assert shown.status_code == 200, shown.text
        body = shown.json()
        assert body["after"]["line_total_co2e_t"] == pytest.approx(0.4 * (53.06 + 0.028 + 0.0265), rel=1e-12)
        assert body["trace"]["inputs"]["activity.total"]["rows"][0]["recomputed"]["decision"]["value"] == 400
        assert rows.events == [] and rows.audit == []
        accept(client, key, change)
        same_numbers(body, client, key, "natural-gas")


def test_a_source_switch_previews_and_accepts_to_the_same_numbers(act_as, rows: Rows, wired: FakeStore,  # noqa: ANN001, F811
                                                                monkeypatch: pytest.MonkeyPatch) -> None:
    async def methodology(db: Any, engagement_id: Any) -> dict[str, Any]:  # noqa: ANN401
        return ef_accepted(s1=("epa_ghg_hub_2025", CFR))

    monkeypatch.setattr(ef_source, "load_choice", methodology)
    add_fuel(wired, "Petroleum Coke (Solid)", 1000, "MMBtu", "COKE")
    add_fuel(wired, "natural_gas", 1000, "MMBtu", "GAS")
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        for fuel in ("petroleum-coke", "natural-gas"):  # two sources accepted: each line's is picked
            accept(client, line_of(client, fuel)["key"], choose("ef_source", "epa_ghg_hub_2025", "company database"))
        picks = len(rows.events)
        original = totals(client)
        key = line_of(client, "petroleum-coke")["key"]
        change = choose("ef_source", CFR, "The company reports on 40 CFR 98")
        shown = preview(client, key, change)
        assert shown.status_code == 200, shown.text
        body = shown.json()
        drop = (0.032 - 0.003) * 28 + (0.0042 - 0.0006) * 265  # Hub 2025 -> 40 CFR 98: the CH4 and N2O factors
        assert body["difference"]["line_total_co2e_t"] == pytest.approx(-drop, rel=1e-12)
        assert body["difference"]["scope_totals"]["scope1"] == pytest.approx(-drop, rel=1e-12)
        assert next(c for c in body["trace"]["choices"] if c["id"] == "ef_source")["decision"]["value"] == CFR
        assert len(rows.events) == picks and totals(client) == original
        accept(client, key, change)
        same_numbers(body, client, key, "petroleum-coke")


def test_an_equation_change_with_its_heat_content_previews_and_accepts_to_the_same_numbers(  # noqa: ANN001
        act_as, rows: Rows, wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setitem(ENGAGEMENT, "settings", {"recalculation": {
        "grid_regions": {"Facility A": "NYUP"}, "fuel_choices": {"stationary:coal": "Bituminous"}}})
    add_fuel(wired, "coal", 1000, "short_ton", "COAL")
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        original = totals(client)
        key = next(ln["key"] for ln in client.get(RUN).json()["calculation_lines"] if "bituminous" in ln["key"])
        before = client.get(f"{RUN}/lines/{key}/trace").json()["trace"]
        assert before["inputs"]["hhv"]["recomputed"]["unit"] == HHV_UNIT
        changes = [edit("hhv", 25.5, HHV_UNIT, reason="Supplier certificate"),
                   choose("equation:CO2", "eq_2", "Use the site heat content")]
        shown = preview(client, key, *changes)
        assert shown.status_code == 200, shown.text
        body = shown.json()
        assert [c["status"] for c in body["changes"]] == ["edited", "edited"]
        # Eq. 2: 1,000 short tons x 25.5 MMBtu/short ton x 93.28 kg CO2/MMBtu
        assert body["after"]["line_total_co2e_t"] != body["before"]["line_total_co2e_t"]
        assert rows.events == [] and rows.audit == [] and totals(client) == original
        accept(client, key, *changes)
        same_numbers(body, client, key, "bituminous")
        mass = line_of(client, "bituminous")["results"]["mass_t"]["CO2"]
        assert mass == pytest.approx(1000 * 25.5 * 93.28 / 1000, rel=1e-12)


def test_an_implausible_heat_content_is_refused_as_the_real_route_does(act_as, rows: Rows, wired: FakeStore,  # noqa: ANN001, F811
                                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(ENGAGEMENT, "settings", {"recalculation": {
        "grid_regions": {"Facility A": "NYUP"}, "fuel_choices": {"stationary:coal": "Bituminous"}}})
    add_fuel(wired, "coal", 1000, "short_ton", "COAL")
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        key = next(ln["key"] for ln in client.get(RUN).json()["calculation_lines"] if "bituminous" in ln["key"])
        change = edit("hhv", 1000, HHV_UNIT, reason="typo")  # 1,000 MMBtu per short ton of coal
        previewed = preview(client, key, change, choose("equation:CO2", "eq_2", "site HHV"))
        real = client.post(f"{BASE}/{key}/inputs/hhv/recomputed", json={
            "action": "edit", "value": 1000, "unit": HHV_UNIT, "reason": "typo"})
        # the preview answers as the real route does for the same change: 409 invalid_value, with its sentence
        assert real.status_code == 409 and real.json()["code"] == "invalid_value", real.text
        assert (previewed.status_code, previewed.json()) == (409, real.json())
        assert "outside 12.465 to 49.86" in previewed.json()["detail"]
        assert rows.events == [] and rows.audit == []


def test_invalid_proposals_answer_like_the_decision_routes_and_save_nothing(act_as, rows: Rows, wired: FakeStore) -> None:  # noqa: ANN001, F811
    plant = {"fuel_type": ("natural_gas", None)}
    wired.add_document("GAS-1", "CT-S1-FUELQTY", [{**PLANT, **plant, "activity_quantity": (100, "MMBtu"),
                                                   "activity_unit": ("MMBtu", None)}], org_id=str(ORG_A))
    wired.add_document("GAS-2", "CT-S1-FUELQTY", [{**PLANT, **plant, "activity_quantity": (1000, "scf"),
                                                   "activity_unit": ("scf", None)}], org_id=str(ORG_A))
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        lines = client.get(RUN).json()["calculation_lines"]
        mixed = next(ln for ln in lines if "mixed_units_or_fuels" in ln["flags"])["key"]
        refused = preview(client, mixed, edit("ef.CO2", 50, "kg/MMBtu", reason="r"))
        real = client.post(f"{BASE}/{mixed}/inputs/ef.CO2/recomputed",
                           json={"action": "edit", "value": 50, "unit": "kg/MMBtu", "reason": "r"})
        assert (refused.status_code, refused.json()) == (409, real.json()) and refused.json()["code"] == "mixed_line"
        key = next(ln["key"] for ln in lines if ln["counts_toward"] == "purchased_energy")
        # a value that does not fit the input, no unit, a reason missing, an input that is not on the line
        assert preview(client, key, edit("activity.total", -5, "kWh")).status_code == 422
        assert preview(client, key, {"target": "input", "id": "activity.total", "side": "recomputed", "action": "edit",
                                     "value": 5, "reason": "r"}).status_code == 422
        assert preview(client, key, edit("no.such.input", 5, "kWh")).status_code == 404
        assert preview(client, key, choose("no-such-choice", "x")).status_code == 404
        gwp = preview(client, key, edit("gwp.CH4", 30, "t CO2e/t"))
        assert gwp.status_code == 409 and gwp.json()["code"] == "not_decidable"
        # the request itself: shapes the two routes could never receive, hostile ids, an unknown field, a repeat
        unit = "kWh"
        ok = edit("activity.total", 5, unit)
        for body in ({"changes": []}, {"changes": [ok] * 6}, {"changes": [ok, ok]}, {}, {"changes": [ok], "x": 1},
                     {"changes": [{**ok, "side": None}]}, {"changes": [{**ok, "option_id": "a"}]},
                     {"changes": [{**ok, "action": "choose"}]}, {"changes": [{**ok, "id": ""}]},
                     {"changes": [{**ok, "id": "a\x00b"}]}, {"changes": [{**ok, "id": "x" * 1025}]},
                     {"changes": [{"target": "choice", "id": "method", "action": "choose", "side": "recomputed"}]},
                     {"changes": [{"target": "choice", "id": "method", "action": "edit"}]},
                     {"changes": [{"target": "choice", "id": "method", "action": "choose", "value": 3}]},
                     {"changes": [{**ok, "unknown": 1}]}):
            assert client.post(f"{RUN}/lines/{key}/preview", json=body).status_code == 422, body
        assert client.post(f"{RUN}/lines/has space/preview", json={"changes": [ok]}).status_code == 422
        assert client.post(f"{RUN}/lines/s1:nope:none:x/preview", json={"changes": [ok]}).status_code == 404
    assert rows.events == [] and rows.audit == []


def test_a_locked_category_takes_no_preview(act_as, rows: Rows, wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: ANN001, F811
    add_fuel(wired, "natural_gas", 1000, "MMBtu", "GAS")
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        key = line_of(client, "natural-gas")["key"]
        monkeypatch.setitem(ENGAGEMENT, "settings", {**ENGAGEMENT["settings"], "enabledCategories": ["mobile"]})
        refused = preview(client, key, edit("activity.total", 5, "MMBtu"))
        real = client.post(f"{BASE}/{key}/inputs/activity.total/recomputed", json={
            "action": "edit", "value": 5, "unit": "MMBtu", "reason": "r"})
        assert refused.status_code == 409 and refused.json() == real.json()
        assert "category_locked" in repr(refused.json())
    assert rows.events == [] and rows.audit == []


def test_a_stored_decision_is_the_start_of_the_preview_and_a_revert_previews_without_deleting_it(  # noqa: ANN001
        act_as, rows: Rows, wired: FakeStore) -> None:  # noqa: F811
    add_fuel(wired, "natural_gas", 1000, "MMBtu", "GAS")
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        key = line_of(client, "natural-gas")["key"]
        accept(client, key, edit("activity.total", 2000, "MMBtu"))
        stored = [copy.deepcopy(e) for e in rows.events]
        one = 53.06 + 0.001 * 28 + 0.0001 * 265
        shown = preview(client, key, edit("activity.total", 3000, "MMBtu")).json()
        assert shown["before"]["line_total_co2e_t"] == pytest.approx(2 * one, rel=1e-12)  # as decided now
        assert shown["after"]["line_total_co2e_t"] == pytest.approx(3 * one, rel=1e-12)
        back = preview(client, key, {"target": "input", "id": "activity.total", "side": "recomputed",
                                     "action": "revert"}).json()
        assert back["after"]["line_total_co2e_t"] == pytest.approx(one, rel=1e-12)  # undone only in the preview
        assert rows.events == stored and len(rows.audit) == 1
        assert line_of(client, "natural-gas")["results"]["total_co2e_t"] == pytest.approx(2 * one, rel=1e-12)


def test_roles_orgs_clients_and_archived_engagements(act_as, rows: Rows, wired: FakeStore) -> None:  # noqa: ANN001, F811
    add_fuel(wired, "natural_gas", 1000, "MMBtu", "GAS")
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        key = line_of(client, "natural-gas")["key"]
        change = edit("activity.total", 2000, "MMBtu")
        rows.status["value"] = "archived"  # saves nothing, so an archived engagement may still be tried out
        assert preview(client, key, change).status_code == 200
        act_as("org_admin", ORG_A)
        assert preview(client, key, change).status_code == 200
        act_as("provider_admin")  # support reads, so it may preview
        assert preview(client, key, change).status_code == 200
        act_as("org_member", ORG_B)  # another org's engagement is a 404
        assert preview(client, key, change).status_code == 404
        act_as("client", ORG_A)  # a client reaches the engagement only through the portal's own routes
        assert preview(client, key, change).status_code == 404
        act_as(None)
        assert preview(client, key, change).status_code == 401
    assert rows.events == [] and rows.audit == []


def test_the_preview_is_rate_limited_per_session_and_charged_per_change(act_as, rows: Rows, wired: FakeStore,  # noqa: ANN001, F811
                                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "preview_rate_limit", "6/minute")
    add_fuel(wired, "natural_gas", 1000, "MMBtu", "GAS")
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        key = line_of(client, "natural-gas")["key"]
        one = edit("activity.total", 2000, "MMBtu")
        assert preview(client, key, one).status_code == 200  # 1 of 6
        three = preview(client, key, choose("method", "epa_hub_per_unit_factor"), one, edit("activity.total/x", 1, "MMBtu"))
        assert three.status_code != 429  # 3 more: 4 of 6 (whatever the answer, the changes were charged)
        refused = preview(client, key, one, one, one)  # 3 more would be 7 of 6
        assert refused.status_code == 429 and int(refused.headers["Retry-After"]) >= 1
        assert preview(client, key, one).status_code == 429  # a refused request still counted: the window is spent
        assert client.get(RUN).status_code == 200  # reads are not counted


LONG_DOCUMENT = "d3b6f1c2-8a4e-4f7b-9c21-5e0a7d9b1f44-" + "x" * 150 + ".pdf"  # a real document id plus its file name


def test_a_record_of_a_real_length_id_can_be_accepted_edited_to_a_credit_rejected_and_previewed(  # noqa: ANN001
        act_as, rows: Rows, wired: FakeStore) -> None:  # noqa: F811
    """E1 (R79b): a Step 1 record id is ``<document id>/<candidate id>``, 217-232 characters on a real line; the
    200-character cap made every record decision answer 422 "The input id is not valid.". Now up to 1024."""

    add_fuel(wired, "natural_gas", 1000, "MMBtu", LONG_DOCUMENT)
    add_fuel(wired, "natural_gas", 500, "MMBtu", "SECOND")  # the credit is netted against this one: 500 - 100 = 400
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        key = line_of(client, "natural-gas")["key"]
        item = client.get(f"{RUN}/lines/{key}/trace").json()["trace"]["inputs"]["activity.total"]
        row = next(r["id"] for r in item["rows"] if LONG_DOCUMENT in r["id"])
        target = f"activity.total/{row}"
        assert len(row) > 200 and len(target) > 232 - 1 and len(target) <= 1024
        unit = item["recomputed"]["unit"]
        url = f"{BASE}/{key}/inputs/{target}/recomputed"

        # preview of a credit: (500 - 100) MMBtu = 400 MMBtu, 0.4 x 53.1145 t per 1,000 MMBtu
        credit = edit(target, -100, unit, reason="Credit note for January")
        shown = preview(client, key, credit)
        assert shown.status_code == 200, shown.text
        assert shown.json()["after"]["line_total_co2e_t"] == pytest.approx(0.4 * (53.06 + 0.028 + 0.0265), rel=1e-12)
        assert rows.events == []

        # a record with nothing suggested has nothing to accept: the route answers 409 from the rules, not 422 for the id
        assert client.post(url, json={"action": "accept"}).status_code == 409
        edited = client.post(url, json={"action": "edit", "value": -100, "unit": unit, "reason": "Credit note for January"})
        assert edited.status_code == 200, edited.text
        assert line_of(client, "natural-gas")["results"]["total_co2e_t"] == pytest.approx(
            0.4 * (53.06 + 0.028 + 0.0265), rel=1e-12)
        assert client.post(url, json={"action": "revert"}).status_code == 200
        rejected = client.post(url, json={"action": "reject", "reason": "Not ours"})
        assert rejected.status_code == 200, rejected.text
        assert [e["stream"] for e in rows.events] == [f"input|{target}|recomputed"] * 3

        # the cap is still a cap
        too_long = f"activity.total/{'y' * 1100}"
        assert client.post(f"{BASE}/{key}/inputs/{too_long}/recomputed", json={"action": "accept"}).status_code == 422
        assert preview(client, key, edit(too_long, 1, unit)).status_code == 422
