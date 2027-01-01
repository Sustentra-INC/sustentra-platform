"use client";

import { useEffect, useState, type FormEvent } from "react";
import Link from "next/link";

import { ApiError, login, resendOtp, verifyOtp } from "./api";
import { forgotPath, homePath, type Realm } from "./realm";
import { rememberRealm } from "./lastRealm";
import { landingPath } from "../../lib/portal-path";
import { AuthShell } from "./AuthShell";
import { OtpInput } from "./OtpInput";
import { throttleWait, useWait, waitMessage } from "./throttle";
import { IconCheck, IconMail } from "../s1/components/icons";
import styles from "./auth.module.css";

const OTP_LENGTH = 6;
/** A challenge ends after 3 wrong codes in all: a resend sends a new code but gives no new tries (auth.md). */
const MAX_OTP_ATTEMPTS = 3;
const MAX_RESENDS = 3;
const RESEND_SECONDS = 60;
/** The challenge is over (3 wrong codes, or a 410 on resend): back to email and password. */
export const CODE_EXPIRED_MESSAGE = "That code expired. Sign in again.";
/** All 3 resends are used: the last code still works until the challenge ends. */
export const RESENDS_USED_MESSAGE = "You've used all your resends. Use the last code we sent, or sign in again for a new one.";
const GENERIC_LOGIN_ERROR = "Invalid email or password.";
/** `?status=ready` on the org login, after an invite is accepted (FE-003). */
export const ACCOUNT_READY_NOTICE = "Your account is ready. Sign in to continue.";

/** Password + email-OTP login (FE-002). Both steps live on the same route. */
export function LoginFlow({
  realm,
  next,
  initialNotice,
  onAuthenticated,
}: {
  realm: Realm;
  /** Shown under the title until the next message replaces it (e.g. after accepting an invite). */
  initialNotice?: string | null;
  /** `?next=` from the URL: where to go after login, if it is a same-origin path. */
  next?: string | null;
  /** Navigate after a verified login. Defaults to a full navigation that replaces the login
   *  in the history, so the new session cookie is picked up by middleware and server guards
   *  and Back does not return to the login. Injectable for tests. */
  onAuthenticated?: (path: string) => void;
}) {
  const [step, setStep] = useState<"password" | "otp">("password");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  // Off: the session cookie ends when the browser closes. The server's own limits apply either way.
  const [keepSignedIn, setKeepSignedIn] = useState(true);
  // Held in component state only — never the URL or storage.
  const [challengeId, setChallengeId] = useState<string | null>(null);
  const [code, setCode] = useState("");
  const [otpAttempts, setOtpAttempts] = useState(0);
  const [resends, setResends] = useState(0);
  const [resendIn, setResendIn] = useState(RESEND_SECONDS);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(initialNotice ?? null);
  const [submitting, setSubmitting] = useState(false);
  // A 429's wait (password or code step): Sign in stays off and the message counts down until it ends.
  const wait = useWait();

  // Restored from the browser's back/forward cache (Back after signing in): reload, so the
  // server sees the session and moves on instead of showing the login or its code step.
  useEffect(() => {
    const onShow = (event: PageTransitionEvent) => {
      if (event.persisted) window.location.reload();
    };
    window.addEventListener("pageshow", onShow);
    return () => window.removeEventListener("pageshow", onShow);
  }, []);

  // Resend countdown ticks only on the OTP step.
  useEffect(() => {
    if (step !== "otp" || resendIn <= 0) return;
    const timer = window.setTimeout(() => setResendIn((s) => s - 1), 1000);
    return () => window.clearTimeout(timer);
  }, [step, resendIn]);

  function goToOtp(challenge: string) {
    setChallengeId(challenge);
    setCode("");
    setOtpAttempts(0);
    setResends(0);
    setResendIn(RESEND_SECONDS);
    setError(null);
    setNotice(`Enter the 6-digit code we sent to ${email}.`);
    setStep("otp");
  }

  function backToPassword(message: string) {
    setStep("password");
    setChallengeId(null);
    setCode("");
    setOtpAttempts(0);
    setResends(0);
    setPassword("");
    setNotice(null);
    setError(message);
  }

  /** A 429: start its wait (the message comes from the countdown), or say "later" when it gave no Retry-After. */
  function throttled(seconds: number | null): string | null {
    if (seconds === null) return waitMessage(null);
    wait.start(seconds);
    return null;
  }

  async function onPasswordSubmit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    if (wait.waiting) return;
    if (!email.trim() || !password) {
      setError("Enter your email and password.");
      return;
    }
    setSubmitting(true);
    try {
      const challenge = await login(realm, email.trim(), password);
      goToOtp(challenge.challenge_id);
    } catch (err) {
      const seconds = throttleWait(err);
      // A 429 means a wait, never which check failed: the body is the same for passwords and spent codes.
      setError(seconds === undefined ? GENERIC_LOGIN_ERROR : throttled(seconds));
      setPassword("");
    } finally {
      setSubmitting(false);
    }
  }

  async function submitOtp(value: string) {
    if (!challengeId || submitting) return;
    setSubmitting(true);
    setError(null);
    try {
      const session = await verifyOtp(challengeId, value, keepSignedIn);
      // replace(): the login leaves the history, so Back does not return to it.
      const go = onAuthenticated ?? ((path: string) => window.location.replace(path));
      rememberRealm(realm); // lets the workpaper at `/` send an ended session back here (FE-007)
      go(landingPath(session?.role, next, homePath(realm)));
    } catch (err) {
      setCode("");
      const seconds = throttleWait(err);
      if (seconds !== undefined) {
        // The wrong-code budget is spent: even the right code is refused, and after the wait it's a new sign-in.
        backToPassword("");
        setError(throttled(seconds));
        return;
      }
      if (!(err instanceof ApiError) || err.status !== 401) {
        setError("Could not check the code. Try again in a moment.");
        return;
      }
      // Never reveal the attempt count. The third wrong code (resends included) ends the challenge.
      const attempts = otpAttempts + 1;
      setOtpAttempts(attempts);
      if (attempts >= MAX_OTP_ATTEMPTS) backToPassword(CODE_EXPIRED_MESSAGE);
      else setError("That code is incorrect. Check it and try again.");
    } finally {
      setSubmitting(false);
    }
  }

  function onCodeChange(raw: string) {
    const digits = raw.replace(/\D/g, "").slice(0, OTP_LENGTH);
    setCode(digits);
    if (digits.length === OTP_LENGTH) void submitOtp(digits);
  }

  async function onResend() {
    if (!challengeId || resendIn > 0 || resends >= MAX_RESENDS) return;
    setError(null);
    try {
      await resendOtp(challengeId);
      setResends((n) => n + 1);
      setResendIn(RESEND_SECONDS);
      setNotice("A new code is on its way.");
    } catch (err) {
      if (err instanceof ApiError && err.status === 410) {
        backToPassword(CODE_EXPIRED_MESSAGE);
        return;
      }
      const seconds = throttleWait(err);
      if (seconds === undefined) {
        setError("Could not resend the code. Try again in a moment.");
      } else if (seconds === null) {
        // No wait given: the 3 resends are used. Resend goes away; the last code still works.
        setResends(MAX_RESENDS);
        setError(RESENDS_USED_MESSAGE);
      } else {
        // Asked too soon: the link counts the server's wait down.
        setResendIn(Math.ceil(seconds));
      }
    }
  }

  const shownError = wait.waiting ? waitMessage(wait.left) : error;

  if (step === "otp") {
    const isInitialNotice = notice === `Enter the ${OTP_LENGTH}-digit code we sent to ${email}.`;
    const otpSubtitle = isInitialNotice ? (
      <>
        Enter the {OTP_LENGTH}-digit code we sent to{" "}
        <strong className={styles.emailHighlight}>{email}</strong>.
      </>
    ) : (notice ?? undefined);

    return (
      <AuthShell
        title="Check your email"
        header={
          <div className={styles.iconTile}>
            <IconMail size={26} />
          </div>
        }
        subtitle={otpSubtitle}
      >
        <form
          className={`${styles.form} ${styles.verifyForm}`}
          onSubmit={(e) => {
            e.preventDefault();
            if (code.length === OTP_LENGTH) void submitOtp(code);
          }}
          noValidate
        >
          {shownError ? (
            <p className={styles.error} role="alert">
              {shownError}
            </p>
          ) : null}
          <OtpInput
            length={OTP_LENGTH}
            value={code}
            onChange={onCodeChange}
            disabled={submitting}
            hasError={!!shownError}
          />
          <button
            type="submit"
            className={`s1-button s1-button--pri s1-button--lg ${styles.submitBtn}`}
            disabled={submitting || code.length < OTP_LENGTH}
          >
            {submitting ? "Verifying…" : "Verify"}
          </button>
          <div className={styles.otpLinks}>
            {resends < MAX_RESENDS ? (
              <span>
                Didn&apos;t get it?{" "}
                <button
                  type="button"
                  className="s1-linklike"
                  onClick={onResend}
                  disabled={resendIn > 0}
                >
                  {resendIn <= 0
                    ? "Resend code"
                    : resendIn < 60
                      ? `Resend code in ${resendIn}s`
                      : `Resend code in ${Math.ceil(resendIn / 60)} min`}
                </button>
              </span>
            ) : (
              <span />
            )}
            <button
              type="button"
              className="s1-linklike s1-linklike--quiet"
              onClick={() => backToPassword("")}
            >
              Use a different email
            </button>
          </div>
        </form>
      </AuthShell>
    );
  }

  const isReadyBanner = notice === ACCOUNT_READY_NOTICE;

  return (
    <AuthShell title="Sign in" subtitle={isReadyBanner ? undefined : (notice ?? undefined)}>
      {isReadyBanner && (
        <div className={styles.readyBanner} role="status">
          <span className={styles.readyDot} aria-hidden="true">
            <IconCheck size={14} />
          </span>
          {ACCOUNT_READY_NOTICE}
        </div>
      )}
      <form className={`${styles.form} ${styles.signinForm}`} onSubmit={onPasswordSubmit} noValidate>
        {shownError ? (
          <p className={styles.error} role="alert">
            {shownError}
          </p>
        ) : null}
        <div className={styles.field}>
          <label className="s1-field-label" htmlFor="email">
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
        <div className={styles.field}>
          <div className={styles.labelRow}>
            <label className="s1-field-label" htmlFor="password">
              Password
            </label>
            <Link className={styles.link} href={forgotPath(realm)}>
              Forgot password?
            </Link>
          </div>
          <div className={styles.pwWrap}>
            <input
              id="password"
              className="s1-input s1-input--lg s1-input--bare"
              type={showPassword ? "text" : "password"}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              autoComplete="current-password"
            />
            <button
              type="button"
              className="s1-button s1-button--compact"
              onClick={() => setShowPassword((v) => !v)}
              aria-label={showPassword ? "Hide password" : "Show password"}
            >
              {showPassword ? "Hide" : "Show"}
            </button>
          </div>
        </div>
        <label className={styles.keepSignedIn}>
          <input
            type="checkbox"
            className="s1-checkbox"
            checked={keepSignedIn}
            onChange={(e) => setKeepSignedIn(e.target.checked)}
            aria-label="Keep me signed in"
          />
          Keep me signed in
        </label>
        <button
          type="submit"
          className={`s1-button s1-button--pri s1-button--lg ${styles.submitBtn}`}
          disabled={submitting || wait.waiting}
        >
          {submitting ? "Signing in…" : "Sign in"}
        </button>
      </form>
    </AuthShell>
  );
}

