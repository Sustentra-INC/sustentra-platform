/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { ActionMenu } from "../components/ActionMenu";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

/* A row's menu is taller than the room above or below its button on a short window. */
it("stays inside a 720 px window when it fits neither under nor over its button", async () => {
  Object.defineProperty(window, "innerHeight", { value: 720, configurable: true });
  vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockReturnValue(430);
  vi.spyOn(Element.prototype, "getBoundingClientRect").mockReturnValue({ top: 370, bottom: 404, left: 1150, right: 1190, width: 40, height: 34, x: 1150, y: 370, toJSON: () => ({}) });
  render(<ActionMenu label="Actions for a" entries={[{ label: "History", action: () => undefined }]} isOpen onOpenChange={() => undefined} />);
  await act(() => new Promise<void>((done) => window.requestAnimationFrame(() => done()))); // measured again, at its size
  const top = parseFloat(screen.getByRole("menu").style.top);
  expect(top).toBeGreaterThanOrEqual(8);
  expect(top + 430).toBeLessThanOrEqual(712);
});
