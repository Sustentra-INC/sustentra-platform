// @vitest-environment jsdom
import { act, fireEvent, render, renderHook, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { VerificationPage } from "../components/VerificationPage";
import { verificationLines } from "../fixtures/verification/resultsDataset";
import { useVerificationStore } from "../verification/verificationStore";
import { S1WorkpaperApp } from "../pages/S1WorkpaperApp";
import { parseViewFromSearch, useViewHistory, viewLabel, viewToSearch } from "../utils/viewHistory";

/** jsdom has no usable back stack here, so keep our own and replay popstate. */
function installHistory() {
  const proto = Object.getPrototypeOf(window.history);
  const realReplace = proto.replaceState;
  const realPush = proto.pushState;
  const stack: { state: unknown; url: string }[] = [{ state: null, url: window.location.href }];
  let at = 0;
  window.history.pushState = (state: unknown, _t: string, url?: string | URL | null) => {
    stack.splice(at + 1);
    stack.push({ state, url: String(url) });
    at += 1;
    realPush.call(window.history, state, "", url);
  };
  window.history.replaceState = (state: unknown, _t: string, url?: string | URL | null) => {
    stack[at] = { state, url: String(url ?? stack[at].url) };
    realReplace.call(window.history, state, "", url);
  };
  window.history.back = () => {
    if (at === 0) return;
    at -= 1;
    realReplace.call(window.history, stack[at].state, "", stack[at].url);
    window.dispatchEvent(new PopStateEvent("popstate", { state: stack[at].state }));
  };
  /** Fire popstate for the entry at `index`, as the browser does when the user steps to it. */
  const popTo = (index: number) => {
    at = index;
    realReplace.call(window.history, stack[at].state, "", stack[at].url);
    window.dispatchEvent(new PopStateEvent("popstate", { state: stack[at].state }));
  };
  return { stack, popTo };
}

describe("workpaper browser history", () => {
  beforeEach(() => {
    window.history.replaceState(null, "", "/");
  });

  describe("Back to a Dashboard that is still loading (flag 280)", () => {
    const realScrollTo = window.scrollTo;
    let height = 2000;
    const scroll = vi.fn();
    /** The Dashboard as drawn: one card, busy while its reads have not answered. */
    const draw = (busy: boolean) => {
      document.body.innerHTML = `<div class="s1-dash"><div aria-busy="${busy}"></div></div>`;
    };
    const scrolledTo = (y: number) => {
      Object.assign(window, { scrollY: y });
      fireEvent.scroll(window);
    };
    const wait = () => act(() => vi.advanceTimersByTime(300));

    beforeEach(() => {
      vi.useFakeTimers();
      height = 2000;
      scroll.mockReset();
      window.scrollTo = scroll as typeof window.scrollTo;
      Object.defineProperty(document.documentElement, "scrollHeight", { configurable: true, get: () => height });
      Object.assign(window, { innerHeight: 800, scrollY: 0 });
      draw(false);
    });
    afterEach(() => {
      vi.useRealTimers();
      delete (document.documentElement as { scrollHeight?: number }).scrollHeight;
      Object.assign(window, { scrollY: 0, innerHeight: 768, scrollTo: realScrollTo });
      document.body.innerHTML = "";
    });

    const open = () => {
      const h = installHistory();
      const hook = renderHook(() => useViewHistory("E1"));
      return { h, ...hook, go: (name: "evidence") => act(() => hook.result.current.navigate({ name })) };
    };
    /** Dashboard left at 520, then Back to it while it loads again. */
    const leftAt520 = () => {
      const page = open();
      scrolledTo(520);
      page.go("evidence");
      document.body.innerHTML = "";
      scroll.mockClear();
      act(() => page.h.popTo(0));
      scrolledTo(0);
      return page;
    };
    const places = () => scroll.mock.calls.map(([to]) => to.top);

    it("waits for every card before it returns, tall enough or not", () => {
      const page = leftAt520();
      draw(true);
      wait();
      expect(places()).toEqual([]);
      draw(false);
      wait();
      expect(places()).toEqual([520]);
      page.unmount();
    });

    it("leaves a reviewer who has scrolled meanwhile where they are", () => {
      const page = leftAt520();
      draw(true);
      fireEvent.wheel(window);
      draw(false);
      wait();
      expect(places()).toEqual([]);
      page.unmount();
    });

    it("keeps the place it was last seen at, also when left by Forward", () => {
      const page = leftAt520();
      draw(false);
      wait();
      scrolledTo(100);
      act(() => page.h.popTo(1)); // Forward, off the Dashboard
      document.body.innerHTML = "";
      scroll.mockClear();
      act(() => page.h.popTo(0));
      draw(false);
      wait();
      expect(places()).toEqual([100]);
      page.unmount();
    });

    it("has no place for a new Dashboard that takes an old one's spot in the history", () => {
      const page = open();
      page.go("evidence");
      act(() => page.result.current.navigate({ name: "dashboard" }));
      scrolledTo(520);
      page.go("evidence");
      act(() => page.h.popTo(0));
      act(() => page.h.popTo(1));
      act(() => page.result.current.navigate({ name: "schedule", lineKey: "a" }));
      act(() => page.result.current.navigate({ name: "setup" }));
      scroll.mockClear();
      act(() => page.h.popTo(2));
      wait();
      expect(places()).toEqual([]);
      page.unmount();
    });
  });

  it("steps back through evidence, schedule and review", () => {
    const h = installHistory();
    const { result } = renderHook(() => useViewHistory("E1"));
    expect(result.current.view.name).toBe("dashboard");
    expect(h.stack).toHaveLength(1); // first view replaces, never pushes

    act(() => result.current.navigate({ name: "evidence" }));
    act(() => result.current.navigate({ name: "schedule", lineKey: "scope1" }));
    act(() => result.current.navigate({ name: "extraction", documentId: "DOC-1", mode: "snippet" }));
    expect(h.stack).toHaveLength(4);
    expect(window.location.search).toBe("?view=review&e=E1&doc=DOC-1");

    for (const [i, name] of [[2, "schedule"], [1, "evidence"], [0, "dashboard"]] as const) {
      act(() => h.popTo(i));
      expect(result.current.view.name).toBe(name);
    }
    expect(h.stack).toHaveLength(4); // popstate never pushes
  });

  it("does not push a duplicate entry for the same view", () => {
    const h = installHistory();
    const { result } = renderHook(() => useViewHistory("E1"));
    act(() => result.current.navigate({ name: "evidence" }));
    act(() => result.current.navigate({ name: "evidence" }));
    expect(h.stack).toHaveLength(2);
  });

  it("the back link returns to the screen the user came from, and says so", () => {
    installHistory();
    const { result } = renderHook(() => useViewHistory("E1"));
    act(() => result.current.navigate({ name: "evidence" }));
    act(() => result.current.navigate({ name: "schedule", lineKey: "scope1" }));
    act(() => result.current.navigate({ name: "extraction", documentId: "DOC-1" }));
    expect(viewLabel(result.current.previous!)).toBe("data point review");
    act(() => result.current.back({ name: "evidence" }));
    expect(result.current.view).toEqual({ name: "schedule", lineKey: "scope1" });
    expect(viewLabel(result.current.previous!)).toBe("supporting documents");
  });

  it("the label follows the previous view: a review opened from the dashboard says dashboard", () => {
    installHistory();
    const { result } = renderHook(() => useViewHistory("E1"));
    act(() => result.current.navigate({ name: "extraction", documentId: "DOC-1" }));
    expect(viewLabel(result.current.previous!)).toBe("dashboard");
    act(() => result.current.back({ name: "evidence" }));
    expect(result.current.view.name).toBe("dashboard");
  });

  it("with no earlier screen of ours there is no previous, and back uses the fallback", () => {
    installHistory();
    window.history.replaceState(null, "", "/?view=review&doc=DOC-9");
    const { result } = renderHook(() => useViewHistory("E1"));
    expect(result.current.view.name).toBe("extraction");
    expect(result.current.previous).toBeNull();
    act(() => result.current.back({ name: "evidence" }));
    expect(result.current.view.name).toBe("evidence");
  });

  it("a reload with ?view=evidence opens Evidence", () => {
    window.history.replaceState(null, "", "/?view=evidence");
    const { result } = renderHook(() => useViewHistory("E1"));
    expect(result.current.view).toEqual({ name: "evidence" });
  });

  it("an engagement switch then Back never shows the old engagement's screen", () => {
    const h = installHistory();
    const { result, rerender } = renderHook(({ id }) => useViewHistory(id), { initialProps: { id: "E1" } });
    act(() => result.current.navigate({ name: "evidence" }));
    act(() => result.current.navigate({ name: "schedule", lineKey: "scope1" }));

    rerender({ id: "E2" }); // the user switches engagement; the screen stays
    expect(result.current.view.name).toBe("schedule");
    expect(window.location.search).toContain("e=E2");
    expect(result.current.previous).toBeNull(); // no back target of ours

    // The browser's Back lands on E1's evidence entry: it is replaced by E2's dashboard.
    act(() => h.popTo(1));
    expect(result.current.view).toEqual({ name: "dashboard" });
    expect(window.location.search).toBe("?view=dashboard&e=E2");
    // Forward to the entry the user switched on: it was stamped E2, so it is fine to show.
    act(() => h.popTo(2));
    expect(result.current.view.name).toBe("schedule");
  });

  it("a URL for an engagement the user can't open resets to the dashboard", () => {
    window.history.replaceState(null, "", "/?view=schedule&e=OTHER&line=scope1");
    const { result } = renderHook(() => useViewHistory("E1"));
    expect(result.current.requestedEngagement).toBe("OTHER");
    expect(result.current.view).toEqual({ name: "dashboard" });
    expect(window.location.search).toBe("?view=dashboard&e=E1");
  });

  it("a URL for the open engagement keeps its screen", () => {
    window.history.replaceState(null, "", "/?view=evidence&e=E1");
    const { result } = renderHook(() => useViewHistory("E1"));
    expect(result.current.view).toEqual({ name: "evidence" });
  });

  it("round-trips the URL of schedule and review views", () => {
    for (const view of [
      { name: "schedule", lineKey: "a b" } as const,
      { name: "extraction", documentId: "D", mode: "snippet", valueId: "V" } as const,
    ]) {
      expect(parseViewFromSearch(viewToSearch(view, "E1"))).toEqual(view);
    }
    expect(parseViewFromSearch("?view=nonsense")).toBeNull();
  });

  it("opens Verification from ?view=verification, as from ?view=results", () => {
    expect(parseViewFromSearch("?view=verification&e=E1")).toEqual({ name: "results" });
    expect(parseViewFromSearch("?view=verification&line=L1")).toEqual({ name: "results", lineKey: "L1" });
    expect(parseViewFromSearch("?view=results")).toEqual({ name: "results" });
  });
});

describe("a new screen starts at its top", () => {
  beforeEach(() => {
    window.history.replaceState(null, "", "/");
  });
  const spy = () => vi.spyOn(window, "scrollTo").mockImplementation(() => {});

  it("scrolls to the top on a push that changes the screen, after the entry being left is stored", () => {
    const h = installHistory();
    const scroll = spy();
    const { result } = renderHook(() => useViewHistory("E1"));
    expect(scroll).not.toHaveBeenCalled();
    const push = vi.spyOn(window.history, "pushState");
    act(() => result.current.navigate({ name: "setup" }));
    expect(scroll).toHaveBeenCalledTimes(1);
    expect(scroll).toHaveBeenCalledWith({ top: 0, left: 0, behavior: "instant" });
    // Scrolling first would store the top as the place to come Back to.
    expect(push.mock.invocationCallOrder[0]).toBeLessThan(scroll.mock.invocationCallOrder[0]);
    expect(h.stack).toHaveLength(2);
    scroll.mockRestore();
  });

  it("leaves Back and Forward to the browser", () => {
    const h = installHistory();
    const scroll = spy();
    const { result } = renderHook(() => useViewHistory("E1"));
    act(() => result.current.navigate({ name: "setup" }));
    scroll.mockClear();
    act(() => result.current.back({ name: "dashboard" }));
    expect(result.current.view.name).toBe("dashboard");
    act(() => h.popTo(1));
    expect(result.current.view.name).toBe("setup");
    expect(scroll).not.toHaveBeenCalled();
    scroll.mockRestore();
  });

  it("stays put inside a screen: a document panel opening and closing, a line or a box on Verification", () => {
    installHistory();
    const scroll = spy();
    const { result } = renderHook(() => useViewHistory("E1"));
    act(() => result.current.navigate({ name: "results" }));
    scroll.mockClear();
    act(() => result.current.navigate({ name: "results", lineKey: "L" }));
    act(() => result.current.navigate({ name: "extraction", documentId: "D" }));
    act(() => result.current.navigate({ name: "extraction", documentId: "D2" }));
    act(() => result.current.navigate({ name: "results", lineKey: "L" }));
    expect(scroll).not.toHaveBeenCalled();
    // From the panel on to another screen is a new screen.
    act(() => result.current.navigate({ name: "extraction", documentId: "D" }));
    act(() => result.current.navigate({ name: "methodology" }));
    expect(scroll).toHaveBeenCalledTimes(1);
    scroll.mockRestore();
  });

  it("a box link goes to the top first, then the box scrolls into view", () => {
    installHistory();
    const order: string[] = [];
    const scroll = vi.spyOn(window, "scrollTo").mockImplementation(() => void order.push("top"));
    const before = Element.prototype.scrollIntoView;
    Element.prototype.scrollIntoView = function (this: Element) {
      order.push(this.getAttribute("data-box") === "biogenic" ? "box" : "other");
    };
    function Page() {
      const history = useViewHistory("E1");
      const store = useVerificationStore();
      const view = history.view;
      return view.name === "results" ? (
        <VerificationPage engagementId="E1" lines={verificationLines} tree={null} calcLines={[]} tolerancePct={5} store={store} focusBox={view.box} />
      ) : (
        <button type="button" onClick={() => history.navigate({ name: "results", box: "biogenic" })}>
          Biogenic
        </button>
      );
    }
    render(<Page />);
    fireEvent.click(screen.getByRole("button", { name: "Biogenic" }));
    expect(order).toEqual(["top", "box"]);
    Element.prototype.scrollIntoView = before;
    scroll.mockRestore();
  });
});

describe("a reload that names a document the engagement doesn't have", () => {
  it("opens Evidence with a plain notice", async () => {
    vi.stubEnv("NEXT_PUBLIC_S1_DATA_MODE", "fixture");
    window.localStorage.setItem("sustentra-demo-signedin", "1");
    window.history.replaceState(null, "", "/?view=review&doc=NO-SUCH-DOC");
    render(<S1WorkpaperApp />);
    expect(await screen.findByText("That document is no longer in this engagement.")).toBeTruthy();
    expect(window.location.search).toContain("view=evidence");
    vi.unstubAllEnvs();
  });
});
