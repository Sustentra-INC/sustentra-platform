/* @vitest-environment jsdom */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const server = vi.hoisted(() => ({
  get: {} as Record<string, () => unknown>,
  put: null as null | ((field: string, body: { value: string; base_version: number }) => unknown),
  puts: [] as { field: string; value: string; base_version: number }[],
}));
vi.mock("../../../lib/api", async (importOriginal) => {
  const real = await importOriginal<typeof import("../../../lib/api")>();
  return {
    ...real,
    api: vi.fn(async (path: string, options?: { method?: string; body?: unknown }) => {
      if (options?.method === "PUT") {
        const field = path.split("/").pop()!;
        const body = options.body as { value: string; base_version: number };
        server.puts.push({ field, ...body });
        if (server.put) return server.put(field, body);
        return { field, value: body.value, version: body.base_version + 1, updated_by: "Sam Lee", updated_at: "2026-12-30T10:00:00Z" };
      }
      const read = server.get[path.split("/").pop()!];
      if (!read) throw new real.ApiError(404, "engagement_not_found", { detail: "engagement_not_found" }, null);
      return read();
    }),
  };
});

import { ApiError } from "../../../lib/api";
import type { CalculationLine, Recalculation } from "../api/recalculation";
import { signoffKey, type SignoffState } from "../api/signoffs";
import type { FindingsField } from "../api/findingsPage";
import { changedSinceShown, loaded, resetDrafts, unsavedFindings, useField } from "../components/findings/drafts";
import { SummaryTable } from "../components/findings/VerificationSummary";
import { FieldsContext } from "../components/findings/FieldInput";
import { FindingsPage } from "../components/findings/FindingsPage";
import { SignOffContext, type SignOffContextValue } from "../components/SignOff";
import { SHOW_NEW_FINDINGS } from "../constants/features";
import type { LeaveGuard } from "../document-panel/leave";
import { engagementConfig } from "../fixtures/engagementConfig";
import type { EngagementConfig } from "../types";
import type { Finding } from "../types/verification";
import calcLines from "./fixtures/calculationLines.json";
import liveExample from "./fixtures/recalculationLive.json";

vi.setConfig({ testTimeout: 30_000 });

const LINES = calcLines as unknown as CalculationLine[];
const recalculation = (lines: CalculationLine[] = LINES) => ({ ...(liveExample as unknown as Recalculation), engagement_id: "ENG-1", calculation_lines: lines });
const person = (name: string, extra: object = {}) => ({
  name, initials: "SL", user_id: name, at: "2026-12-29T09:00:00Z", mine: true, stale: false, stale_reason: null, stale_parts: [], ...extra,
});
const emptyTrail = [
  { page: "supporting_documents", accepted: [], reviewed: [] },
  { page: "methodology_review", accepted: null, reviewed: [] },
  { page: "verification", accepted: [], reviewed: [] },
  { page: "findings_and_conclusions", accepted: [], reviewed: [] },
];

beforeEach(() => {
  server.get = {
    recalculation: () => recalculation(),
    "evidence-tree": () => ({ blocks: { supporting: { scopes: [] } } }),
    "findings-fields": () => ({ items: [] }),
    "review-trail": () => ({ items: emptyTrail }),
    "review-basis": () => ({ basis: "B1" }),
  };
  server.put = null;
  server.puts = [];
});
afterEach(() => {
  cleanup();
  resetDrafts();
});

const posts: unknown[][] = [];
function context(states: SignoffState[] = [], extra: Partial<SignOffContextValue> = {}): SignOffContextValue {
  return {
    states: new Map(states.map((s) => [signoffKey(s), s])),
    unread: false,
    readOnly: null,
    me: { userId: "u1", isAdmin: false },
    post: async (...args: unknown[]) => {
      posts.push(args);
      return {} as SignoffState;
    },
    onState: () => {},
    refresh: () => {},
    onArchived: () => {},
    onEngagementGone: () => {},
    onForbidden: () => {},
    ...extra,
  } as SignOffContextValue;
}

interface Extra {
  engagement?: Partial<EngagementConfig>;
  findings?: Finding[];
  states?: SignoffState[];
  canWrite?: boolean;
  onError?: (error: unknown) => boolean;
  onGuard?: (guard: LeaveGuard | null) => void;
}

function draw({ engagement = {}, findings = [], states = [], canWrite = true, onError = () => false, onGuard }: Extra = {}) {
  return render(
    <SignOffContext.Provider value={context(states, canWrite ? {} : { readOnly: "staff" })}>
      <FindingsPage
        engagement={{ ...engagementConfig, engagementId: "ENG-1", ...engagement }}
        findings={findings}
        userId="u1"
        canWrite={canWrite}
        onError={onError}
        onGuard={onGuard}
      />
    </SignOffContext.Provider>
  );
}

const summary = () => screen.findByRole("table", { name: "Summary table" });
const detail = () => screen.findByRole("table", { name: "Detail table" });
const rowOf = (table: HTMLElement, name: string | RegExp) =>
  within(table).getByRole("rowheader", { name }).closest("tr") as HTMLTableRowElement;
const cells = (row: HTMLTableRowElement) => [...row.querySelectorAll("td")].map((td) => td.textContent);
const accepted = (key: string): SignoffState => ({
  target_type: "calc_line", target_key: key, role: "reviewer", signed: true, by: { name: "Sam Lee", initials: "SL", user_id: "u1" },
  at: "2026-12-29T09:00:00Z", stale: false, stale_reason: null, stale_parts: [],
});
const box = async (name: string) => (await screen.findByRole("button", { name })).closest("section") as HTMLElement;
const conclusions = async () => within(await box("Conclusions")).getByRole("textbox") as HTMLTextAreaElement;

describe("Findings and conclusions, the new page", () => {
  it("is off", () => {
    expect(SHOW_NEW_FINDINGS).toBe(false);
  });

  it("has the sheet's sections in its order and no opinion section", async () => {
    const { container } = draw();
    await summary();
    expect([...container.querySelectorAll("h1, h2, h3")].map((h) => h.textContent)).toEqual([
      "Findings and conclusions", "Engagement summary", "Engagement overview", "Materiality", "Observations on methodology",
      "Summary of verification", "Significant judgment", "Limitation of the procedures", "Subsequent events", "Conclusions", "Review trail",
    ]);
    expect(container.textContent).not.toMatch(/opinion|SAI|Claude/i);
  });

  it("reads the overview and materiality from engagement setup", async () => {
    draw({ engagement: { clientName: "Acme Foods", assuranceLevel: "Limited", materialityThreshold: "3%" } });
    const overview = await box("Engagement overview");
    for (const label of ["Company name", "Engagement name", "Reporting period", "Regulation", "Methodology", "Assurance standard", "Data scope", "Assurance level"]) {
      expect(within(overview).getByText(label)).toBeTruthy();
    }
    expect(within(overview).getByText("Acme Foods")).toBeTruthy();
    expect(within(overview).getByText("GHG Protocol Corporate Standard")).toBeTruthy();
    expect(within(await box("Materiality")).getByText("±3%")).toBeTruthy();
  });

  it("gives every blank field the sheet asks for", async () => {
    draw();
    await summary();
    for (const name of ["Notes", "Summary", "Inventory Boundary", "Method", "Base year and recalculation", "Observations"]) {
      expect(screen.getByRole("textbox", { name })).toBeTruthy();
    }
    for (const name of ["Significant judgment", "Limitation of the procedures", "Subsequent events", "Conclusions"]) {
      expect(screen.getByRole("textbox", { name })).toBeTruthy();
    }
    for (const basis of ["location-based", "market-based"]) {
      expect((screen.getByRole("textbox", { name: `Corrected misstatement, ${basis}` }) as HTMLInputElement).value).toBe("");
      expect((screen.getByRole("textbox", { name: `Uncorrected misstatement, ${basis}` }) as HTMLInputElement).value).toBe("");
    }
  });

  it("with no data shows the marks Verification uses, never 0", async () => {
    server.get.recalculation = () => ({
      engagement_id: "ENG-1", gwp_set: "AR5", categories: {}, scope_totals: {}, tolerance_pct: 5, comparisons: [],
      needs_input: [], awaiting_review: [], not_recalculated: [], documents_considered: 0, calculation_lines: [],
      reporting_period: null,
    });
    draw();
    const table = await summary();
    for (const name of ["Total emissions, location-based", "Total emissions, market-based"]) {
      const shown = cells(rowOf(table, name)).slice(0, 4);
      expect(shown).not.toContain("0");
      expect(shown[0]).toBe("Not detected");
      expect(shown.slice(1)).toEqual(["—", "—", "—"]);
    }
  });

  it("shows Recalculated minus Reported over Reported only for accepted lines, and no short total", async () => {
    draw({ states: [accepted("s1:stationary:natural-gas:fac-kc01")] });
    const table = await detail();
    // 3,452 recalculated − 3,300 reported = +152, 4.6% of reported.
    expect(cells(rowOf(table, "Natural gas · Kent Cannery")).slice(0, 4)).toEqual(["3,300", "3,452", "+152", "+4.6%"]);
    expect(cells(rowOf(table, /· Diesel trucks$/))[1]).toBe("—");
    expect(cells(rowOf(table, "Scope 1 total"))[1]).toBe("—");
    for (const name of ["Scope 2 location-based total", "Scope 2 market-based total"]) expect(rowOf(table, name)).toBeTruthy();
    const order = within(table).getAllByRole("rowheader").map((h) => h.textContent!);
    expect(order[0]).toBe("Scope 1 total");
    expect(order.indexOf("Scope 2 location-based total")).toBeLessThan(order.indexOf("Scope 2 market-based total"));
  });

  it("puts a registered finding on its row and lists the rest under the table", async () => {
    const finding = (id: string, dataPointId: string, sentence: string): Finding => ({
      id, dataPointId, dataPointLabel: "Somewhere", sentence, cause: "x", magnitude: 1, status: "open",
    } as unknown as Finding);
    draw({ findings: [finding("F1", "vr:s1-stationary", "Gas is overstated."), finding("F2", "vr:gone", "No row for this.")] });
    const table = await detail();
    expect(rowOf(table, "Stationary combustion").textContent).toContain("Gas is overstated.");
    expect(table.textContent).not.toContain("No row for this.");
    expect(screen.getByRole("heading", { name: "Findings registered by the verifier" })).toBeTruthy();
    expect(screen.getByText(/No row for this\./)).toBeTruthy();
  });

  it("draws 300 calculation lines", async () => {
    const base = LINES[0]!;
    server.get.recalculation = () => recalculation(Array.from({ length: 300 }, (_, i) => ({ ...base, key: `s1:stationary:natural-gas:f${i}`, label: `Site ${i}` })));
    draw();
    const table = await detail();
    expect(within(table).getAllByRole("rowheader", { name: /· Site \d+$/ })).toHaveLength(300);
  });

  it("shows hostile text as text", async () => {
    const hostile = '<img src=x onerror="window.__hit=1"> =HYPERLINK("x") \u202e';
    server.get["findings-fields"] = () => ({ items: [{ field: "conclusions", value: hostile, version: 1, updated_by: "<b>x</b>", updated_at: "2026-12-29T09:00:00Z" }] });
    const { container } = draw({ engagement: { clientName: hostile } });
    await waitFor(async () => expect((await conclusions()).value).toBe(hostile));
    expect(container.querySelector("img, b")).toBeNull();
  });

  it("goes back to the engagement list for another organisation's engagement", async () => {
    server.get = {};
    const onError = vi.fn(() => true);
    draw({ onError });
    await waitFor(() => expect(onError).toHaveBeenCalled());
    expect((onError.mock.calls[0] as unknown[])[0]).toBeInstanceOf(ApiError);
  });

  it("lets a viewer read and not write", async () => {
    server.get["findings-fields"] = () => ({ items: [{ field: "conclusions", value: "Read me", version: 1, updated_by: "Sam", updated_at: "2026-12-29T09:00:00Z" }] });
    draw({ canWrite: false });
    await waitFor(async () => expect((await conclusions()).value).toBe("Read me"));
    for (const input of screen.getAllByRole("textbox")) expect((input as HTMLInputElement).readOnly).toBe(true);
    const trail = await screen.findByRole("table", { name: "Review trail" });
    expect(within(trail).queryByRole("button", { name: /Accept|Review$/ })).toBeNull();
  });

  it("keeps the rest of the page when one read fails, and reads it again", async () => {
    const good = server.get.recalculation!;
    server.get.recalculation = () => {
      throw new Error("down");
    };
    draw();
    const failed = await screen.findByText(/Could not load the results\./);
    expect(await conclusions()).toBeTruthy();
    expect(await screen.findByRole("table", { name: "Review trail" })).toBeTruthy();
    server.get.recalculation = good;
    fireEvent.click(within(failed).getByRole("button", { name: "Try again" }));
    expect(await summary()).toBeTruthy();
  });

  it("takes no typing while the saved text could not be read", async () => {
    server.get["findings-fields"] = () => {
      throw new Error("down");
    };
    draw();
    expect(await screen.findByText(/Could not load\./)).toBeTruthy();
    expect((await conclusions()).readOnly).toBe(true);
    expect(await summary()).toBeTruthy();
  });
});

describe("typing on the page", () => {
  const typeIn = async (value: string) => {
    const input = await conclusions();
    await waitFor(() => expect(input.readOnly).toBe(false));
    fireEvent.change(input, { target: { value } });
    return input;
  };

  it("saves on leaving the field and says who and when", async () => {
    draw();
    const input = await typeIn("All fine");
    await act(async () => void fireEvent.blur(input));
    expect(server.puts).toEqual([{ field: "conclusions", value: "All fine", base_version: 0 }]);
    expect(await screen.findByText(/^Saved by Sam Lee · /)).toBeTruthy();
    expect(unsavedFindings()).toBe(false);
  });

  it("keeps the text through a failed save, leaving the page and coming back, and warns before a reload", async () => {
    server.put = () => {
      throw new Error("Network is down");
    };
    const page = draw();
    const input = await typeIn("Do not lose me");
    await act(async () => void fireEvent.blur(input));
    expect(await screen.findByText(/Not saved: Network is down/)).toBeTruthy();
    const event = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(event);
    expect(event.defaultPrevented).toBe(true);
    page.unmount();
    draw();
    expect((await conclusions()).value).toBe("Do not lose me");
    server.put = null;
    await act(async () => void fireEvent.click(await screen.findByRole("button", { name: "Retry" })));
    expect(await screen.findByText(/^Saved by Sam Lee · /)).toBeTruthy();
  });

  it("asks before the page is left with text it cannot save", async () => {
    server.put = () => {
      throw new Error("down");
    };
    let guard: LeaveGuard | null = null;
    draw({ onGuard: (g) => (guard = g) });
    await typeIn("Unsaved");
    let answer: boolean | undefined;
    await act(async () => {
      void guard!.ask().then((ok) => (answer = ok));
    });
    fireEvent.click(await screen.findByRole("button", { name: "Go back" }));
    await waitFor(() => expect(answer).toBe(false));
    expect((await conclusions()).value).toBe("Unsaved");
    await act(async () => {
      void guard!.ask().then((ok) => (answer = ok));
    });
    fireEvent.click(await screen.findByRole("button", { name: "Close without saving" }));
    await waitFor(() => expect(answer).toBe(true));
    expect(unsavedFindings()).toBe(false);
  });

  it("shows both texts when someone else saved, and writes mine only when told to", async () => {
    const theirs = { field: "conclusions", value: "Their words", version: 4, updated_by: "Taylor", updated_at: "2026-12-29T09:00:00Z" };
    server.put = (field, body) => {
      if (body.base_version !== 4) throw new ApiError(409, "field_changed", { detail: "field_changed", current: theirs }, null);
      return { ...theirs, value: body.value, version: 5 };
    };
    draw();
    const input = await typeIn("My words");
    await act(async () => void fireEvent.blur(input));
    expect(await screen.findByText(/Changed by Taylor/)).toBeTruthy();
    expect(screen.getByText("Their words")).toBeTruthy();
    expect(input.value).toBe("My words");
    await act(async () => void fireEvent.blur(input));
    expect(server.puts).toHaveLength(1);
    await act(async () => void fireEvent.click(screen.getByRole("button", { name: "Keep mine" })));
    expect(server.puts[1]).toEqual({ field: "conclusions", value: "My words", base_version: 4 });
    expect(await screen.findByText(/^Saved by Taylor/)).toBeTruthy();
  });

  it("keeps very long text whole and says why it is not saved", async () => {
    server.put = () => {
      throw new ApiError(422, "value_too_long", { detail: "value_too_long" }, null);
    };
    draw();
    const long = "x".repeat(25_000);
    const input = await typeIn(long);
    await act(async () => void fireEvent.blur(input));
    expect(await screen.findByText(/At most 20,000 characters\./)).toBeTruthy();
    expect(input.value).toHaveLength(25_000);
  });
});

describe("the review trail", () => {
  it("names who accepted and reviewed each page and marks an outdated one", async () => {
    server.get["review-trail"] = () => ({
      items: [
        { page: "supporting_documents", accepted: [person("Ana")], reviewed: [person("Bo", { stale: true, stale_reason: "values" })] },
        { page: "methodology_review", accepted: null, reviewed: [person("Cy")] },
        { page: "verification", accepted: [person("Di"), person("Ed")], reviewed: [] },
        { page: "findings_and_conclusions", accepted: [], reviewed: [] },
      ],
    });
    draw();
    const trail = await screen.findByRole("table", { name: "Review trail" });
    expect(cells(rowOf(trail, "Supporting documents"))[0]).toMatch(/^Ana · /);
    expect(cells(rowOf(trail, "Supporting documents"))[1]).toContain("Needs review again");
    expect(cells(rowOf(trail, "Methodology review"))[0]).toBe("");
    expect(cells(rowOf(trail, "Verification"))[0]).toMatch(/Di · .*Ed · /);
    expect(cells(rowOf(trail, "Verification"))[1]).toBe("—");
  });

  it("accepts and reviews this page with the other pages' sign-off", async () => {
    posts.length = 0;
    draw();
    const trail = await screen.findByRole("table", { name: "Review trail" });
    const row = rowOf(trail, "Findings and conclusions");
    await act(async () => void fireEvent.click(within(row).getByRole("button", { name: "Accept Findings and conclusions" })));
    expect(posts[0]).toEqual([{ type: "page", key: "findings_and_conclusions" }, "sign", "preparer", expect.objectContaining({ basis: "B1" })]);
    expect(within(row).getByRole("button", { name: /^Review/ })).toBeTruthy();
  });
});

describe("what an independent review found", () => {
  const typeIn = async (value: string) => {
    const input = await conclusions();
    await waitFor(() => expect(input.readOnly).toBe(false));
    fireEvent.change(input, { target: { value } });
    return input;
  };
  const field = (value: string, version: number, by = "Sam Lee") => ({ field: "conclusions", value, version, updated_by: by, updated_at: "2026-12-29T09:00:00Z" });

  /** A server that keeps the text as the real one does, and can lose the answer of the next save. */
  function keeping(value: string, version: number) {
    const stored = { value, version, lose: false };
    server.get["findings-fields"] = () => ({ items: stored.version ? [field(stored.value, stored.version)] : [] });
    server.put = (_, body) => {
      if (body.value !== stored.value) {
        if (body.base_version !== stored.version) throw new ApiError(409, "field_changed", { detail: "field_changed", current: field(stored.value, stored.version) }, null);
        stored.value = body.value;
        stored.version += 1;
      }
      if (stored.lose) {
        stored.lose = false;
        throw new TypeError("Failed to fetch");
      }
      return field(stored.value, stored.version);
    };
    return stored;
  }

  /** The page with its sign-offs' route answered by `post`. */
  function drawSigning(post: SignOffContextValue["post"], findings: Finding[] = [], extra: Partial<SignOffContextValue> = {}) {
    return render(
      <SignOffContext.Provider value={context([], { post, ...extra })}>
        <FindingsPage engagement={{ ...engagementConfig, engagementId: "ENG-1" }} findings={findings} userId="u1" canWrite onError={() => false} />
      </SignOffContext.Provider>
    );
  }
  const trailRow = async () => rowOf(await screen.findByRole("table", { name: "Review trail" }), "Findings and conclusions");
  const press = async (name: string | RegExp) => {
    const button = within(await trailRow()).getByRole("button", { name });
    await act(async () => void fireEvent.click(button));
  };
  const ACCEPT = "Accept Findings and conclusions";
  const REVIEW = /^Review Findings/;

  it("1: saves the old text typed back after a save whose answer was lost", async () => {
    const stored = keeping("Old words", 1);
    draw();
    await waitFor(async () => expect((await conclusions()).value).toBe("Old words"));
    stored.lose = true;
    const input = await typeIn("New words");
    await act(async () => void fireEvent.blur(input));
    expect(await screen.findByText(/Not saved:/)).toBeTruthy();
    await typeIn("Old word");
    await typeIn("Old words");
    await act(async () => void fireEvent.blur(input));
    await waitFor(() => expect(stored.value).toBe("Old words"));
    expect(input.value).toBe("Old words");
    expect(screen.queryByText(/Changed by/)).toBeNull();
    expect(unsavedFindings()).toBe(false);
  });

  it("1: typing on after a lost answer is not a conflict with oneself", async () => {
    const stored = keeping("", 0);
    draw();
    stored.lose = true;
    const input = await typeIn("First");
    await act(async () => void fireEvent.blur(input));
    await typeIn("First and more");
    await act(async () => void fireEvent.blur(input));
    await waitFor(() => expect(stored.value).toBe("First and more"));
    expect(screen.queryByText(/Changed by/)).toBeNull();
  });

  it("2: Accept and Review say what the page showed", async () => {
    keeping("Read me", 3);
    const sent: unknown[][] = [];
    const finding = { id: "F1", dataPointId: "vr:s1-stationary", dataPointLabel: "Stationary", sentence: "Gas.", cause: "x", status: "open" } as unknown as Finding;
    drawSigning(async (...args) => (sent.push(args), {} as SignoffState), [finding]);
    await waitFor(async () => expect((await conclusions()).value).toBe("Read me"));
    await summary();
    await press(ACCEPT);
    await press(REVIEW);
    const shown = expect.objectContaining({
      basis: "B1",
      fields: { conclusions: 3 },
      accepted: [],
      findings: [{ data_point_id: "vr:s1-stationary", label: "Stationary", sentence: "Gas.", status: "open" }],
      overview: expect.objectContaining({ methodology: "GHG Protocol Corporate Standard", materiality: "5" }),
    });
    await waitFor(() => expect(sent).toHaveLength(2));
    expect(sent.map((a) => a[3])).toEqual([shown, shown]);
  });

  it.each([ACCEPT, REVIEW])("2: a refused %s reads the page again and shows both texts", async (button) => {
    const stored = keeping("What I read", 1);
    let refresh = 0;
    drawSigning(
      async () => {
        stored.value = "What Taylor wrote";
        stored.version = 2;
        server.get["findings-fields"] = () => ({ items: [field(stored.value, 2, "Taylor")] });
        throw new ApiError(409, "page_changed", { detail: "page_changed", fields: ["conclusions"] }, null);
      },
      [],
      { refresh: () => void refresh++ }
    );
    await waitFor(async () => expect((await conclusions()).value).toBe("What I read"));
    await press(button);
    expect(await screen.findByText(/Changed by Taylor/)).toBeTruthy();
    expect(screen.getByText("What Taylor wrote")).toBeTruthy();
    expect((await conclusions()).value).toBe("What I read");
    expect(document.activeElement).toBe(await conclusions());
    expect(refresh).toBeGreaterThan(0);
    // Nothing was typed: leaving loses nothing. Signing again waits for the choice.
    expect(unsavedFindings()).toBe(false);
    await act(async () => void fireEvent.click(screen.getByRole("button", { name: "Use theirs" })));
    expect((await conclusions()).value).toBe("What Taylor wrote");
  });

  it("3: Review saves what is typed before it signs", async () => {
    const order: string[] = [];
    server.put = (name, body) => (order.push("save"), { field: name, value: body.value, version: 1, updated_by: "Sam", updated_at: "2026-12-29T09:00:00Z" });
    const sent: unknown[][] = [];
    drawSigning(async (...args) => (order.push("sign"), sent.push(args), {} as SignoffState));
    await typeIn("Typed, not left");
    await press(REVIEW);
    await waitFor(() => expect(order).toEqual(["save", "sign"]));
    expect(sent[0]![3]).toEqual(expect.objectContaining({ fields: { conclusions: 1 } }));
  });

  it.each([ACCEPT, REVIEW])("4: %s with a field that cannot be saved goes to that field and signs nothing", async (button) => {
    server.put = () => {
      throw new Error("down");
    };
    const sent: unknown[] = [];
    drawSigning(async () => (sent.push(1), {} as SignoffState));
    const input = await typeIn("Unsaved");
    const seen = vi.fn();
    input.scrollIntoView = seen;
    await act(async () => void fireEvent.click(screen.getByRole("button", { name: "Conclusions" })));
    await press(button);
    await waitFor(() => expect(document.activeElement).toBe(input));
    expect(seen).toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Conclusions" }).getAttribute("aria-expanded")).toBe("true");
    expect(sent).toHaveLength(0);
  });

  it("7: a recalculation answer without comparisons leaves the rest of the page", async () => {
    const quiet = vi.spyOn(console, "error").mockImplementation(() => {});
    server.get.recalculation = () => ({ engagement_id: "ENG-1" });
    draw();
    await typeIn("Still typing");
    const verification = await box("Summary of verification");
    expect(await within(verification).findByText(/Could not load\./)).toBeTruthy();
    expect(within(verification).getByRole("textbox", { name: "Observations" })).toBeTruthy();
    expect((await conclusions()).value).toBe("Still typing");
    quiet.mockRestore();
  });

  it("8: says nothing of categories counted as 0 when there are none", () => {
    const empty = { reported: null, recomputed: null, absolute: null };
    const figures = { inventory: () => ({ total: empty, live: { excludesLocked: ["Process emissions"], countedAsZero: [] } }), s1Live: undefined, s1Notes: [] };
    const { container } = render(
      <FieldsContext.Provider value={{ scope: "u1|ENG-1", engagementId: "ENG-1", readOnly: true, unread: false, onRefused: () => {}, onSaved: () => {} }}>
        <SummaryTable figures={figures as never} tolerancePct={5} />
      </FieldsContext.Provider>
    );
    expect(container.textContent).not.toContain("counted as 0");
  });

  it("9: long unbroken names wrap where the new page shows them", () => {
    const css = readFileSync(resolve(__dirname, "../styles/s1-workpaper.css"), "utf8");
    const wraps = [...css.matchAll(/^([^\n{}]+)\{([^{}]*overflow-wrap: anywhere[^{}]*)\}/gm)].flatMap((m) => m[1]!.split(",").map((s) => s.trim()));
    for (const selector of [".s1-fc .s1-out-meta dd", ".s1-fc-table th.s1-vp-name", ".s1-fc-entry", ".s1-fc-people li > span", ".s1-fc-trail .s1-state"]) {
      expect(wraps).toContain(selector);
    }
  });

  const pageChanged = (fields: string[]) => new ApiError(409, "page_changed", { detail: "page_changed", fields }, null);
  /** Bo changes Conclusions after Ana's page was read; Ana, who typed nothing, presses Accept. */
  async function changedByBo() {
    const stored = keeping("What I read", 1);
    drawSigning(async () => {
      stored.value = "What Bo wrote";
      stored.version = 2;
      server.get["findings-fields"] = () => ({ items: [field(stored.value, stored.version, "Bo")] });
      throw pageChanged(["conclusions"]);
    });
    await waitFor(async () => expect((await conclusions()).value).toBe("What I read"));
    await press(ACCEPT);
    await screen.findByText(/Changed by Bo/);
    return stored;
  }

  it("B1: with nothing typed, only the other person's text can be taken; typing brings both choices back", async () => {
    await changedByBo();
    expect(screen.getByText(/Changed by Bo · /).textContent).toMatch(/^Changed by Bo · /);
    expect(screen.getByText("What Bo wrote")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Use theirs" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Keep mine" })).toBeNull();
    const input = await typeIn("What I read, and more");
    expect(screen.getByText(/Changed by Bo/).textContent).toMatch(/^Not saved\. Changed by Bo · /);
    await act(async () => void fireEvent.click(screen.getByRole("button", { name: "Keep mine" })));
    expect(server.puts).toEqual([{ field: "conclusions", value: "What I read, and more", base_version: 2 }]);
    expect(input.value).toBe("What I read, and more");
  });

  it("B2: nothing is signed while the evidence tree could not be read, and the page is read again", async () => {
    const good = server.get["evidence-tree"]!;
    let reads = 0;
    server.get["evidence-tree"] = () => {
      reads += 1;
      throw new Error("down");
    };
    const sent: { basis: string }[] = [];
    drawSigning(async (...args) => {
      sent.push(args[3]!);
      if (!args[3]!.basis) throw pageChanged([]);
      return {} as SignoffState;
    });
    await summary();
    await press(ACCEPT);
    await waitFor(() => expect(reads).toBe(2));
    server.get["evidence-tree"] = good;
    await press(REVIEW);
    await summary();
    await press(ACCEPT);
    expect(sent.map((s) => s.basis)).toEqual(["", "", "B1"]);
  });

  it.each(["evidence-tree", "review-basis"])("C2: a failed %s read says so beside the figures and can be tried again", async (read) => {
    const good = server.get[read]!;
    server.get[read] = () => {
      throw read === "review-basis" ? new ApiError(503, "figure_unavailable", { detail: "figure_unavailable" }, null) : new Error("down");
    };
    draw();
    await summary();
    const verification = await box("Summary of verification");
    const line = within(verification).getByRole("alert");
    expect(line.textContent).toBe(read === "review-basis" ? "Could not load.  Try again" : "Could not load. down Try again");
    server.get[read] = good;
    await act(async () => void fireEvent.click(within(line).getByRole("button", { name: "Try again" })));
    await waitFor(() => expect(within(verification).queryByText(/Could not load\./)).toBeNull());
    expect(await summary()).toBeTruthy();
  });

  it("C2: a refusal because only the figures changed says what it said, with no such line", async () => {
    drawSigning(async () => {
      server.get["review-basis"] = () => ({ basis: "B2" });
      throw pageChanged([]);
    });
    await summary();
    await press(ACCEPT);
    expect((await trailRow()).textContent).toContain("The sign-off wasn't saved. Try again.");
    expect(screen.queryByText(/Could not load/)).toBeNull();
  });

  it("C1: says the registered findings could not be read, and reads them again", async () => {
    const again = vi.fn();
    const page = (extra: object) => (
      <SignOffContext.Provider value={context()}>
        <FindingsPage engagement={{ ...engagementConfig, engagementId: "ENG-1" }} findings={[]} userId="u1" canWrite onError={() => false} onReadFindings={again} {...extra} />
      </SignOffContext.Provider>
    );
    const { rerender } = render(page({ findingsUnread: true }));
    await summary();
    expect(screen.queryByText(/Could not load/)).toBeNull(); // still on its way
    rerender(page({ findingsUnread: true, findingsProblem: new Error("down") }));
    const line = within(await box("Summary of verification")).getByRole("alert");
    expect(line.textContent).toBe("Could not load. down Try again");
    fireEvent.click(within(line).getByRole("button", { name: "Try again" }));
    expect(again).toHaveBeenCalledTimes(1);
    rerender(page({}));
    expect(screen.queryByText(/Could not load/)).toBeNull();
  });

  describe("B2: no other read of the page may fail and still allow a sign-off", () => {
    const signed = async () => {
      const sent: { basis: string }[] = [];
      const post = async (...args: Parameters<SignOffContextValue["post"]>) => {
        sent.push(args[3]!);
        if (!args[3]!.basis) throw pageChanged([]);
        return {} as SignoffState;
      };
      return { sent, post };
    };
    const down = () => {
      throw new Error("down");
    };

    it("the typed fields, which are then read again and not shown as somebody's change", async () => {
      const { sent, post } = await signed();
      server.get["findings-fields"] = down;
      drawSigning(post);
      await summary();
      server.get["findings-fields"] = () => ({ items: [field("Bo's words", 1, "Bo")] });
      await press(ACCEPT);
      await waitFor(async () => expect((await conclusions()).value).toBe("Bo's words"));
      expect(screen.queryByText(/Changed by/)).toBeNull();
      await press(ACCEPT);
      expect(sent.map((s) => s.basis)).toEqual(["", "B1"]);
    });

    it("the sign-offs, the figures, their basis and the registered findings", async () => {
      const { sent, post } = await signed();
      drawSigning(post, [], { unread: true });
      await summary();
      await press(ACCEPT);
      cleanup();
      const figures = server.get.recalculation!;
      server.get.recalculation = down;
      drawSigning(post);
      await screen.findByText(/Could not load the results\./);
      await press(ACCEPT);
      cleanup();
      server.get.recalculation = figures;
      server.get["review-basis"] = down;
      drawSigning(post);
      await summary();
      await press(ACCEPT);
      cleanup();
      server.get["review-basis"] = () => ({ basis: "B1" });
      render(
        <SignOffContext.Provider value={context([], { post })}>
          <FindingsPage engagement={{ ...engagementConfig, engagementId: "ENG-1" }} findings={[]} findingsUnread userId="u1" canWrite onError={() => false} />
        </SignOffContext.Provider>
      );
      await summary();
      await press(ACCEPT);
      expect(sent.map((s) => s.basis)).toEqual(["", "", "", ""]);
    });

    it("the review trail, when it could not be read again", async () => {
      const { sent, post } = await signed();
      const good = server.get["review-trail"]!;
      drawSigning(post);
      await summary();
      await trailRow();
      server.get["review-trail"] = down;
      await press(ACCEPT); // signs, and the trail is read again: that read fails
      server.get["review-trail"] = good;
      await press(ACCEPT); // refused, and the trail is read again
      await press(ACCEPT);
      expect(sent.map((s) => s.basis)).toEqual(["B1", "", "B1"]);
    });
  });

  it.each([
    ["1,234", "1234", "1,235", "1235"],
    [" \u22121,234.5 ", "-1234.5", "-1,234", "-1234"],
  ])("B3: %s (kept as %s) with a lost answer, then %s, is not a conflict with oneself", async (first, kept, then, last) => {
    const clean = (value: string) => value.trim().replace("\u2212", "-").replaceAll(",", "");
    const number = (value: string, version: number) => ({ ...field(value, version), field: "corrected_location" });
    const stored = { value: "", version: 0, lose: true };
    server.put = (_, body) => {
      if (clean(body.value) !== stored.value) {
        if (body.base_version !== stored.version) throw new ApiError(409, "field_changed", { detail: "field_changed", current: number(stored.value, stored.version) }, null);
        stored.value = clean(body.value);
        stored.version += 1;
      }
      if (stored.lose) {
        stored.lose = false;
        throw new TypeError("Failed to fetch");
      }
      return number(stored.value, stored.version);
    };
    draw();
    await summary();
    const input = screen.getByRole("textbox", { name: "Corrected misstatement, location-based" });
    await waitFor(() => expect((input as HTMLInputElement).readOnly).toBe(false));
    fireEvent.change(input, { target: { value: first } });
    await act(async () => void fireEvent.blur(input));
    expect(stored.value).toBe(kept);
    fireEvent.change(input, { target: { value: then } });
    await act(async () => void fireEvent.blur(input));
    expect(screen.queryByText(/Changed by/)).toBeNull();
    expect(stored.value).toBe(last);
  });

  it("B3: a comma in a text is a change like any other", async () => {
    const stored = keeping("", 0);
    draw();
    stored.lose = true;
    const input = await typeIn("Yes, all");
    await act(async () => void fireEvent.blur(input));
    stored.value = "Yes all"; // someone else took the comma out before the answer was known to be lost
    await typeIn("Yes, all of it");
    await act(async () => void fireEvent.blur(input));
    expect(await screen.findByText(/Changed by/)).toBeTruthy();
  });

  it.each(["Use theirs", "Keep mine"])("B4: %s in an open conflict goes by what the other person saved last", async (choice) => {
    const stored = keeping("Old", 1);
    const page = draw();
    await waitFor(async () => expect((await conclusions()).value).toBe("Old"));
    Object.assign(stored, { value: "Bo, first", version: 2 });
    const input = await typeIn("Mine");
    await act(async () => void fireEvent.blur(input));
    expect(await screen.findByText("Bo, first")).toBeTruthy();
    // Bo saves again; the page is left and opened again with the conflict still open.
    Object.assign(stored, { value: "Bo, second", version: 3 });
    page.unmount();
    draw();
    expect(await screen.findByText("Bo, second")).toBeTruthy();
    expect(screen.queryByText("Bo, first")).toBeNull();
    server.puts = [];
    await act(async () => void fireEvent.click(screen.getByRole("button", { name: choice })));
    expect((await conclusions()).value).toBe(choice === "Use theirs" ? "Bo, second" : "Mine");
    expect(server.puts).toEqual(choice === "Use theirs" ? [] : [{ field: "conclusions", value: "Mine", base_version: 3 }]);
    expect(stored.value).toBe(choice === "Use theirs" ? "Bo, second" : "Mine");
  });

  it("B4: an open conflict takes a later save named by a refused sign-off, and never an older one", () => {
    const scope = "u1|ENG-9";
    const of = (value: string, version: number) => field(value, version, "Bo") as FindingsField;
    const Show = () => <>{JSON.stringify(useField(scope, "conclusions"))}</>;
    const { container } = render(<Show />);
    const now = () => JSON.parse(container.textContent!) as { saved: FindingsField; draft?: { theirs: FindingsField } };
    act(() => loaded(scope, [of("one", 1)]));
    act(() => changedSinceShown(scope, ["conclusions"], [of("two", 2)]));
    act(() => changedSinceShown(scope, ["conclusions"], [of("three", 3)]));
    expect(now().draft!.theirs.value).toBe("three");
    act(() => changedSinceShown(scope, ["conclusions"], [of("two", 2)]));
    expect([now().draft!.theirs.value, now().saved.value]).toEqual(["three", "three"]);
  });

  describe("B5: a sign-off whose answer was lost", () => {
    const WRONG = /The sign-off wasn't saved/;
    const own = { target_type: "page", target_key: "findings_and_conclusions" } as const;

    /** The app's part: the states are read again on refresh. */
    function App({ post, read }: { post: SignOffContextValue["post"]; read: () => SignoffState[] }) {
      const [states, setStates] = useState<SignoffState[]>([]);
      return (
        <SignOffContext.Provider value={context(states, { post, refresh: () => setStates(read()) })}>
          <FindingsPage engagement={{ ...engagementConfig, engagementId: "ENG-1" }} findings={[]} userId="u1" canWrite onError={() => false} />
        </SignOffContext.Provider>
      );
    }
    const state = (): SignoffState => ({ ...accepted("x"), ...own });

    it.each([[ACCEPT, true], [ACCEPT, false], [REVIEW, true], [REVIEW, false]] as const)("%s, saved: %s", async (button, saved) => {
      let kept = false;
      render(
        <App
          post={async () => {
            kept = saved;
            if (saved && button === ACCEPT) {
              server.get["review-trail"] = () => ({ items: emptyTrail.map((p) => (p.page === own.target_key ? { ...p, accepted: [person("Sam Lee")] } : p)) });
            }
            throw new TypeError("Failed to fetch");
          }}
          read={() => (kept && button === REVIEW ? [state()] : [])}
        />
      );
      await summary();
      await press(button);
      const row = await trailRow();
      if (saved) {
        await waitFor(() => expect(row.textContent).toMatch(/Sam Lee · |Reviewed by SL/));
        expect(row.textContent).not.toMatch(WRONG);
      } else {
        expect(row.textContent).toMatch(WRONG);
      }
    });
  });

  it("ties a field's problem to its box and lets the text set its own direction", async () => {
    server.put = () => {
      throw new Error("down");
    };
    draw();
    const input = await typeIn("x");
    expect(input.getAttribute("dir")).toBe("auto");
    expect(input.getAttribute("aria-invalid")).toBeNull();
    await act(async () => void fireEvent.blur(input));
    await screen.findByText(/Not saved: down/);
    expect(input.getAttribute("aria-invalid")).toBe("true");
    expect(document.getElementById(input.getAttribute("aria-describedby")!)?.textContent).toContain("Not saved: down");
  });
});
