/* @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

import { ExtractionReview } from "../components/ExtractionReview";
import { engagementConfig } from "../fixtures/engagementConfig";
import { manufacturerValues } from "../fixtures/extraction/manufacturerValues";

const KEY = (user: string) => `s1.review.panes.${user}`;

function renderReview(login: string | null = "mosei", onBack = vi.fn()) {
  return render(
    <ExtractionReview
      engagement={{ ...engagementConfig, signedInLogin: login ?? undefined }}
      values={manufacturerValues}
      onValuesChange={vi.fn()}
      initialDocumentId="DOC-PARTIAL"
      onSaveAsk={vi.fn()}
      onBack={onBack}
      drawnWhole={() => true}
      renderPage={() => <div>page</div>}
    />
  );
}
const grid = () => document.querySelector(".s1-xr-grid") as HTMLElement;

beforeEach(() => window.localStorage.clear());
afterEach(cleanup);

describe("document review: the list and the review panel fold to their edge", () => {
  it("opens with both panes shown, each with a button that hides it", () => {
    renderReview();
    expect(grid()).not.toHaveClass("s1-xr-grid--list-folded");
    expect(grid()).not.toHaveClass("s1-xr-grid--panel-folded");
    expect(screen.getByRole("button", { name: "Hide document list" })).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("button", { name: "Hide review panel" })).toHaveAttribute("aria-expanded", "true");
    expect(screen.queryByRole("button", { name: "Show document list" })).toBeNull();
  });

  it("folds the list with one click and brings it back with one, keeping the way back to the previous screen", () => {
    const onBack = vi.fn();
    renderReview("mosei", onBack);
    fireEvent.click(screen.getByRole("button", { name: "Hide document list" }));
    expect(grid()).toHaveClass("s1-xr-grid--list-folded");
    expect(grid()).not.toHaveClass("s1-xr-grid--panel-folded");
    // At the edge: the button that restores it, and Back (the Navigator's own link is folded away with the list).
    expect(screen.getByRole("button", { name: "Show document list" })).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(screen.getByRole("button", { name: /^Back to / }));
    expect(onBack).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "Show document list" }));
    expect(grid()).not.toHaveClass("s1-xr-grid--list-folded");
    expect(screen.getByRole("button", { name: "Hide document list" })).toBeInTheDocument();
  });

  it("folds and restores the review panel on its own, without losing the card that was open", () => {
    renderReview();
    const cards = document.querySelectorAll(".s1-xr-card").length;
    expect(cards).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: "Hide review panel" }));
    expect(grid()).toHaveClass("s1-xr-grid--panel-folded");
    expect(grid()).not.toHaveClass("s1-xr-grid--list-folded");
    // Folded, not unmounted: the cards are still there when it opens again.
    expect(document.querySelectorAll(".s1-xr-card")).toHaveLength(cards);
    fireEvent.click(screen.getByRole("button", { name: "Show review panel" }));
    expect(grid()).not.toHaveClass("s1-xr-grid--panel-folded");
  });

  it("moves focus to the button that undoes the fold or the restore", async () => {
    renderReview();
    const frame = () => new Promise((r) => window.requestAnimationFrame(() => r(null)));
    fireEvent.click(screen.getByRole("button", { name: "Hide document list" }));
    await frame();
    expect(screen.getByRole("button", { name: "Show document list" })).toHaveFocus();
    fireEvent.click(screen.getByRole("button", { name: "Show document list" }));
    await frame();
    expect(screen.getByRole("button", { name: "Hide document list" })).toHaveFocus();
  });

  it("can fold both at once", () => {
    renderReview();
    fireEvent.click(screen.getByRole("button", { name: "Hide document list" }));
    fireEvent.click(screen.getByRole("button", { name: "Hide review panel" }));
    expect(grid()).toHaveClass("s1-xr-grid--list-folded", "s1-xr-grid--panel-folded");
  });

  it("remembers the choice for the signed-in person, and opens with it next time", () => {
    const first = renderReview("mosei");
    fireEvent.click(screen.getByRole("button", { name: "Hide review panel" }));
    expect(JSON.parse(window.localStorage.getItem(KEY("mosei"))!)).toEqual({ list: false, panel: true });
    first.unmount();

    renderReview("mosei");
    expect(grid()).toHaveClass("s1-xr-grid--panel-folded");
    expect(screen.getByRole("button", { name: "Show review panel" })).toBeInTheDocument();
    cleanup();

    // Another person in the same browser has their own choice.
    renderReview("riqbal");
    expect(grid()).not.toHaveClass("s1-xr-grid--panel-folded");
    expect(window.localStorage.getItem(KEY("riqbal"))).toBeNull();
  });

  it("remembers that a folded pane was shown again", () => {
    window.localStorage.setItem(KEY("mosei"), JSON.stringify({ list: true, panel: true }));
    const view = renderReview("mosei");
    fireEvent.click(screen.getByRole("button", { name: "Show document list" }));
    expect(JSON.parse(window.localStorage.getItem(KEY("mosei"))!)).toEqual({ list: false, panel: true });
    view.unmount();
    renderReview("mosei");
    expect(grid()).not.toHaveClass("s1-xr-grid--list-folded");
    expect(grid()).toHaveClass("s1-xr-grid--panel-folded");
  });

  it("opens both panes when storage is blocked or holds something unreadable, and still folds for this visit", () => {
    window.localStorage.setItem(KEY("mosei"), "{not json");
    renderReview("mosei");
    expect(grid()).not.toHaveClass("s1-xr-grid--list-folded");
    const set = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    fireEvent.click(screen.getByRole("button", { name: "Hide document list" }));
    expect(grid()).toHaveClass("s1-xr-grid--list-folded");
    set.mockRestore();
  });

  it("keeps one choice for a person with no login", () => {
    renderReview(null);
    fireEvent.click(screen.getByRole("button", { name: "Hide document list" }));
    expect(window.localStorage.getItem(KEY("anonymous"))).not.toBeNull();
  });
});

describe("document review: no filler under the document's name or the counts", () => {
  it("says nothing under the file name for a drawn page, and says the state counts once", () => {
    renderReview();
    expect(document.body.textContent).not.toContain("The uploaded document");
    // One row of counts carries the colours; there is no second row of the same five names.
    expect(document.querySelectorAll(".s1-xr-key__keys")).toHaveLength(0);
    expect(document.querySelectorAll(".s1-xr-filter .s1-dd-key")).toHaveLength(5);
  });
});
