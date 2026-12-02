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

const region = () => document.querySelector(".s1-toast-region");

afterEach(() => vi.useRealTimers());

describe("the shared Toast", () => {
  it("keeps an empty polite live region in the page before any toast, with no status role", () => {
    render(<Screen />);
    expect(region()).toBeInTheDocument();
    expect(region()).toHaveAttribute("aria-live", "polite");
    expect(region()).toHaveAttribute("aria-atomic", "true");
    expect(region()).not.toHaveAttribute("role");
    expect(region()).toBeEmptyDOMElement();
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("puts the line into that region, then takes it away by itself", () => {
    vi.useFakeTimers();
    render(<Screen />);
    const before = region();
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(region()).toBe(before);
    expect(region()).toHaveTextContent("Status changed.");
    act(() => vi.advanceTimersByTime(TOAST_MS));
    expect(region()).toBeEmptyDOMElement();
  });

  it("starts the time again when the same line shows again", () => {
    vi.useFakeTimers();
    render(<Screen />);
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    act(() => vi.advanceTimersByTime(TOAST_MS - 400));
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    act(() => vi.advanceTimersByTime(TOAST_MS - 400));
    expect(region()).toHaveTextContent("Status changed.");
    act(() => vi.advanceTimersByTime(400));
    expect(region()).toBeEmptyDOMElement();
  });
});
