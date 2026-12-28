import { existsSync } from "node:fs";
import path from "node:path";

import { expect, test, type Page } from "@playwright/test";

import { ADMIN_STATE_FILE } from "./global-setup";

/**
 * TEST-008 smoke: the core path of the product, end to end through the real UI, API and
 * database: create an engagement -> upload a fixture bill -> the bill is read -> accept a value
 * -> the accepted value survives a reload -> the recalculation shows a figure for it.
 *
 * It continues smoke.spec.ts (which runs first and saves the org admin's signed-in session), so
 * it needs no second email sign-in. The bill is a fictional text-layer PDF the rule readers read
 * in full (no Textract, no Claude): s1-test-suite/stationary_combustion/documents/SC-01. Its
 * expected values are in s1-test-suite/stationary_combustion/expected/SC-01.expected.json.
 *
 *   facility   Harborview Cold Storage LLC, 210 Dock Street, Erie, PA 16507
 *   period     2024-01-03 to 2024-02-01
 *   quantity   1,284 therm = 128.4 MMBtu of natural gas  ->  about 6.8 tCO2e
 */

const BILL = path.join(__dirname, "..", "..", "s1-test-suite", "stationary_combustion", "documents", "SC-01_lakeshore_gas_single_meter_therms.pdf");
const BILL_NAME = "SC-01_lakeshore_gas_single_meter_therms.pdf";
const FACILITY = "Harborview Cold Storage LLC";
const ADDRESS = "210 Dock Street, Erie, PA 16507";
// PRO-96: a system line is named by its facility, under a fuel folder named by the fuel.
const LINE = FACILITY;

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

// A step that cannot work fails in seconds, not at the end of the test timeout.
test.use({ storageState: ADMIN_STATE_FILE, actionTimeout: 15_000 });
test.setTimeout(60_000);

test("create an engagement -> upload a bill -> accept a value -> see the recalculation", async ({ page }) => {
  expect(existsSync(ADMIN_STATE_FILE), "smoke.spec.ts must run first: it saves the admin's session").toBe(true);

  let methodologyUrl = "";
  await test.step("create an engagement with one facility whose address matches the bill", async () => {
    await page.goto("/?view=setup");
    await page.getByLabel("New engagement name").fill("E2E core path");
    await page.getByRole("button", { name: "Create", exact: true }).click();
    await page.getByLabel("Company name").fill(FACILITY);
    await setReportingPeriod(page, { y: 2024, m: 1, d: 1 }, { y: 2024, m: 12, d: 31 });
    // Facilities are not on Engagement setup: they are listed in Methodology review, in the Organizational boundary
    // box ("Facilities in the organizational boundary"). Setup keeps autosaving the company and period meanwhile.
    await page.getByRole("button", { name: "Methodology review", exact: true }).click();
    const boundary = page.getByRole("region", { name: "Organizational boundary" });
    await boundary.getByRole("button", { name: "Add facility" }).click();
    // Setup autosaves after typing stops. The "Saved" label can already be showing from the company/period save, so it
    // cannot tell us the facility landed. Wait for the PATCH that carries the facility's address to succeed instead
    // (registered before the typing, so it cannot be missed).
    const facilitySaved = page.waitForResponse(
      (res) => res.request().method() === "PATCH" && /\/engagements\/[^/?]+$/.test(new URL(res.url()).pathname) && (res.request().postData() ?? "").includes(ADDRESS),
      { timeout: 30_000 }
    );
    await boundary.getByLabel("Facility name").fill(FACILITY);
    await boundary.getByLabel("Street address").fill(ADDRESS);
    const saved = await facilitySaved;
    expect(saved.ok(), "the save that carries the facility succeeded").toBe(true);
    const engagementUrl = new URL(saved.url());
    methodologyUrl = `${engagementUrl.origin}${engagementUrl.pathname}/methodology-review`;
    // The facilities list then settles on Saved for that save (not an earlier one).
    await expect(boundary.getByRole("status").filter({ hasText: "Saved" })).toBeVisible();
  });

  await test.step("upload the bill and wait until it is read", async () => {
    await page.getByRole("button", { name: "Upload", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "Upload evidence" });
    await dialog.getByLabel(/choose files/i).setInputFiles(BILL);
    // The upload list reports the batch's status; poll it (expect retries) instead of sleeping.
    await expect(dialog.getByText("1 of 1 file uploaded and read")).toBeVisible({ timeout: 30_000 });
    await dialog.getByRole("button", { name: "Go to Supporting documents" }).click();
  });

  await test.step("the bill is filed on the facility's natural gas line", async () => {
    await expect(page.getByText("1 document", { exact: true }).first()).toBeVisible();
    await page.getByRole("button", { name: LINE, exact: true }).first().click();
    await page.getByRole("button", { name: BILL_NAME, exact: true }).click();
  });

  await test.step("the quantity was read as the bill prints it, and Accept saves it", async () => {
    await expect(page.getByText("= 128.4 MMBtu, used in the calculation")).toBeVisible();
    await expect(page.getByRole("button", { name: "Select Activity quantity: 1,284 therm, to review" })).toBeVisible();
    await page.getByRole("button", { name: "Accept", exact: true }).click();
    await expect(page.getByRole("button", { name: "Select Activity quantity: 1,284 therm, accepted" })).toBeVisible();
  });

  await test.step("after a reload the quantity still reads accepted, by this reviewer", async () => {
    await page.reload();
    await expect(page.getByRole("button", { name: "Select Activity quantity: 1,284 therm, accepted" })).toBeVisible();
    await expect(page.getByText(/admin-.+@smoke\.test · accepted as read/)).toBeVisible();
  });

  await test.step("accept the rest of the bill's values: the calculation needs the fuel and the period", async () => {
    // S-02: "Accept all (N)" counts from the accept-all preview, asks first ("Accept N values?"), then sends one POST
    // with that count. Once saved, the preview says 0 and the button goes.
    await page.getByRole("button", { name: /^Accept all \(\d+\)$/ }).click();
    const confirm = page.getByRole("dialog", { name: /^Accept \d+ values?\?$/ });
    await confirm.getByRole("button", { name: /^Accept \d+ values?$/ }).click();
    await expect(confirm).toBeHidden();
    await expect(page.getByRole("button", { name: /^Accept all/ })).toHaveCount(0, { timeout: 30_000 });
    await expect(page.getByRole("button", { name: /^Select Fuel type: natural_gas, accepted/ })).toBeVisible();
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
    await expect(page.getByText("1 recomputed line")).toBeVisible();
    // 128.4 MMBtu x 53.06 kg CO2/MMBtu (EPA 2025, natural gas) plus CH4 and N2O: about 6.8 tCO2e.
    // The line is in the panel its row opens.
    await page.getByRole("region", { name: "Reported vs recomputed" }).getByRole("button", { name: /^natural gas$/i }).click();
    await expect(page.getByRole("region", { name: "Scope 1 › Stationary combustion by line" }).getByRole("row").nth(1)).toContainText("6.8");
  });
});
