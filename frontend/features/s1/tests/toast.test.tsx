/* @vitest-environment jsdom */
import { afterEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";

import { TOAST_MS, useToast } from "../components/Toast";

function Screen() {
  const { show, toast } = useToast();
  return (
    <>
      <button type="button" onClick={() => show("Status changed.")}>
        Close
      </button>
      {toast}
    </>
  );
}

afterEach(() => vi.useRealTimers());

describe("the shared Toast", () => {
  it("is nothing until a line shows, then a polite live region", () => {
    render(<Screen />);
    expect(screen.queryByRole("status")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.getByRole("status")).toHaveAttribute("aria-live", "polite");
  });

  it("shows the line, then takes it away by itself", () => {
    vi.useFakeTimers();
    render(<Screen />);
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.getByRole("status")).toHaveTextContent("Status changed.");
    act(() => vi.advanceTimersByTime(TOAST_MS));
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("starts the time again when the same line shows again", () => {
    vi.useFakeTimers();
    render(<Screen />);
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    act(() => vi.advanceTimersByTime(TOAST_MS - 400));
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    act(() => vi.advanceTimersByTime(TOAST_MS - 400));
    expect(screen.getByRole("status")).toHaveTextContent("Status changed.");
    act(() => vi.advanceTimersByTime(400));
    expect(screen.queryByRole("status")).toBeNull();
  });
});
