"""A fictional engagement for Ask Sustentra, made up from a number: client, facilities, bills, requests and exclusions all
change with ``seed``. It returns what is true of it (``World``), from what was put in and not from any lookup or check.

Used by the answer corpus (``test_ask_corpus_db``) and by the real-model run (``backend/scripts/ask_eval.py``).
"""

from __future__ import annotations

import calendar
import random
from dataclasses import dataclass, field

from backend.tests.db.test_engagements import BASE, ORG_A, call
from backend.tests.db.test_methodology_review import SUGGESTION, act, suggest
from backend.tests.db.test_request_replies import client_reply
from backend.tests.services.test_calculation_lines import _elec, _gas
from backend.tests.services.test_engagement_recalculation_service import FakeStore

SITES = ("Orchard Street Bakery", "Dunmore Foundry", "Pine Hollow", "North Quay Depot", "Larkspur Mill", "Hadley Creek Plant",
         "Tern Island Works", "Bramble Lane", "Copperfield Plant", "West Ferry Cold Store", "Gannet Road", "Silver Birch Campus")
CLIENTS = ("Marrow & Pike Foods", "Ellery Glass", "Tallis Brothers", "Coldwater Textiles", "Juniper Pet Supply", "Ostler Bikes")
PEOPLE = ("Imke Vos", "Ruben Adeyemi", "Priya Lindqvist", "Tomas Okafor", "Hana Brandt", "Giles Moreau")
ELSEWHERE = ("Fox Meadow", "Quarry Bank", "Saltmarsh Yard")  # never on the engagement
MONTHS = calendar.month_name


@dataclass(frozen=True)
class Bill:
    """One document and what it says."""

    id: str
    file: str
    kind: str  # "natural gas" | "electricity" | "diesel"
    site: str
    first: int  # month, of 2025 unless ``year`` says otherwise
    last: int
    quantity: float
    unit: str
    accepted: bool
    year: int = 2025

    @property
    def months(self) -> list[int]:
        return list(range(self.first, self.last + 1))


@dataclass(frozen=True)
class Request:
    id: str
    title: str
    text: str
    state: str  # "draft" | "sent" | "replied" | "closed"


@dataclass
class World:
    id: str
    client: str
    sites: list[str]
    people: list[str]
    bills: list[Bill] = field(default_factory=list)
    requests: list[Request] = field(default_factory=list)
    excluded: dict[str, tuple[str, str, bool]] = field(default_factory=dict)  # ref -> (what, why, accepted)
    stated: dict[str, float] = field(default_factory=dict)  # the company's own totals: "scope1" -> t CO2e
    statement: str = ""  # its file
    id_of_statement: str = ""

    def of(self, kind: str, site: str = "") -> list[Bill]:
        return [b for b in self.bills if b.kind == kind and site in ("", b.site)]


def _file(rng: random.Random, kind: str, site: str, month: int, year: int) -> str:
    short = {"natural gas": "gas", "electricity": "power", "diesel": "diesel"}[kind]
    slug = site.split()[0].lower()
    return rng.choice([f"{slug}_{short}_{year}-{month:02d}.pdf", f"{short.title()} bill {site.split()[0]} {MONTHS[month][:3]} {year}.pdf",
                       f"INV-{rng.randrange(10000, 99999)}-{short}-{month:02d}.pdf"])


def build(store: FakeStore, seed: int) -> World:
    rng = random.Random(seed)
    sites = rng.sample(SITES, 3)
    people = rng.sample(PEOPLE, 2)
    settings = {"facilities": [{"facilityId": f"F{n}", "name": s} for n, s in enumerate(sites, 1)],
                "clientContacts": [{"name": p, "email": f"c{n}@client.test"} for n, p in enumerate(people)],
                "assuranceLevel": "Limited"}
    client = rng.choice(CLIENTS)
    made = call("POST", BASE, "a_member", {"name": "FY2025", "client_name": client, "reporting_period_start": "2025-01-01",
                                           "reporting_period_end": "2025-12-31", "settings": settings})
    assert made.status_code == 201, made.text
    world = World(made.json()["id"], client, sites, people)

    def add(kind: str, site: str, first: int, last: int, accepted: bool, quantity: float, year: int = 2025) -> None:
        unit = {"natural gas": "MMBtu" if seed % 2 else "therm", "electricity": "kWh" if seed % 3 else "MWh", "diesel": "gallon"}[kind]
        start, end = f"{year}-{first:02d}-01", f"{year}-{last:02d}-{calendar.monthrange(year, last)[1]}"
        record = _elec(quantity, site, start, end) if kind == "electricity" else _gas(
            quantity, start, end, plant=site, fuel=kind.replace(" ", "_"))
        record |= {"activity_quantity": (quantity, unit), "activity_unit": (unit, None)}
        bill = Bill(f"d{seed}x{len(world.bills) + 1:02d}", _file(rng, kind, site, first, year), kind, site, first, last, quantity, unit,
                    accepted, year)
        store.add_document(bill.id, "CT-S2-ELEC" if kind == "electricity" else "CT-S1-FUELQTY", [record], engagement_id=world.id,
                           org_id=str(ORG_A), decision="accepted" if accepted else None)
        store.documents[-1] |= {"file_name": bill.file, "processing_status": "completed"}
        world.bills.append(bill)

    a, b, c = sites
    gas_waits, power_waits, gap = 7, rng.choice((6, 8)), rng.choice((3, 4, 5))
    for month in range(1, 10):
        if month != gap:
            add("natural gas", a, month, month, month != gas_waits, rng.randrange(1200, 9800) + rng.choice((0, 0.5, 0.25)))
    for month in range(5, 9):
        scale = 1 if seed % 3 == 0 else 1000
        add("electricity", a, month, month, True, rng.randrange(41, 390) * scale + (rng.randrange(1, 9) * (0.1 if scale == 1 else 7)))
        add("electricity", b, month, month, month != power_waits, rng.randrange(41, 390) * scale + rng.randrange(1, 9) * (0.1 if scale == 1 else 3))
    add("diesel", b, 2, 2, True, rng.randrange(200, 900))
    add("natural gas", c, 6, 7, True, rng.randrange(1200, 9800))
    add("natural gas", c, 12, 12, True, rng.randrange(1200, 9800), 2024)  # before the reporting period
    world.stated = {"scope1": rng.randrange(400, 4000) + 0.4, "scope2": rng.randrange(400, 4000) + 0.7}
    world.statement = f"{client.split()[0].lower()}-ghg-statement-2025.xlsx"
    world.id_of_statement = f"d{seed}st"
    store.add_document(world.id_of_statement, "CT-GHG-WORKBOOK", [{"scope1_total": (world.stated["scope1"], "tCO2e"),
                                                          "scope2_total": (world.stated["scope2"], "tCO2e")}],
                       engagement_id=world.id, org_id=str(ORG_A))
    store.documents[-1] |= {"file_name": world.statement, "processing_status": "completed"}

    world.requests = [
        Request(f"R{seed}a", f"{MONTHS[gap]} gas bill", f"Please send the {MONTHS[gap]} 2025 natural gas bill for {a}.", "sent"),
        Request(f"R{seed}b", "Meter change", f"Please explain the meter change at {b}.", "replied"),
        Request(f"R{seed}c", "Refrigerant log", f"Please send the refrigerant service log for {c}.", "closed"),
        Request(f"R{seed}d", "Fleet list", "Please send the list of company vehicles.", "draft")]
    for r in world.requests:
        raised = call("POST", f"{BASE}/{world.id}/requests", "a_member", {
            "id": r.id, "type": "clarify", "whatIsNeeded": r.text, "source": {"origin": "requests_tab", "itemLabel": r.title}})
        assert raised.status_code == 201, raised.text
        if r.state != "draft":
            assert call("POST", f"{BASE}/{world.id}/requests/send", "a_member", {"askIds": [r.id]}).status_code == 200
        if r.state in ("replied", "closed"):
            client_reply(world.id, r.id, with_file=False)
        if r.state == "closed":
            shut = call("POST", f"{BASE}/{world.id}/requests/{r.id}/resolve", "a_member", {})
            assert shut.status_code == 200, shut.text
    world.excluded = {"meth:exclusion:inventory": ("Leased forklifts", "their fuel is bought by the landlord", True),
                      "meth:exclusion:boundary": ("The Vetch Hill office", "it was sold in January 2025", False)}
    for ref, (what, why, accepted) in world.excluded.items():
        key = ref.removeprefix("meth:")
        suggest(world.id, key, {**SUGGESTION, "value": f"{what} are left out: {why}." if what.endswith("s") else f"{what} is left out: {why}."})
        if accepted:
            done = act(world.id, key, "accept")
            assert done.status_code == 200, done.text
    return world
