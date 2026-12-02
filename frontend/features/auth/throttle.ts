import { useCallback, useEffect, useState } from "react";

import { ApiError } from "./api";

/**
 * The sign-in throttle (auth.md, frontend-integration.md §7). A `429` on any `/auth/*` route carries `Retry-After`: the
 * exact wait in seconds. The body is the same whether the account's password attempts or its code budget ran out, so
 * the message never says which.
 */

export const TOO_MANY_LATER = "Too many attempts. Try again later.";

/** A `429` from the server: its wait in seconds, or null when it sent no `Retry-After`. Undefined for any other error. */
export function throttleWait(error: unknown): number | null | undefined {
  if (!(error instanceof ApiError) || error.status !== 429) return undefined;
  return error.retryAfter !== null && error.retryAfter > 0 ? error.retryAfter : null;
}

/** "Too many attempts. Try again in N minutes." with the minutes rounded up; under a minute says so. */
export function waitMessage(seconds: number | null): string {
  if (seconds === null || seconds <= 0) return TOO_MANY_LATER;
  if (seconds < 60) return "Too many attempts. Try again in under a minute.";
  const minutes = Math.ceil(seconds / 60);
  return `Too many attempts. Try again in ${minutes} minute${minutes === 1 ? "" : "s"}.`;
}

/** A wait counted down to the second from the clock, so a tab left in the background still ends it on time. */
export function useWait(): { left: number; waiting: boolean; start: (seconds: number) => void } {
  const [until, setUntil] = useState<number | null>(null);
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (until === null) return;
    const timer = window.setInterval(() => {
      const at = Date.now();
      setNow(at);
      if (at >= until) setUntil(null);
    }, 1000);
    return () => window.clearInterval(timer);
  }, [until]);
  const start = useCallback((seconds: number) => {
    const at = Date.now();
    setNow(at);
    setUntil(at + seconds * 1000);
  }, []);
  const left = until === null ? 0 : Math.max(0, Math.ceil((until - now) / 1000));
  return { left, waiting: left > 0, start };
}
