/* @vitest-environment jsdom */
import { describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { render, screen } from "@testing-library/react";

import { SetupScreen } from "../components/SetupScreen";
import { engagementConfig } from "../fixtures/engagementConfig";

// What turning the Setup flag off does: the card goes, the rest of the page stays.
vi.mock("../constants/features", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../constants/features")>()),
  SHOW_SETUP_DATA_POINTS: false,
}));

describe("Engagement setup with the In-scope data points flag off", () => {
  it("hides that card and nothing else", () => {
    render(<SetupScreen engagement={engagementConfig} onChange={vi.fn()} inScopeFields={[]} onInScopeChange={vi.fn()} />);
    expect(screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent)).toEqual([
      "Engagement details",
      "Client contacts1",
      "Engagement team4",
    ]);
    expect(screen.queryByRole("switch")).toBeNull();
  });
});
