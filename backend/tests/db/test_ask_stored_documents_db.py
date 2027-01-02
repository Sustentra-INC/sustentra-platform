"""Ask Sustentra over the real document store: bills as the app stores and reads them, in Postgres, one set aside and one
rejected. Both are on no calculation line; what they are is still known from their own values."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.api import assistant as assistant_api
from backend.tests.db.test_ask_sustentra_db import FakeModel, tools, use
from backend.tests.db.test_engagements import call as with_sessions
from backend.tests.db.test_exact_duplicate_db import call, pytestmark, stores  # noqa: F401

SITE = "Juniper Hill"
DIESEL = "DIESEL FUEL DELIVERY INVOICE\nBoiler and generator fuel oil\nFuel Type: Diesel\nTotal Usage: {} gallons\nService Period: {}\n"
GAS = "NATURAL GAS UTILITY BILL\nAccount Number: 4417-90\nFuel Type: Natural Gas\nTotal Usage: {} MMBtu\nService Period: {}\n"
BILLS = {"juniper_diesel_feb.txt": DIESEL.format(310, "02/01/2025 - 02/28/2025"), "juniper_diesel_mar.txt": DIESEL.format(295, "03/01/2025 - 03/31/2025"),
         "juniper_gas_jan.txt": GAS.format(640, "01/01/2025 - 01/31/2025"), "juniper_gas_apr.txt": GAS.format(417, "04/01/2025 - 04/30/2025")}

POWER = "ELECTRIC UTILITY BILL\nFacility: {}\nAccount Number: {}\nTotal Usage: {} kWh\nService Period: 06/01/2025 - 06/30/2025\n"
METERS = {"juniper_power_a.txt": POWER.format(SITE, "77-01", 5000), "larch_power_b.txt": POWER.format("Larch Point", "88-02", 6200)}


def ok(method: str, path: str, **kwargs: Any) -> Any:
    response = call(method, path, "a_member", **kwargs)
    assert response.status_code in (200, 201), response.text
    return response.json()


def filed(eng: str, name: str, text: str) -> str:
    """A bill, uploaded, read and filed by hand at the first facility."""

    doc = str(ok("POST", f"/api/v1/engagements/{eng}/documents/upload", files={"file": (name, text.encode(), "text/plain")})["document_id"])
    ok("POST", f"/api/v1/documents/{doc}/processing-runs", json={})
    ok("POST", f"/api/v1/engagements/{eng}/documents/{doc}/facility", json={"facility_id": "F1"})
    return doc


@pytest.fixture
def engagement_id(stores: Any) -> str:  # noqa: F811
    assistant_api.reset_throttle()
    eng = str(ok("POST", "/api/v1/engagements", json={
        "name": "FY2025", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
        "settings": {"facilities": [{"facilityId": "F1", "name": SITE}, {"facilityId": "F2", "name": "Larch Point"}]}})["id"])
    for name, text in BILLS.items():
        doc = filed(eng, name, text)
        if name == "juniper_gas_apr.txt":
            for item in ok("GET", f"/api/v1/documents/{doc}/extraction-result/latest")["items"]:
                ok("PUT", f"/api/v1/evidence/{item['evidence_id']}/fields/{item['field_name']}/review",
                   json={"candidate": item, "decision": "rejected", "reviewer_note": "Not this site's meter."})
        else:
            ok("POST", f"/api/v1/engagements/{eng}/documents/{doc}/accept-all", json={})
        if name == "juniper_diesel_mar.txt":
            path = f"/api/v1/engagements/{eng}/workpaper-items/document/{doc}"
            saved = next(i for i in ok("GET", f"/api/v1/engagements/{eng}/workpaper-items?kind=document")["items"] if i["item_key"] == doc)
            ok("PUT", path, json={"payload": {**saved["payload"], "disposition": "withdrawn"}})  # as the page does: its facility stays
    return eng


def ask(monkeypatch: pytest.MonkeyPatch, eng: str, show: str, draft: bool = False, **narrowed: str) -> dict[str, Any]:
    lookup = ("missing_months", narrowed) if show == "gaps" else ("list_records", narrowed)
    picked: dict[str, Any] = {"facts": [{"refs": ["calc:list:1"], "show": "record" if show == "gaps" else show, "field": ""}]}
    if draft:
        picked["draft_request"] = [{"ask": "missing_bill", "fuel": narrowed["fuel"], "facility": narrowed["facility"], "start": narrowed["start"]}]
    use(monkeypatch, FakeModel(tools(lookup), picked))
    response = with_sessions("POST", f"/api/v1/engagements/{eng}/assistant/ask", "a_member", {"question": "What is there?"})
    assert response.status_code == 200, response.text
    return dict(response.json())


def test_a_bill_set_aside_or_rejected_keeps_its_facility_fuel_and_month(engagement_id: str, monkeypatch: pytest.MonkeyPatch) -> None:
    said = ask(monkeypatch, engagement_id, "count", query="documents", fuel="diesel", facility=SITE)["answer"]
    assert "There are 2 diesel documents for “Juniper Hill”" in said and "Set aside: “juniper_diesel_mar.txt”" in said, said
    said = ask(monkeypatch, engagement_id, "count", query="documents", fuel="natural gas", facility=SITE, start="2025-04")["answer"]
    assert "There is 1 natural gas document for “Juniper Hill”, April 2025" in said and "“juniper_gas_apr.txt”" in said and "ejected" in said, said
    said = ask(monkeypatch, engagement_id, "count", query="documents", fuel="diesel", status="set_aside")["answer"]
    assert "1 of the 2 diesel documents is set aside" in said, said
    said = ask(monkeypatch, engagement_id, "sum", query="documents", fuel="natural gas", facility=SITE)["answer"]
    assert "640 MMBtu accepted" in said and "417 MMBtu" in said and "1,057" not in said, said
    response = ask(monkeypatch, engagement_id, "count", draft=True, query="documents", fuel="natural gas", facility=SITE, start="2025-04")
    assert response["draft_request"] is None and "No request is drafted" in response["answer"] and "“juniper_gas_apr.txt”" in response["answer"], response
    assert "There are no diesel documents for “Larch Point”" in ask(
        monkeypatch, engagement_id, "count", query="documents", fuel="diesel", facility="Larch Point")["answer"]


def test_two_accounts_of_a_month_are_added_and_a_bill_filed_by_hand_says_what_it_names(engagement_id: str, monkeypatch: pytest.MonkeyPatch) -> None:
    for name, text in METERS.items():
        ok("POST", f"/api/v1/engagements/{engagement_id}/documents/{filed(engagement_id, name, text)}/accept-all", json={})
    june = {"query": "documents", "fuel": "electricity", "facility": SITE}
    beside = "Filed by a reviewer, though the bill names another facility: “larch_power_b.txt” (“Larch Point”)."
    said = ask(monkeypatch, engagement_id, "sum", **june, start="2025-06")["answer"]
    assert said.startswith("11.2 MWh accepted, from both electricity documents for “Juniper Hill”, June 2025.") and beside in said, said
    assert "\nTwo accounts cover June 2025; check they are separate.\n" in said, said
    said = ask(monkeypatch, engagement_id, "highest", **june)["answer"]
    assert said.startswith("Two accounts cover June 2025; check they are separate.\n") and "June 2025, 11.2 MWh" in said, said
    said = ask(monkeypatch, engagement_id, "count", query="documents", fuel="electricity", facility="Larch Point")["answer"]
    assert "The bill names “Larch Point”, but a reviewer filed it elsewhere: “larch_power_b.txt” (“Juniper Hill”)." in said, said
