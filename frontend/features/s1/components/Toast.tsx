"use client";

import { useCallback, useEffect, useState, type ReactNode } from "react";

/** How long a toast shows: the same on every screen. */
export const TOAST_MS = 2400;

/**
 * The toast (shared part): one short line at the foot of the screen that says what just happened, then goes by itself.
 * `show` puts up a line and starts the time again, even for the same words. The line is a polite live region
 * (role="status"), there only while it shows, so a screen's own status banners stay the only ones otherwise. It does
 * not move, so reduced motion changes nothing.
 * Kept in state, not a timer ref, so a page drawn during render can be handed callbacks that show one.
 */
export function useToast(): { show: (message: string) => void; toast: ReactNode } {
  const [shown, setShown] = useState<{ message: string } | null>(null);
  useEffect(() => {
    if (!shown) return;
    const timer = window.setTimeout(() => setShown(null), TOAST_MS);
    return () => window.clearTimeout(timer);
  }, [shown]);
  const show = useCallback((message: string) => setShown({ message }), []);
  return { show, toast: shown ? <Toast message={shown.message} /> : null };
}

/** The line, as a polite live region. */
export function Toast({ message }: { message: string }) {
  return (
    <div className="s1-toast" role="status" aria-live="polite">
      {message}
    </div>
  );
}
