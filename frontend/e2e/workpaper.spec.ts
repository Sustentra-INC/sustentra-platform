import { existsSync } from "node:fs";
import path from "node:path";

import { expect, test, type Page } from "@playwright/test";

import { ADMIN_STATE_FILE } from "./global-setup";

/**
 * TEST-008 smoke: the core path of the product, end to end through the real UI, API and
 * database: create an engagement -> upload the company's workbook -> accept the facility list read from it
 * (PRO-121) -> upload a fixture bill -> the bill is read -> accept its record
 * -> the sign-off survives a reload -> the recalculation shows a figure for it.
 *
 * It continues smoke.spec.ts (which runs first and saves the org admin's signed-in session), so
 * it needs no second email sign-in. The bill is a fictional text-layer PDF the rule readers read
 * in full (no Textract, no Claude): s1-test-suite/stationary_combustion/documents/SC-01. Its
 * expected values are in s1-test-suite/stationary_combustion/expected/SC-01.expected.json.
 *
 * The workbook is fixtures/Harborview_GHG_inventory_2024.xlsx (fictional): a summary, a "Facility list" tab with the
 * facility below, and an emission factor tab. The rules read it; no AI.
 *
 *   facility   Harborview Cold Storage LLC, 210 Dock Street, Erie, PA 16507
 *   period     2024-01-03 to 2024-02-01
 *   quantity   1,284 therm = 128.4 MMBtu of natural gas  ->  about 6.8 tCO2e
 */

const BILL = path.join(__dirname, "..", "..", "s1-test-suite", "stationary_combustion", "documents", "SC-01_lakeshore_gas_single_meter_therms.pdf");
const BILL_NAME = "SC-01_lakeshore_gas_single_meter_therms.pdf";
const WORKBOOK_NAME = "Harborview_GHG_inventory_2024.xlsx";
const WORKBOOK = path.join(__dirname, "fixtures", WORKBOOK_NAME);
const FACILITY = "Harborview Cold Storage LLC";
const ADDRESS = "210 Dock Street, Erie, PA 16507";
// PRO-97: with no line plan a fuel has one Company-wide line, under a fuel folder named by the fuel.
const LINE = "Company-wide";

const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];

/** Setup's reporting period is a two-month calendar popover: pick the first day, then the last, then Apply. */
async function setReportingPeriod(page: Page, start: { y: number; m: number; d: number }, end: { y: number; m: number; d: number }): Promise<void> {
  await page.getByRole("button", { name: "Reporting period", exact: true }).click();
  const panel = page.getByRole("dialog", { name: "Choose reporting period" });
  const pick = async ({ y, m, d }: { y: number; m: number; d: number }) => {
    // Page the calendar until the day's month is on show (Previous month is on the left grid, Next month on the right).
    for (let guard = 0; guard < 60; guard++) {
      if ((await panel.getByRole("grid", { name: `${MONTHS[m - 1]} ${y}`, exact: true }).count()) > 0) break;
      const shown = (await panel.locator(".s1-drp__month-name").first().innerText()).split(" ");
      const left = Number(shown[1]) * 12 + MONTHS.indexOf(shown[0]);
      await panel.getByRole("button", { name: left > y * 12 + (m - 1) ? "Previous month" : "Next month" }).click();
    }
    await panel.getByRole("gridcell", { name: `${MONTHS[m - 1].slice(0, 3)} ${d}, ${y}`, exact: true }).click();
  };
  await expect(panel).toBeVisible();
  await pick(start);
  await pick(end);
  await expect(panel.getByText("Jan 1, 2024 to Dec 31, 2024")).toBeVisible();
  await panel.getByRole("button", { name: "Apply", exact: true }).click();
  await expect(panel).toBeHidden();
}

/** Uploads one file through the upload dialog, waits until it is read, and goes on to Supporting documents. */
async function uploadAndRead(page: Page, file: string, name: string): Promise<void> {
  await page.getByRole("button", { name: "Upload", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Upload evidence" });
  await dialog.getByLabel(/choose files/i).setInputFiles(file);
  // The dialog still lists the last upload until this one starts, so wait for this file's name first.
  await expect(dialog.getByText(name, { exact: true }).first()).toBeVisible();
  // The upload list reports the batch's status; poll it (expect retries) instead of sleeping.
  await expect(dialog.getByText("1 of 1 file uploaded and read")).toBeVisible({ timeout: 30_000 });
  await dialog.getByRole("button", { name: "Go to Supporting documents" }).click();
}

// A step that cannot work fails in seconds, not at the end of the test timeout.
test.use({ storageState: ADMIN_STATE_FILE, actionTimeout: 15_000 });
test.setTimeout(90_000);

test("create an engagement -> accept the company's facility list -> upload a bill -> accept its record -> see the recalculation", async ({ page }) => {
  expect(existsSync(ADMIN_STATE_FILE), "smoke.spec.ts must run first: it saves the admin's session").toBe(true);

  let methodologyUrl = "";
  await test.step("create an engagement with its company and reporting period", async () => {
    await page.goto("/?view=setup");
    await page.getByLabel("New engagement name").fill("E2E core path");
    await page.getByRole("button", { name: "Create", exact: true }).click();
    await page.getByLabel("Company name").fill(FACILITY);
    // Setup autosaves after typing stops, and its "Saved" label can already be showing for the company name. Wait for
    // the save that carries the period instead (registered before the period is picked, so it cannot be missed).
    const periodSaved = page.waitForResponse(
      (res) => res.request().method() === "PATCH" && /\/engagements\/[^/?]+$/.test(new URL(res.url()).pathname) && (res.request().postData() ?? "").includes("2024-12-31"),
      { timeout: 30_000 }
    );
    await setReportingPeriod(page, { y: 2024, m: 1, d: 1 }, { y: 2024, m: 12, d: 31 });
    expect((await periodSaved).ok(), "the save that carries the reporting period succeeded").toBe(true);
  });

  await test.step("upload the company's workbook, which holds its facility list", async () => {
    await uploadAndRead(page, WORKBOOK, WORKBOOK_NAME);
  });

  await test.step("the facility list read from the workbook waits in the Organizational boundary box, and one Accept takes it over", async () => {
    await page.getByRole("button", { name: "Methodology review", exact: true }).click();
    const boundary = page.getByRole("region", { name: "Organizational boundary" });
    // As the workbook gives it, with the document it came from. Nobody types a facility.
    await expect(boundary.getByLabel("Facility name")).toHaveCount(1);
    await expect(boundary.getByLabel("Facility name")).toHaveValue(FACILITY);
    await expect(boundary.getByRole("button", { name: WORKBOOK_NAME, exact: true })).toBeVisible();
    await expect(boundary.getByRole("button", { name: "Add facility", exact: true })).toBeVisible();
    // The grid region shows for every facility; the address is kept, not shown.
    await expect(boundary.getByRole("button", { name: /Grid region/ })).toHaveText("Not set");
    await expect(boundary.getByLabel("Street address")).toHaveCount(0);

    // The list has no Accept until the approach is accepted: choose it, then the box's own Accept.
    const acceptList = boundary.getByRole("button", { name: "Accept", exact: true });
    await expect(boundary.getByText("Accept the organizational boundary approach first.")).toBeVisible();
    await expect(acceptList).toHaveCount(0);
    const approach = boundary.getByRole("button", { name: "Choose: Organizational boundary approach", exact: true });
    await approach.click();
    await page.getByRole("option", { name: "Operational Control", exact: true }).click();
    await expect(approach).toHaveText("Operational Control");
    // The box's own Accept takes the approach and the list over together (PRO-159).
    const boxAccepted = page.waitForResponse(
      (res) => res.request().method() === "POST" && new URL(res.url()).pathname.endsWith("/methodology-review/boxes/boundary/accept"),
      { timeout: 30_000 }
    );
    await boundary.getByRole("button", { name: "Accept: Organizational boundary", exact: true }).click();
    const accepted = await boxAccepted;
    expect(accepted.ok(), "the Accept of the box succeeded").toBe(true);
    methodologyUrl = accepted.url().replace(/\/boxes\/boundary\/accept.*$/, "");
    const answer = (await accepted.json()) as { facility_shares: { facilities: { name: string; address?: string }[] }; list_refused?: string };
    expect(answer.list_refused, "the facility list was not refused").toBeFalsy();
    expect(answer.facility_shares.facilities.map((f) => [f.name, f.address]), "the address is kept").toEqual([[FACILITY, ADDRESS]]);
    // The accepted list stands: the same facility, and nothing to accept.
    await expect(boundary.getByText("Share (Operational Control)")).toBeVisible();
    await expect(boundary.getByRole("button", { name: "Undo accept: Organizational boundary", exact: true })).toBeVisible();
    await expect(acceptList).toHaveCount(0);
    await expect(boundary.getByLabel("Facility name")).toHaveValue(FACILITY);
  });

  await test.step("upload the bill and wait until it is read", async () => {
    await uploadAndRead(page, BILL, BILL_NAME);
  });

  await test.step("the bill is filed on the company-wide natural gas line", async () => {
    await expect(page.getByText("1 document", { exact: true }).first()).toBeVisible();
    await page.getByRole("button", { name: LINE, exact: true }).first().click();
    await page.getByRole("button", { name: BILL_NAME, exact: true }).click();
  });

  const panel = page.getByRole("dialog", { name: BILL_NAME });
  const stamp = panel.getByText(/^Accepted by [A-Z0-9]{1,2} · \d\d\/\d\d\/\d\d, /);

  await test.step("the bill opens in the panel, its record as the bill prints it", async () => {
    await expect(panel.getByRole("textbox", { name: "Level 2" })).toHaveValue("Natural gas");
    await expect(panel.getByRole("textbox", { name: "Start date" })).toHaveValue("01/03/24");
    await expect(panel.getByRole("textbox", { name: "End date" })).toHaveValue("02/01/24");
    await expect(panel.getByRole("textbox", { name: "Fuel quantity", exact: true })).toHaveValue("1,284");
    await expect(panel.getByRole("textbox", { name: "Fuel quantity unit" })).toHaveValue("therms");
    await expect(panel.getByRole("button", { name: "Select Fuel quantity: 1,284 therms, to review" }).first()).toBeVisible();
  });

  await test.step("one Accept signs the record off, with initials and the time", async () => {
    await panel.getByRole("button", { name: "Accept", exact: true }).click();
    await expect(stamp).toBeVisible();
    await expect(panel.getByRole("button", { name: "Select Fuel quantity: 1,284 therms, accepted" }).first()).toBeVisible();
  });

  await test.step("after a reload the record still reads accepted", async () => {
    await page.reload();
    await expect(stamp).toBeVisible();
    await expect(panel.getByRole("button", { name: "Accept", exact: true })).toHaveCount(0);
  });

  await test.step("accept the GWP set and the Scope 1 emission factor source on Methodology review", async () => {
    // Claire's Q2 (16 Dec): no recomputed figure shows until both are accepted. Done through the API the screen uses.
    const origin = new URL(page.url()).origin;
    const post = (path: string, data?: unknown) =>
      page.request.post(`${methodologyUrl}/${path}`, { data, headers: { Origin: origin } });
    expect((await post("gwp/edit", { value: { set: "AR5", horizon: "100-year" } })).ok()).toBe(true);
    expect((await post("boxes/gwp/accept")).ok()).toBe(true);
    const row = await post("rows", { group: "factor:scope1" });
    expect(row.ok()).toBe(true);
    const fieldId = (await row.json()).field_id as string;
    expect((await post(`${fieldId}/edit`, { value: { database: "EPA Hub 2025", source_id: "epa_ghg_hub_2025" } })).ok()).toBe(true);
    expect((await post("boxes/factors_scope1/accept")).ok()).toBe(true);
  });

  await test.step("Verification recomputes the natural gas line", async () => {
    // W-01 renamed "Verification results" to "Verification".
    await page.getByRole("button", { name: "Verification", exact: true }).click();
    const scope1 = page.locator('[data-box="scope1"]');
    await expect(scope1.getByText("0 of 1 accepted")).toBeVisible();
    await scope1.getByRole("button", { name: "Stationary combustion", exact: true }).click();
    await scope1.getByRole("button", { name: "Natural gas", exact: true }).click();
    // No recomputed figure in the table until the line is accepted (Claire's sheet, 1 Jan).
    const line = scope1.getByRole("row").filter({ has: page.getByRole("button", { name: LINE, exact: true }) });
    await expect(line.getByRole("cell").nth(1)).toHaveText("—");
    await line.getByRole("button", { name: LINE, exact: true }).click();
    // 128.4 MMBtu x 53.06 kg CO2/MMBtu (EPA 2025, natural gas) plus CH4 and N2O: about 6.8 tCO2e.
    const panelLines = page.getByRole("region", { name: "Scope 1 › Stationary combustion by line" });
    const row = panelLines.getByRole("row").nth(1);
    await expect(row).toContainText(LINE);
    await expect(row).toContainText("6.8");
    await panelLines.getByRole("button", { name: `Accept Natural gas · ${LINE}`, exact: true }).click();
    // The table shows whole tonnes.
    await expect(line.getByRole("cell").nth(1)).toHaveText("7");
    await expect(scope1.getByText("1 of 1 accepted")).toBeVisible();
  });
});
