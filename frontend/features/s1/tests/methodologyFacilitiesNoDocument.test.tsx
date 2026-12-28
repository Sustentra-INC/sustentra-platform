/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const mock = vi.hoisted(() => ({ review: null as unknown }));
vi.mock("../../../lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../lib/api")>()),
  api: vi.fn((path: string) => Promise.resolve(path.endsWith("/locations") ? { items: [] } : mock.review)),
}));

import { getMethodologyReview } from "../api/methodologyReview";
import { BackendMethodologyReview } from "../components/BackendMethodologyReview";
import { WithMethodologyFacts, type MethodologyFacts } from "../components/SummaryDocumentReview";
import type { EngagementConfig, FacilityOption } from "../types";
import { factsReadByDocument } from "../utils/methodologyFacts";
import server from "./fixtures/methodologyFacilitiesNoDocument.json";

/** PRO-121: the server's own answers for a list with a facility no document names: Salem Annex (added on the page) and
 *  Salem Works (its share was accepted before the lists), waiting for Accept and accepted. */

afterEach(cleanup);

const NAMES = ["Dover Plant", "Harbor Plant", "Salem Annex", "Salem Works"];
const GRID = [{ code: "RFCW", name: "RFC West" }];

async function openPage(review: unknown, settings: object) {
  mock.review = review;
  const engagement = { engagementId: "e1", facilities: [], ...settings } as unknown as EngagementConfig;
  render(<BackendMethodologyReview engagementId="e1" onOpenDocument={vi.fn()} facilities={{ engagement, onChange: vi.fn(), gridRegions: GRID }} />);
  await screen.findByText("Facilities in the organizational boundary");
  return (screen.getAllByLabelText("Facility name") as HTMLInputElement[]).map((n) => n.value).sort();
}

describe("A facility no document names", () => {
  it.each(["pending", "accepted"] as const)("shows on Methodology review with the others (%s)", async (state) => {
    const { review, settings } = server[state];
    expect(review.facility_list.facilities.filter((f) => !("source" in f)).map((f) => f.name)).toEqual(["Salem Annex", "Salem Works"]);
    expect(await openPage(review, settings)).toEqual(NAMES);
    // Without the page's own copy of the edits, the server's list shows them too.
    cleanup();
    if (state === "pending") expect(await openPage(review, { facilities: settings.facilities })).toEqual(NAMES);
  });

  it.each(["pending", "accepted"] as const)("leaves the facts of the documents readable (%s)", async (state) => {
    mock.review = server[state].review;
    expect(factsReadByDocument(await getMethodologyReview("e1"))).toEqual(new Map());
    const seen: (MethodologyFacts | undefined)[] = [];
    render(<WithMethodologyFacts engagementId="e1" documentId="d1">{(facts) => { seen.push(facts); return <p>open</p>; }}</WithMethodologyFacts>);
    expect(await screen.findByText("open")).toBeInTheDocument();
    expect(seen.at(-1)).toBeDefined(); // read, not failed
  });

  it("an odd row never blanks the page", async () => {
    const { review, settings } = server.pending;
    const odd = [
      { facilityId: "a", name: "No source", source: null },
      { facilityId: "b", name: "Empty source", source: {} },
      { facilityId: "c", name: "Nulls", address: null, gridRegion: null, sharePct: null, jointVenturePct: null, controlShare: null, listKey: null, accountNumbers: null, meterNumbers: null },
      { name: "No id" },
      { facilityId: "d" },
    ];
    const list = { ...review.facility_list, facilities: odd };
    expect(await openPage({ ...review, facility_list: list }, {})).toEqual(["", "Empty source", "No id", "No source", "Nulls"]);
    cleanup();
    const old = { facilities: odd as unknown as FacilityOption[] }; // stored, with no list from the documents
    expect(await openPage({ ...review, facility_list: { state: "none", signature: "" } }, old)).toHaveLength(odd.length);
    cleanup();
    expect(await openPage({ ...review, facility_list: undefined, facility_shares: undefined }, settings)).toHaveLength(settings.facilities.length);
  });
});

describe("PRO-4: the consolidation approach says what it does to the list below", () => {
  it("shows the hint under the approach when the facility list is on the page", async () => {
    const { review, settings } = server.pending;
    await openPage(review, settings);
    expect(screen.getByText("↓ Sets the share of each facility below").closest('[data-field-id="consolidation_approach"]')).not.toBeNull();
  });
});
