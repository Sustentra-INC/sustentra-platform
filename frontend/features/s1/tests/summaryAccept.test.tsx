/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "../../../lib/api";
import type { TreeDocRow } from "../api/evidenceTree";
import type { SignoffState } from "../api/signoffs";
import { SignOffContext, type SignOffContextValue } from "../components/SignOff";
import { SummaryAccept } from "../components/SummaryAccept";

afterEach(cleanup);

const doc = (accepted: TreeDocRow["accepted_by_preparer"]) => ({ document_id: "d1", file_name: "GHG workbook.xlsx", accepted_by_preparer: accepted }) as TreeDocRow;
const STAMP = { by: "Taylor Hall", initials: "TH", at: "2026-12-28T10:00:00" };

function draw(accepted: TreeDocRow["accepted_by_preparer"], over: Partial<SignOffContextValue> = {}, canWrite = true) {
  const onChanged = vi.fn();
  const ctx: SignOffContextValue = {
    states: new Map<string, SignoffState>(), readOnly: null, post: vi.fn().mockResolvedValue({}), onState: vi.fn(), refresh: vi.fn(),
    onArchived: vi.fn(), onEngagementGone: vi.fn(), onForbidden: vi.fn(), ...over,
  };
  render(
    <SignOffContext.Provider value={ctx}>
      <SummaryAccept doc={doc(accepted)} canWrite={canWrite} onChanged={onChanged} />
    </SignOffContext.Provider>
  );
  return { ctx, onChanged };
}

describe("PRO-62: Accept and sign-off on a summary document", () => {
  it("offers Accept, and no sign-off before it", async () => {
    const { ctx, onChanged } = draw(null);
    expect(screen.queryByRole("button", { name: /^Review / })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Accept GHG workbook.xlsx" }));
    expect(ctx.post).toHaveBeenCalledWith({ type: "summary_document", key: "d1" }, "sign", "preparer");
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(ctx.refresh).toHaveBeenCalled();
    expect(ctx.onState).not.toHaveBeenCalled(); // an Accept is not a sign-off
  });

  it("shows the stamp, Undo accept and the reviewer's Review once accepted", async () => {
    const { ctx } = draw(STAMP);
    expect(screen.getByText(/^Accepted by TH · /)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Review GHG workbook.xlsx: sign off as reviewer" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Undo accept on GHG workbook.xlsx" }));
    expect(ctx.post).toHaveBeenCalledWith({ type: "summary_document", key: "d1" }, "cancel", "preparer");
    await waitFor(() => expect(screen.getByRole("button", { name: "Undo accept on GHG workbook.xlsx" })).toBeEnabled());
  });

  it("offers nothing to press on a read-only page, and says why a refused Accept was not saved", async () => {
    draw(STAMP, { readOnly: "archived" });
    expect(screen.queryByRole("button", { name: /accept/i })).toBeNull();
    cleanup();
    const gone = new ApiError(404, "document_not_found", { detail: "document_not_found" }, null);
    draw(null, { post: vi.fn().mockRejectedValue(gone) });
    fireEvent.click(screen.getByRole("button", { name: "Accept GHG workbook.xlsx" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("This document is no longer in Summary documents and workbook.");
  });

  it("keeps the name readable and lets the controls wrap rather than cut", () => {
    const css = readFileSync(join(__dirname, "../styles/s1-workpaper.css"), "utf8");
    expect(css).toMatch(/\.s1-et-doc--checked \{ grid-template-columns: minmax\(12rem, 1fr\) minmax\(0, auto\) /);
    expect(css).toMatch(/\.s1-et-doc__accept \{[^}]*flex-wrap: wrap/);
  });
});

describe("PRO-62: why a document's sign-off needs review again, in plain words", () => {
  it.each([
    [["reading", "accept"], "The document was read again."],
    [["accept"], "Its Accept was undone."],
  ] as const)("%j", (parts, words) => {
    const signature = { name: "Ana Reyes", initials: "AR", user_id: "a", at: "2026-12-28T10:00:00Z", mine: false, stale: true, stale_reason: "the document, its Accept", stale_parts: [...parts] };
    const state: SignoffState = { target_type: "summary_document", target_key: "d1", role: "reviewer", signed: true, by: signature, at: signature.at, stale: true, stale_reason: signature.stale_reason, stale_parts: [...parts], signatures: [signature] };
    draw(STAMP, { states: new Map([["summary_document|d1", state]]) });
    expect(screen.getByText("Needs review again")).toHaveAttribute("title", words);
  });
});
