# ruff: noqa: F811
"""Accept all never takes a value Sustentra's AI read differently (``ai_disagrees``).

Same in-memory stores as test_review_bulk.py (its ``env`` fixture). The reason is ``ai_disagrees`` and carries the AI's
alternative. ``include_flagged`` never lifts it. A single accept or edit still works, as before.

Hand-worked, fictional gas bill (Hub 2025 natural gas, 53.06 kg CO2/MMBtu, HHV 1.026 MMBtu/Mscf): the rules read
6,692 ccf (X), Sustentra's AI read 6,939.6 therm (Y).
  Before: Accept all with include_flagged counted X: 6,692 ccf = 669,200 scf x 0.001026 = 686.5992 MMBtu
          x 53.06 = 36,430.95 kg CO2 (36.43095 t).
  After:  Accept all counts 0 kg (the value waits). A person accepting X gets the same 36,430.95 kg; a person editing
          to Y (6,939.6 therm = 693.96 MMBtu) gets 693.96 x 53.06 = 36,821.5 kg.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

from backend.app.services.review_bulk_service import AI_DISAGREES_REASON, plan_accept_all
from backend.tests.api.test_accept_all_date_missing import _single
from backend.tests.api.test_review_bulk import URL, _item, _post, env  # noqa: F401 - the fixture


def without_ids(audit_rows: object) -> str:
    """The rows as text without their random ids, which can hold any digits."""
    return re.sub(r"[0-9a-f]{8}-?(?:[0-9a-f]{4}-?){3}[0-9a-f]{12}", "", repr(audit_rows))

ALT = {"value": 6939.6, "unit": "therm", "source_reference": {"document_id": "D", "page_number": 1, "text_snippet": "6,939.6 therms"}}
QTY = "candidate::EV-1::D::activity_quantity::r1"


def _gas_bill() -> list[dict[str, Any]]:
    quantity = _item("D", "activity_quantity", 6692.0, unit="ccf", flags=["ai_disagrees"])
    quantity["ai_alternative"] = dict(ALT)
    return [
        quantity,
        _item("D", "fuel_type", "natural_gas"),                                    # A: clean
        _item("D", "meter_number", "M-9", flags=["estimated_read"]),               # C: an ordinary warning
        _item("D", "service_period_start", "2025-01-01"),
        _item("D", "service_period_end", "2025-01-31"),
    ]


def _co2_kg(quantity_ccf: Decimal) -> Decimal:
    return quantity_ccf * 100 * Decimal("0.001026") * Decimal("53.06")


def test_hand_worked_numbers() -> None:
    assert _co2_kg(Decimal("6692")).quantize(Decimal("0.01")) == Decimal("36430.95")
    assert (Decimal("6939.6") / 10 * Decimal("53.06")).quantize(Decimal("0.1")) == Decimal("36821.5")  # therm: 10 per MMBtu


def test_preview_and_post_hold_the_value_with_and_without_include_flagged(env: dict[str, Any]) -> None:
    env["add"]("D", _gas_bill())
    for include in (False, True):
        response = env["client"].get(URL.format(doc="D") + "/preview", params={"include_flagged": include})
        assert response.status_code == 200, response.text
        body = response.json()
        assert QTY not in body["fields"]
        held = next(s for s in body["skipped"] if s["field"] == QTY)
        assert held["reason"] == "ai_disagrees" and held["ai_alternative"] == ALT
        assert body["held"]["ai_disagrees"] == 1
        # other flags are unchanged: the meter warning waits without include_flagged, is accepted with it
        assert ("candidate::EV-1::D::meter_number::r1" in body["fields"]) is include

    response = _post(env, "D", {"include_flagged": True})
    assert response.status_code == 200, response.text
    body = response.json()
    assert QTY not in body["accepted_fields"]
    held = next(s for s in body["skipped"] if s["field"] == QTY)
    assert held == {"field": QTY, "reason": "ai_disagrees", "warning_codes": ["ai_disagrees"], "ai_alternative": ALT}
    assert body["held"]["ai_disagrees"] == 1
    # after: nothing is counted for the bill's quantity (0 kg CO2) until a person decides
    counted = [r for r in env["client"].get("/v1/documents/D/reviews").json() if r["candidate_id"] == QTY]
    assert counted == []
    audit = [e for e in env["audit"].events if e["event_type"] == "review_values_bulk_accepted"]
    assert audit[0]["metadata"]["held_ai_disagrees"] == 1 and "6939" not in without_ids(audit)


def test_field_keys_naming_the_value_still_skip_it(env: dict[str, Any]) -> None:
    env["add"]("D", _gas_bill())
    body = _post(env, "D", {"include_flagged": True, "field_keys": [QTY]}).json()
    assert body["accepted"] == 0
    assert [s for s in body["skipped"] if s["reason"] != "not_selected"] == [
        {"field": QTY, "reason": "ai_disagrees", "warning_codes": ["ai_disagrees"], "ai_alternative": ALT}]


def test_a_single_accept_of_the_rules_value_still_works_and_counts_x(env: dict[str, Any]) -> None:
    items = _gas_bill()
    env["add"]("D", items)
    response = _single(env, "D", "activity_quantity", items)
    assert response.status_code in (200, 201), response.text
    stored = [r for r in env["client"].get("/v1/documents/D/reviews").json() if r["candidate_id"] == QTY]
    assert stored and stored[-1]["decision"] == "accepted"
    assert _co2_kg(Decimal("6692")).quantize(Decimal("0.01")) == Decimal("36430.95")
    # and now it is decided, so a later accept all leaves it as such
    again = _post(env, "D", {"include_flagged": True}).json()
    assert next(s for s in again["skipped"] if s["field"] == QTY)["reason"] == "already_decided"


# --- the service on its own ---------------------------------------------------------------------------------
def _result(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{"canonical_type_id": "CT-OTHER", "items": items}]


def test_service_a_b_c_hand_checked() -> None:
    a = _item("D", "fuel_type", "natural_gas")
    b = _item("D", "meter_number", "M-1", flags=["ai_disagrees"])
    b["ai_alternative"] = {"value": "M-7", "unit": None, "source_reference": None}
    c = _item("D", "account_number", "A-1", flags=["unit_ambiguous"])
    for include in (False, True):
        plan = plan_accept_all(_result([a, b, c]), [], include_flagged=include, document_id="D", evidence_id="EV-1")
        accepted = [x["candidate_id"] for x in plan.accept]
        assert accepted == ([a["candidate_id"], c["candidate_id"]] if include else [a["candidate_id"]])
        skipped = {s["field"]: s for s in plan.skipped}
        assert skipped[b["candidate_id"]]["reason"] == AI_DISAGREES_REASON == "ai_disagrees"
        assert skipped[b["candidate_id"]]["ai_alternative"]["value"] == "M-7"
        if not include:
            assert skipped[c["candidate_id"]]["reason"] == "flagged"
    # a flagged value without an alternative still waits, and carries none
    b2 = _item("D", "meter_number", "M-1", flags=["ai_disagrees"])
    plan = plan_accept_all(_result([b2]), [], include_flagged=True, document_id="D", evidence_id="EV-1")
    assert plan.accept == [] and plan.skipped == [{"field": b2["candidate_id"], "reason": "ai_disagrees",
                                                   "warning_codes": ["ai_disagrees"]}]


def test_service_an_ai_reading_keeps_its_own_reason() -> None:
    both = _item("D", "meter_number", "M-2", flags=["ai_suggested", "ai_disagrees"])
    plan = plan_accept_all(_result([both]), [], include_flagged=True, document_id="D", evidence_id="EV-1")
    assert plan.skipped[0]["reason"] == "ai_reading"
