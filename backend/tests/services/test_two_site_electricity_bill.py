"""A summary electricity bill that covers two service sites: each site is its own record, with its own quantity, period
and facility (17 Dec live check: the second site was read as nothing, only the first site's meter table was).
Every bill here is fictional."""

from __future__ import annotations

from typing import Any

from backend.app.services.ai_extraction import AI_DISAGREES
from backend.tests.services.test_ai_first_extraction import ELEC, FakeAI, aliases, by, rd, run
from backend.tests.services.test_electricity_reader_gaps import _read, text_bill

HEAD = ("Harborview Electric Cooperative\tSummary Billing Statement\n"
        "Orchard Lane Foods Ltd.\tAccount number\tHEC-SUM 88-1000-900\n"
        "Service period (all sites): 05/01/2025 to 05/31/2025 (31 days)\n")
SITE_A = ("Site: Mill Road Depot\t1 Mill Road, Fairview, CO 80010\n"
          "Account HEC 88-1000-014\tRate SG-D\n"
          "Meter\tRead type\tPrevious\tCurrent\tUsage kWh\tMax demand kW\n"
          "EM-5001\tActual\t100,000\t128,400\t28,400\t90\n"
          "Description\tQuantity\tRate\tAmount\n"
          "Energy charge\t28,400 kWh\t$0.0421\t$1,195.64\n"
          "Site total - Mill Road Depot\t$1,500.00\n")
SITE_B = ("Site: Cedar Annex\t22 Cedar Court, Suite 4, Rosedale, CO 80020\n"
          "Account HEC 88-1000-027\tRate C-1\n"
          "Meter\tRead type\tPrevious\tCurrent\tUsage kWh\tMax demand kW\n"
          "EM-5002\tActual\t50,000\t57,250\t7,250\tn/a\n"
          "Description\tQuantity\tRate\tAmount\n"
          "Energy charge\t7,250 kWh\t$0.1288\t$933.80\n"
          "Site total - Cedar Annex\t$1,100.00\n")
SUMMARY = ("Summary of all sites\nItem\tUsage kWh\tAmount\nMill Road Depot\t28,400\n"
           "Cedar Annex\t7,250\nCombined total, all sites\t35,650\t$2,600.00\n")
TWO_SITES = HEAD + SITE_A + SITE_B + SUMMARY

MILL = {"mwh": 28.4, "facility": "Mill Road Depot", "address": "1 Mill Road, Fairview, CO 80010"}
CEDAR = {"mwh": 7.25, "facility": "Cedar Annex", "address": "22 Cedar Court, Suite 4, Rosedale, CO 80020"}


def sites(text: str) -> list[dict[str, Any]]:
    return [{k: r[k] for k in ("mwh", "facility", "address", "start", "end")} for r in _read(text_bill(text))]


def test_each_site_of_a_two_site_bill_is_its_own_record() -> None:
    read = sites(TWO_SITES)
    period = {"start": "2025-05-01", "end": "2025-05-31"}
    assert sorted(read, key=lambda r: r["mwh"], reverse=True) == [{**MILL, **period}, {**CEDAR, **period}]
    assert all(r["mwh"] != 35.65 for r in read)  # the combined total is not a record


def test_the_order_of_the_sites_does_not_matter() -> None:
    assert sorted(r["mwh"] for r in sites(HEAD + SITE_B + SITE_A + SUMMARY)) == [7.25, 28.4]


def test_three_sites_are_three_records() -> None:
    third = SITE_B.replace("Cedar Annex", "Pine Shed").replace("22 Cedar Court, Suite 4, Rosedale", "9 Pine Way, Lakeview") \
        .replace("EM-5002", "EM-5003").replace("7,250", "3,100")
    assert sorted(r["mwh"] for r in sites(HEAD + SITE_A + SITE_B + third)) == [3.1, 7.25, 28.4]


def test_a_site_with_its_own_period_gets_it() -> None:
    own = SITE_B.replace("Account HEC 88-1000-027", "Service period: 04/20/2025 to 05/19/2025\nAccount HEC 88-1000-027")
    # the period must sit between the site's heading and its meter table: so it does here
    read = {r["facility"]: (r["start"], r["end"]) for r in sites(HEAD + SITE_A + own)}
    assert read["Cedar Annex"] == ("2025-04-20", "2025-05-19")


def test_the_pdf_text_without_tabs_reads_the_same() -> None:
    plain = TWO_SITES.replace("\t", "   ")
    assert sorted(r["mwh"] for r in sites(plain)) == [7.25, 28.4]


def test_a_site_without_a_meter_table_holds_the_bill_not_the_first_site() -> None:
    broken = HEAD + SITE_A + "Site: Cedar Annex\t22 Cedar Court, Suite 4, Rosedale, CO 80020\nNo usage this month.\n"
    assert sites(broken) == []


def test_a_bill_of_one_site_is_read_as_before() -> None:
    assert [r["mwh"] for r in sites(HEAD + SITE_A)] == [28.4]
    assert [r["mwh"] for r in sites(HEAD + SITE_A + SUMMARY)] == [28.4]


def test_two_headings_for_one_address_are_not_two_sites() -> None:
    again = SITE_A.replace("Mill Road Depot", "Mill Road Depot (annex)")
    assert [r["mwh"] for r in sites(HEAD + SITE_A + again)] == [28.4]


# --- AI-first: two sites are two records, and the rules check each one --------------------------------------------

ROWS = [(1, "Harborview Electric Cooperative - Electricity Bill"), (1, "Account Number HEC-SUM 88-1000-900"),
        (1, "Service period (all sites): 05/01/2025 to 05/31/2025"),
        (1, "Site: Mill Road Depot | 1 Mill Road, Fairview, CO 80010"),
        (1, "Meter | Read type | Previous | Current | Usage kWh | Max demand kW"),
        (1, "EM-5001 | Actual | 100,000 | 128,400 | 28,400 | 90"),
        (1, "Site: Cedar Annex | 22 Cedar Court, Suite 4, Rosedale, CO 80020"),
        (1, "Meter | Read type | Previous | Current | Usage kWh | Max demand kW"),
        (1, "EM-5002 | Actual | 50,000 | 57,250 | 7,250 | n/a"),
        (1, "Combined total, all sites | 35,650")]


def two_site_reply() -> dict[str, Any]:
    at = aliases(ROWS)
    period = "Service period (all sites): 05/01/2025 to 05/31/2025"
    records = []
    for site, address, meter, kwh in (("Mill Road Depot", "1 Mill Road, Fairview, CO 80010", "EM-5001", "28,400"),
                                       ("Cedar Annex", "22 Cedar Court, Suite 4, Rosedale, CO 80020", "EM-5002", "7,250")):
        records.append({"readings": [
            rd("facility_name", site, f"Site: {site}", at[f"Site: {site}"]),
            rd("meter_number", meter, meter, at[meter]),
            rd("activity_quantity", kwh, kwh, at[kwh], "kWh"),
            rd("service_period_start", "05/01/2025", period, "L3"),
            rd("service_period_end", "05/31/2025", period, "L3")]})
    return {"document_kind": "electricity_bill", "kind_quote": "Electricity Bill", "kind_line": "L1",
            "document_values": [], "records": records}


def test_ai_first_two_sites_are_two_records_and_each_agrees_with_the_rules() -> None:
    outcome, ctx = run(ELEC, ROWS, FakeAI(two_site_reply()))
    assert outcome.ran and outcome.held is None
    rule_quantities = by([i for i in ctx["rules"]["items"]], "activity_quantity")
    assert sorted(q["normalized_value"] for q in rule_quantities.values()) == [7.25, 28.4]  # the rules read both
    items = outcome.outcome.result["items"]
    quantities = by(items, "activity_quantity")
    assert {q["normalized_value"] for q in quantities.values()} == {7.25, 28.4}
    assert outcome.outcome.result["record_count"] == 2
    assert not any(AI_DISAGREES in i["validation_flags"] for i in quantities.values())
    assert {i["normalized_value"] for i in items if i["field_name"] == "facility_name"} == {"Mill Road Depot", "Cedar Annex"}
