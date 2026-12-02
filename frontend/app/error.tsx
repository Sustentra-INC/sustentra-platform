"use client";

import { useEffect } from "react";
import Link from "next/link";

/**
 * App-wide error boundary. Mostly reached when the server could not confirm the
 * session (AUTH-007: API busy or unreachable) - the user is still signed in, so
 * offer a retry instead of sending them to login. Built from the shared panel and
 * empty state, with one primary action.
 */
export default function Error({ error, retry }: { error: Error & { digest?: string }; retry: () => void }) {
  useEffect(() => {
    console.error(error);
  }, [error]);

  return (
    <main className="s1-signin">
      <section className="s1-panel s1-empty s1-error-page" role="alert">
        <h1 className="s1-error-page__title">Something went wrong</h1>
        <p className="s1-muted">We couldn&apos;t load this page. You&apos;re still signed in, so try again in a moment.</p>
        <div className="s1-error-page__actions">
          <button className="s1-button s1-button--pri" type="button" onClick={() => retry()}>
            Try again
          </button>
          <Link className="s1-button" href="/">
            Back to engagements
          </Link>
        </div>
      </section>
    </main>
  );
}
