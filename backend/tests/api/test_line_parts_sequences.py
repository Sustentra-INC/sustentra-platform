"""PRO-128: random edits, reverts and records coming and going on a line of therms and scf, against a separate calculation.

The calculation here reads the automatic factors once from each part's own trace and then works the parts by hand:
quantity x conversion x factor x GWP, each part's added up, times the line's share. A typed total is what it replaced's:
once records change that part's quantity, it no longer counts.
"""

from __future__ import annotations

import random
from typing import Any
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.tests.api.test_calculation_line_review import BASE, Rows, rows  # noqa: F401 - the fixtures
from backend.tests.api.test_ef_source_choice import LINES, add_fuel, stationary
from backend.tests.api.test_recalculation import wired  # noqa: F401 - the fixture

UNITS = ("therm", "scf")
GASES = ("CO2", "CH4", "N2O")
PER_TONNE = {"kg": 1e3, "g": 1e6}
# input -> the values typed for it, as a multiple of the automatic one
EDITS = {"activity.total": (1.5, 3.0), "unit_conversion": (1.01, 0.98), "ef.CO2": (1.1, 0.9), "ef.CH4": (2.0, 0.5),
         "gwp.CH4": (1.1, 1.2), "share": (0.5, 0.25)}
WHOLE = ("gwp.CH4", "share")


class Line:
    def __init__(self, client: TestClient, store: Any) -> None:  # noqa: ANN401
        self.client, self.store = client, store
        self.records: dict[str, tuple[str, float]] = {}
        for unit, quantity in zip(UNITS, (6500, 100000), strict=True):
            self.add(f"FIRST-{unit}", unit, quantity)
        self.key = stationary(client, "natural-gas")["key"]
        self.automatic: dict[tuple[str, str], tuple[float, str | None]] = {}
        inputs = self.trace()["inputs"]
        for unit in UNITS:
            for name in EDITS:
                side = inputs[self.id(inputs, name, unit)]["recomputed"]
                self.automatic[unit, name] = (float(side["value"]), side.get("unit"))
        self.typed: dict[tuple[str, str], list[tuple[float, float]]] = {}  # (part, input) -> (value, what it replaced)

    def add(self, name: str, unit: str, quantity: float) -> None:
        self.records[name] = (unit, quantity)
        add_fuel(self.store, "natural_gas", quantity, unit, name)

    def remove(self, name: str) -> None:
        del self.records[name]
        self.store.documents[:] = [d for d in self.store.documents if d["document_id"] != name]

    def trace(self) -> dict[str, Any]:
        return self.client.get(f"{LINES}/lines/{self.key}/trace").json()["trace"]

    @staticmethod
    def id(inputs: dict[str, Any], name: str, unit: str) -> str:
        return name if name in inputs else next(i for i in inputs if i.startswith(f"{name}#") and i.endswith({"therm": ".MMBtu", "scf": ".scf"}[unit]))

    def quantity(self, unit: str) -> float:
        return sum(q for u, q in self.records.values() if u == unit)

    def parts(self) -> list[str]:
        return [u for u in UNITS if any(held == u for held, _ in self.records.values())]

    def stack(self, unit: str, name: str) -> list[tuple[float, float]]:
        return self.typed.setdefault(("" if name in WHOLE else unit, name), [])

    def value(self, unit: str, name: str) -> float:
        automatic = self.quantity(unit) if name == "activity.total" else self.automatic[unit, name][0]
        stack = self.stack(unit, name)
        if not stack or (name == "activity.total" and stack[-1][1] != automatic):
            return automatic
        return stack[-1][0]

    def decide(self, unit: str, name: str, action: str, pick: random.Random) -> None:
        inputs = self.trace()["inputs"]
        target = self.id(inputs, name, unit)
        body: dict[str, Any] = {"action": action}
        if action == "edit":
            automatic, printed = self.automatic[unit, name]
            if name == "activity.total":
                automatic = self.quantity(unit)
            value = automatic * pick.choice(EDITS[name])
            body |= {"value": value, "reason": "checked", **({"unit": printed} if printed else {})}
        made = self.client.post(f"{BASE}/{self.key}/inputs/{quote(target)}/recomputed", json=body)
        assert made.status_code == 200, (unit, name, action, target, made.text)
        if action == "edit":
            self.stack(unit, name).append((value, automatic))
        else:
            self.stack(unit, name).pop()

    def expected(self) -> float:
        total = 0.0
        for unit in self.parts():
            energy = self.value(unit, "activity.total") * self.value(unit, "unit_conversion")
            for gas in GASES:
                factor = self.value(unit, f"ef.{gas}") if (unit, f"ef.{gas}") in self.automatic else None
                if factor is None:
                    factor = self.fixed[unit, gas]
                gwp = self.value(unit, "gwp.CH4") if gas == "CH4" else self.gwp[gas]
                total += energy * factor / PER_TONNE[self.per[unit, gas]] * gwp
        return total * self.value(self.parts()[0], "share") / 100.0


def _start(line: Line) -> None:
    """What the decisions here never touch: the N2O factor, the GWPs of CO2 and N2O, and each factor's mass unit."""

    inputs = line.trace()["inputs"]
    line.fixed, line.per = {}, {}
    for unit in UNITS:
        for gas in GASES:
            side = inputs[line.id(inputs, f"ef.{gas}", unit)]["recomputed"]
            line.per[unit, gas] = str(side["unit"]).split()[0].split("/")[0]
            if gas == "N2O":
                line.fixed[unit, gas] = float(side["value"])
    line.gwp = {gas: float(inputs[f"gwp.{gas}"]["recomputed"]["value"]) for gas in GASES}


@pytest.mark.parametrize("seed", range(60))
def test_random_sequences_match_a_separate_calculation(act_as, rows: Rows, wired: Any, seed: int) -> None:  # noqa: ANN001, F811, ANN401
    from backend.tests.api.test_calculation_line_review import ORG_A

    act_as("org_member", ORG_A)
    wired.documents, wired.results, wired.reviews = [], {}, {}
    pick = random.Random(seed)
    with TestClient(app) as client:
        line = Line(client, wired)
        _start(line)
        done: list[tuple[str, ...]] = []
        for step in range(10):
            what = pick.choice(["edit"] * 5 + ["revert"] * 2 + ["add", "remove"])
            if what == "add":
                unit = pick.choice(UNITS)
                line.add(f"MORE-{step}", unit, pick.choice([200, 5000]))
                done.append(("add", unit))
            elif what == "remove":
                if len(line.records) == 1:
                    continue
                name = pick.choice(sorted(line.records))
                done.append(("remove", name))
                line.remove(name)
            else:
                unit = pick.choice(line.parts())
                name = pick.choice(list(EDITS))
                if what == "revert" and not line.stack(unit, name):
                    continue
                done.append((what, unit, name))
                line.decide(unit, name, what, pick)
            body = client.get(LINES).json()
            found = next(ln for ln in body["calculation_lines"] if ln["key"] == line.key)
            expected = line.expected()
            assert found["results"]["total_co2e_t"] == pytest.approx(expected, rel=1e-9), done
            assert body["rollup"]["nodes"]["scope1_total"]["co2e_t"] == pytest.approx(expected, rel=1e-9), done
