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
import { said } from "./said";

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
  it("offers Accept, with Review beside it and off until the document is accepted", async () => {
    const { ctx, onChanged } = draw(null);
    const review = screen.getByRole("button", { name: "Review GHG workbook.xlsx: sign off as reviewer" });
    expect(review).toBeDisabled();
    fireEvent.click(review);
    expect(ctx.post).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Accept GHG workbook.xlsx" }));
    expect(ctx.post).toHaveBeenCalledWith({ type: "summary_document", key: "d1" }, "sign", "preparer");
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(ctx.refresh).toHaveBeenCalled();
    expect(ctx.onState).not.toHaveBeenCalled(); // an Accept is not a sign-off
  });

  it("shows the stamp, Undo accept and the reviewer's Review once accepted", async () => {
    const { ctx } = draw(STAMP);
    expect(screen.getByText(said(/^Accepted by TH · /))).toBeInTheDocument();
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
    expect(css).toMatch(/\.s1-et-doc--checked \{ grid-template-columns: minmax\(12rem, 1fr\) auto /);
    expect(css).toMatch(/\.s1-et-doc__accept \{[^}]*flex-wrap: wrap/);
    // A sign-off's pill is as wide as its words: never squeezed into an oval.
    expect(css).toMatch(/\.s1-et-doc__accept > \.s1-signoff \.s1-state \{ flex: none; width: max-content;/);
  });
});

describe("PRO-62: why a document's sign-off needs review again, in plain words", () => {
  it.each([
    [["reading", "accept"], "The document was read again."],
    [["accept"], "Its Accept no longer stands."],
  ] as const)("%j", (parts, words) => {
    const signature = { name: "Ana Reyes", initials: "AR", user_id: "a", at: "2026-12-28T10:00:00Z", mine: false, stale: true, stale_reason: "the document, its Accept", stale_parts: [...parts] };
    const state: SignoffState = { target_type: "summary_document", target_key: "d1", role: "reviewer", signed: true, by: signature, at: signature.at, stale: true, stale_reason: signature.stale_reason, stale_parts: [...parts], signatures: [signature] };
    draw(STAMP, { states: new Map([["summary_document|d1", state]]) });
    expect(screen.getByText("Needs review again")).toHaveAttribute("title", words);
  });
});

describe("PRO-163: Accept and Review side by side, several reviewers", () => {
  const sig = (name: string, initials: string, mine: boolean, stale = false) => ({
    name, initials, user_id: initials, at: "2026-12-28T10:00:00Z", mine, stale, stale_reason: stale ? "its Accept" : null, stale_parts: stale ? (["accept"] as const).slice() : [],
  });
  const states = (...signatures: ReturnType<typeof sig>[]) => {
    const last = signatures[signatures.length - 1];
    const state: SignoffState = { target_type: "summary_document", target_key: "d1", role: "reviewer", signed: true, by: last, at: last.at, stale: last.stale, stale_reason: last.stale_reason, stale_parts: last.stale_parts, signatures };
    return new Map([["summary_document|d1", state]]);
  };
  const review = () => screen.getByRole("button", { name: "Review GHG workbook.xlsx: sign off as reviewer" });
  const pair = () => [...document.querySelector(".s1-signoff__pair")!.children].map((c) => c.textContent);

  it("lists each reviewer with initials and time, and stays beside Undo accept", () => {
    draw(STAMP, { states: states(sig("Ana Reyes", "AR", false)) });
    expect(pair()).toEqual(["Undo accept", "Review"]);
    expect(review()).toBeEnabled();
    cleanup();
    draw(STAMP, { states: states(sig("Ana Reyes", "AR", false), sig("Taylor Hall", "TH", true)) });
    expect(screen.getByText(/^Reviewed by AR/)).toBeInTheDocument();
    expect(screen.getByText(/^Reviewed by TH/)).toBeInTheDocument();
    expect(review()).toBeDisabled(); // already reviewed by this person
  });

  it("goes off after Undo accept and says once that the reviews need doing again", () => {
    draw(null, { states: states(sig("Ana Reyes", "AR", false, true), sig("Taylor Hall", "TH", true, true)) });
    expect(pair()).toEqual(["Accept", "Review"]);
    expect(review()).toBeDisabled();
    expect(screen.getAllByText("Needs review again")).toHaveLength(1);
    expect(screen.queryByRole("button", { name: /Sign .* off again/ })).toBeNull();
  });

  it("signs a stale review again from the same Review button", async () => {
    const { ctx } = draw(STAMP, { states: states(sig("Taylor Hall", "TH", true, true)) });
    expect(screen.getAllByText("Needs review again")).toHaveLength(1);
    fireEvent.click(review());
    await waitFor(() => expect(ctx.onState).toHaveBeenCalled());
    expect(vi.mocked(ctx.post).mock.calls.map((c) => c[1])).toEqual(["sign"]); // one step: a failure keeps the review
  });
});
