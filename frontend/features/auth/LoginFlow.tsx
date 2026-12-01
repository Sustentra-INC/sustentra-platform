"use client";

import { useEffect, useState, type FormEvent } from "react";
import Link from "next/link";

import { ApiError, login, resendOtp, verifyOtp } from "./api";
import { forgotPath, homePath, type Realm } from "./realm";
import { rememberRealm, safeNext } from "./lastRealm";
import { AuthShell } from "./AuthShell";
import { OtpInput } from "./OtpInput";
import { IconCheck, IconMail } from "../s1/components/icons";
import styles from "./auth.module.css";

const OTP_LENGTH = 6;
const MAX_OTP_ATTEMPTS = 3;
const RESEND_SECONDS = 60;
const EXPIRED_CODE_MESSAGE = "This code has expired. Sign in again.";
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
  // Held in component state only — never the URL or storage.
  const [challengeId, setChallengeId] = useState<string | null>(null);
  const [code, setCode] = useState("");
  const [otpAttempts, setOtpAttempts] = useState(0);
  const [resendIn, setResendIn] = useState(RESEND_SECONDS);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(initialNotice ?? null);
  const [submitting, setSubmitting] = useState(false);
  // The code expired (or was already used) before a resend: nothing was sent, so offer a fresh sign-in.
  const [expired, setExpired] = useState(false);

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
    setResendIn(RESEND_SECONDS);
    setError(null);
    setNotice(`Enter the 6-digit code we sent to ${email}.`);
    setExpired(false);
    setStep("otp");
  }

  function backToPassword(message: string) {
    setExpired(false);
    setStep("password");
    setChallengeId(null);
    setCode("");
    setOtpAttempts(0);
    setPassword("");
    setNotice(null);
    setError(message);
  }

  async function onPasswordSubmit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    if (!email.trim() || !password) {
      setError("Enter your email and password.");
      return;
    }
    setSubmitting(true);
    try {
      const challenge = await login(realm, email.trim(), password);
      goToOtp(challenge.challenge_id);
    } catch (err) {
      setError(loginErrorMessage(err));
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
      await verifyOtp(challengeId, value);
      // replace(): the login leaves the history, so Back does not return to it.
      const go = onAuthenticated ?? ((path: string) => window.location.replace(path));
      rememberRealm(realm); // lets the workpaper at `/` send an ended session back here (FE-007)
      go(safeNext(next) ?? homePath(realm));
    } catch {
      const attempts = otpAttempts + 1;
      setOtpAttempts(attempts);
      setCode("");
      // Never reveal the attempt count. After the limit, restart from password.
      if (attempts >= MAX_OTP_ATTEMPTS) {
        backToPassword("That didn't work. Please sign in again.");
      } else {
        setError("That code is incorrect. Check it and try again.");
      }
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
    if (!challengeId || resendIn > 0) return;
    setError(null);
    try {
      await resendOtp(challengeId);
      setResendIn(RESEND_SECONDS);
      setNotice("A new code is on its way.");
    } catch (err) {
      if (err instanceof ApiError && err.status === 410) {
        setExpired(true);
        setNotice(null);
        setError(EXPIRED_CODE_MESSAGE);
        return;
      }
      setError("Could not resend the code. Try again in a moment.");
    }
  }

  if (step === "otp" && expired) {
    return (
      <AuthShell title="Check your email">
        <div className={styles.form}>
          <p className={styles.error} role="alert">
            {error ?? EXPIRED_CODE_MESSAGE}
          </p>
          <button type="button" className="s1-button s1-button--pri s1-button--lg" onClick={() => backToPassword("")}>
            Sign in again
          </button>
        </div>
      </AuthShell>
    );
  }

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
          {error ? (
            <p className={styles.error} role="alert">
              {error}
            </p>
          ) : null}
          <OtpInput
            length={OTP_LENGTH}
            value={code}
            onChange={onCodeChange}
            disabled={submitting}
            hasError={!!error}
          />
          <button
            type="submit"
            className={`s1-button s1-button--pri s1-button--lg ${styles.submitBtn}`}
            disabled={submitting || code.length < OTP_LENGTH}
          >
            {submitting ? "Verifying…" : "Verify"}
          </button>
          <div className={styles.otpLinks}>
            <span>
              Didn&apos;t get it?{" "}
              <button
                type="button"
                className="s1-linklike"
                onClick={onResend}
                disabled={resendIn > 0}
              >
                {resendIn > 0 ? `Resend code in ${resendIn}s` : "Resend code"}
              </button>
            </span>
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
        {error ? (
          <p className={styles.error} role="alert">
            {error}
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
        {/* FLAG: Keep me signed in is visual-only, checked by default — not wired */}
        <label className={styles.keepSignedIn}>
          <input
            type="checkbox"
            className="s1-checkbox"
            defaultChecked
            aria-label="Keep me signed in"
          />
          Keep me signed in
        </label>
        <button
          type="submit"
          className={`s1-button s1-button--pri s1-button--lg ${styles.submitBtn}`}
          disabled={submitting}
        >
          {submitting ? "Signing in…" : "Sign in"}
        </button>
      </form>
    </AuthShell>
  );
}

function loginErrorMessage(err: unknown): string {
  if (err instanceof ApiError && err.status === 429) {
    const minutes = err.retryAfter ? Math.ceil(err.retryAfter / 60) : null;
    return minutes
      ? `Too many attempts. Try again in ${minutes} minute${minutes === 1 ? "" : "s"}.`
      : "Too many attempts. Try again later.";
  }
  // All 401s (and anything else) stay generic — never reveal which field was wrong.
  return GENERIC_LOGIN_ERROR;
}
