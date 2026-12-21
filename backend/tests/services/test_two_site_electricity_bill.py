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


# --- review follow-ups: what counts as a site, several tables, periods after the table, total rows, page breaks ----

def test_a_facility_or_location_heading_does_not_make_a_bill_two_site() -> None:
    """A single-site bill with a head-office "Facility:" or "Location:" heading and another address reads as before."""

    for label in ("Facility", "Location"):
        office = f"{label}: Orchard Lane Head Office | 500 King St, Fairview, CO 80010\n"
        assert [r["mwh"] for r in sites(HEAD + office + SITE_A)] == [28.4]
        assert [r["mwh"] for r in sites(HEAD + SITE_A.replace("Site:", f"{label}:"))] == [28.4]


def test_a_service_location_heading_counts_as_a_site() -> None:
    renamed = (HEAD + SITE_A.replace("Site:", "Service location:") + SITE_B.replace("Site:", "Service location:"))
    assert sorted(r["mwh"] for r in sites(renamed)) == [7.25, 28.4]


PEAKS = ("Meter\tRead type\tOn-peak kWh\n" "EM-5002\tActual\t3,000\n"
         "Meter\tRead type\tOff-peak kWh\n" "EM-5002\tActual\t4,250\n")


def _site_b_with(tables: str) -> str:
    head, _, rest = SITE_B.partition("Meter\tRead type")
    return head + tables + "Site total - Cedar Annex\t$1,100.00\n"


def test_on_peak_and_off_peak_tables_of_one_site_are_summed() -> None:
    read = sites(HEAD + SITE_A + _site_b_with(PEAKS))
    assert sorted(r["mwh"] for r in read) == [7.25, 28.4]
    assert {r["facility"] for r in read} == {"Mill Road Depot", "Cedar Annex"}
    full = _read(text_bill(HEAD + SITE_A + _site_b_with(PEAKS)))
    assert any("summed_time_of_use" in (r["flags"] or []) for r in full)


def test_two_tables_that_are_not_parts_of_one_usage_hold_the_bill() -> None:
    unclear = ("Meter\tRead type\tUsage kWh\n" "EM-5002\tActual\t3,000\n"
               "Meter\tRead type\tUsage kWh\n" "EM-5002\tActual\t4,250\n")
    assert sites(HEAD + SITE_A + _site_b_with(unclear)) == []


def test_tables_of_different_meters_are_each_a_record() -> None:
    meters = ("Meter\tRead type\tUsage kWh\n" "EM-5002\tActual\t3,000\n"
              "Meter\tRead type\tUsage kWh\n" "EM-5003\tActual\t4,250\n")
    assert sorted(r["mwh"] for r in sites(HEAD + SITE_A + _site_b_with(meters))) == [3.0, 4.25, 28.4]


def test_a_period_printed_after_the_meter_table_is_the_sites_own() -> None:
    after = SITE_B.replace("Description\tQuantity", "Service period: 04/20/2025 to 05/19/2025\nDescription\tQuantity")
    read = {r["facility"]: (r["start"], r["end"]) for r in sites(HEAD + SITE_A + after)}
    assert read["Cedar Annex"] == ("2025-04-20", "2025-05-19")
    assert read["Mill Road Depot"] == ("2025-05-01", "2025-05-31")


def test_two_different_periods_inside_one_site_hold_the_bill() -> None:
    two = SITE_B.replace("Account HEC 88-1000-027", "Service period: 04/20/2025 to 05/19/2025\nAccount HEC 88-1000-027") \
        .replace("Description\tQuantity", "Service period: 05/20/2025 to 06/19/2025\nDescription\tQuantity")
    assert sites(HEAD + SITE_A + two) == []


def test_a_total_row_in_a_site_table_is_not_a_second_record() -> None:
    meters = ("Meter\tRead type\tPrevious\tCurrent\tUsage kWh\n" "EM-5002\tActual\t1\t2\t3,000\n"
              "EM-5003\tActual\t1\t2\t4,250\n" "Site total\tActual\t1\t2\t7,250\n")
    assert sorted(r["mwh"] for r in sites(HEAD + SITE_A + _site_b_with(meters))) == [3.0, 4.25, 28.4]


def test_a_total_row_that_is_not_the_sum_holds_the_bill() -> None:
    meters = ("Meter\tRead type\tPrevious\tCurrent\tUsage kWh\n" "EM-5002\tActual\t1\t2\t3,000\n"
              "EM-5003\tActual\t1\t2\t4,250\n" "Site total\tActual\t1\t2\t9,999\n")
    assert sites(HEAD + SITE_A + _site_b_with(meters)) == []


def _paged(text: str) -> dict[str, Any]:
    """The same bill as one page, with a page break after the second site's heading."""

    bill = text_bill(text)
    lines = text.split("\n")
    cut = next(i for i, line in enumerate(lines) if line.startswith("Site: Cedar Annex")) + 1
    first, second = "\n".join(lines[:cut]), "\n".join(lines[cut:])
    pages = [{"page_number": 1, "text": first}, {"page_number": 2, "text": second}]
    blocks = [{"block_id": f"b{n}", "page_number": n, "text": t, "confidence": None, "bounding_box": None,
               "source_reference_id": None} for n, t in ((1, first), (2, second))]
    return {**bill, "pages": pages, "text_blocks": blocks}


def test_a_heading_at_the_foot_of_a_page_is_read_with_its_table_on_the_next() -> None:
    out = _read(_paged(HEAD + SITE_A + SITE_B))
    assert sorted((r["mwh"], r["facility"]) for r in out) == [(7.25, "Cedar Annex"), (28.4, "Mill Road Depot")]


def test_the_summary_is_never_taken_as_a_sites_table() -> None:
    no_table = "Site: Cedar Annex\t22 Cedar Court, Suite 4, Rosedale, CO 80020\nNo usage this month.\n"
    assert sites(HEAD + SITE_A + no_table + SUMMARY) == []


# --- third review: one site with several tables, equal figures, time-of-use headings above the tables -------------

ONE_SITE_HEAD = HEAD + "Service address: 1 Mill Road, Fairview, CO 80010\n"
CHARGES = "Description\tQuantity\tRate\tAmount\nEnergy charge\t28,400 kWh\t$0.0421\t$1,195.64\n"


def _flags(text: str) -> list[list[str]]:
    return [r["flags"] or [] for r in _read(text_bill(text))]


def test_one_site_on_peak_and_off_peak_tables_are_summed_not_the_first_taken() -> None:
    tables = ("On-peak\n" "Meter\tRead type\tUsage kWh\n" "EM-5001\tActual\t20,000\n"
              "Off-peak\n" "Meter\tRead type\tUsage kWh\n" "EM-5001\tActual\t8,400\n")
    assert [r["mwh"] for r in sites(ONE_SITE_HEAD + tables + CHARGES)] == [28.4]
    assert any("summed_time_of_use" in f for f in _flags(ONE_SITE_HEAD + tables + CHARGES))


def test_one_site_tables_of_different_meters_are_each_a_record() -> None:
    tables = ("Meter\tRead type\tUsage kWh\n" "EM-5001\tActual\t20,000\n"
              "Meter\tRead type\tUsage kWh\n" "EM-5009\tActual\t8,400\n")
    assert sorted(r["mwh"] for r in sites(ONE_SITE_HEAD + tables)) == [8.4, 20.0]


def test_one_site_tables_that_are_not_parts_or_meters_hold_the_bill() -> None:
    tables = ("Meter\tRead type\tUsage kWh\n" "EM-5001\tActual\t20,000\n"
              "Meter\tRead type\tUsage kWh\n" "EM-5001\tActual\t8,400\n")
    assert sites(ONE_SITE_HEAD + tables) == []


def test_one_site_with_one_meter_table_and_its_charges_table_reads_as_before() -> None:
    table = "Meter\tRead type\tUsage kWh\n" "EM-5001\tActual\t28,400\n"
    assert [r["mwh"] for r in sites(ONE_SITE_HEAD + table + CHARGES)] == [28.4]


def test_equal_on_peak_and_off_peak_figures_are_both_read() -> None:
    peaks = PEAKS.replace("3,000", "10,000").replace("4,250", "10,000")
    read = sites(HEAD + SITE_A + _site_b_with(peaks))
    assert sorted(r["mwh"] for r in read) == [20.0, 28.4]


def test_two_meters_with_equal_figures_are_both_read() -> None:
    meters = ("Meter\tRead type\tUsage kWh\n" "EM-5001\tActual\t10,000\n"
              "Meter\tRead type\tUsage kWh\n" "EM-5009\tActual\t10,000\n")
    assert sorted(r["mwh"] for r in sites(HEAD + SITE_A.replace("EM-5001", "EM-5000") + _site_b_with(meters))) \
        == [10.0, 10.0, 28.4]
    assert sorted(r["mwh"] for r in sites(ONE_SITE_HEAD + meters)) == [10.0, 10.0]


def test_time_of_use_headings_above_each_table_sum_for_a_site() -> None:
    tables = ("On-peak\n" "Meter\tRead type\tUsage kWh\n" "EM-5002\tActual\t3,000\n"
              "Off-peak\n" "Meter\tRead type\tUsage kWh\n" "EM-5002\tActual\t4,250\n")
    read = sites(HEAD + SITE_A + _site_b_with(tables))
    assert sorted(r["mwh"] for r in read) == [7.25, 28.4]


def test_the_same_meter_and_figure_in_another_month_is_held_not_dropped() -> None:
    months = ("Service period: 04/01/2025 to 04/30/2025\n" "Meter\tRead type\tUsage kWh\n" "EM-5001\tActual\t9,000\n"
              "Service period: 05/01/2025 to 05/31/2025\n" "Meter\tRead type\tUsage kWh\n" "EM-5001\tActual\t9,000\n")
    assert sites(ONE_SITE_HEAD.replace("Service period (all sites): 05/01/2025 to 05/31/2025 (31 days)\n", "")
                 + months) == []
    assert sites(HEAD + SITE_A + _site_b_with(months)) == []


def test_a_reprint_with_no_new_period_is_not_double_counted() -> None:
    table = "Meter\tRead type\tUsage kWh\n" "EM-5001\tActual\t9,000\n"
    assert [r["mwh"] for r in sites(ONE_SITE_HEAD + table + table)] == [9.0]
