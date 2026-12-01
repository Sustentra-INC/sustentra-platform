"use client";

import { useState, type FormEvent } from "react";
import Link from "next/link";

import { requestPasswordReset } from "./api";
import { loginPath, type Realm } from "./realm";
import { AuthShell } from "./AuthShell";
import { throttleWait, useWait, waitMessage } from "./throttle";
import styles from "./auth.module.css";

/** Forgot-password (FE-002). Always shows the same neutral confirmation so it
 *  never reveals whether an account exists for the address. */
export function ForgotPasswordForm({ realm }: { realm: Realm }) {
  const [email, setEmail] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [submitted, setSubmitted] = useState(false);
  // A 429 sent nothing: say how long to wait instead of "check your email" (no Retry-After: "later").
  const [later, setLater] = useState(false);
  const wait = useWait();

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (!email.trim() || wait.waiting) return;
    setSubmitting(true);
    setLater(false);
    try {
      await requestPasswordReset(realm, email.trim());
      setSubmitted(true);
    } catch (err) {
      const seconds = throttleWait(err);
      if (seconds === undefined) setSubmitted(true); // Neutral by design: identical whether or not the email exists.
      else if (seconds === null) setLater(true);
      else wait.start(seconds);
    } finally {
      setSubmitting(false);
    }
  }

  const throttleMessage = wait.waiting ? waitMessage(wait.left) : later ? waitMessage(null) : null;

  if (submitted) {
    return (
      <AuthShell
        title="Check your email"
        subtitle="If an account exists for that address, we've sent a link to reset your password."
      >
        <Link className={styles.link} href={loginPath(realm)}>
          Back to sign in
        </Link>
      </AuthShell>
    );
  }

  return (
    <AuthShell title="Reset your password" subtitle="Enter your email and we'll send a reset link.">
      <form className={styles.form} onSubmit={onSubmit} noValidate>
        {throttleMessage ? (
          <p className={styles.error} role="alert">
            {throttleMessage}
          </p>
        ) : null}
        <div className={styles.field}>
          <label className={styles.label} htmlFor="email">
            Email
          </label>
          <input
            id="email"
            className="s1-input s1-input--lg"
            type="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            autoComplete="username"
            autoFocus
          />
        </div>
        <button type="submit" className="s1-button s1-button--pri s1-button--lg" disabled={submitting || wait.waiting}>
          {submitting ? "Sending…" : "Send reset link"}
        </button>
        <Link className={styles.link} href={loginPath(realm)}>
          Back to sign in
        </Link>
      </form>
    </AuthShell>
  );
}
