"use client";

import { ChevronRight } from "lucide-react";
import { Component, useId, useState, type ReactNode } from "react";

/** A part that cannot be drawn says so in its own place; the rest of the page stays. */
export class Boundary extends Component<{ children: ReactNode; of?: unknown; onRetry?: () => void }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  // New data to draw: it is tried again by itself.
  componentDidUpdate(before: { of?: unknown }) {
    if (before.of !== this.props.of && this.state.failed) this.setState({ failed: false });
  }
  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <p className="s1-vw-red" role="alert">
        Could not load.{" "}
        <button
          className="s1-linklike"
          type="button"
          onClick={() => {
            this.setState({ failed: false });
            this.props.onRetry?.();
          }}
        >
          Try again
        </button>
      </p>
    );
  }
}

/** A section of the page, folding like Methodology review's boxes. */
export function Box({ title, children }: { title: string; children: () => ReactNode }) {
  const [open, setOpen] = useState(true);
  const id = useId();
  return (
    <section className={`s1-mr-card s1-mb-box s1-fc-box${open ? " is-open" : ""}`} aria-labelledby={id}>
      <div className="s1-mr-card__head s1-mb-boxhead">
        <h3 id={id} className="s1-mr-card__title">
          <button type="button" className="s1-mb-boxtoggle" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
            <ChevronRight className="s1-mr-chev" aria-hidden />
            {title}
          </button>
        </h3>
      </div>
      {/* Hidden, not removed: a fold never drops what is being typed. */}
      <div className="s1-mr-card__body" hidden={!open}>
        <Boundary>
          <Draw>{children}</Draw>
        </Boundary>
      </div>
    </section>
  );
}

function Draw({ children }: { children: () => ReactNode }) {
  return <>{children()}</>;
}
