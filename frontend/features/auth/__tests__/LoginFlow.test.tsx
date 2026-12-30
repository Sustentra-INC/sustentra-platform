/* @vitest-environment jsdom */
import { afterEach, describe, it, expect, vi, beforeEach } from "vitest";
import "@testing-library/jest-dom/vitest";
import { act, render, screen, fireEvent, waitFor } from "@testing-library/react";

import { ApiError } from "../../../lib/api";

vi.mock("../api", async () => {
  const actual = await vi.importActual<typeof import("../api")>("../api");
  return { ...actual, login: vi.fn(), verifyOtp: vi.fn(), resendOtp: vi.fn() };
});

import { login, resendOtp, verifyOtp } from "../api";
import { ACCOUNT_READY_NOTICE, CODE_EXPIRED_MESSAGE, LoginFlow, RESENDS_USED_MESSAGE } from "../LoginFlow";

const loginMock = login as unknown as ReturnType<typeof vi.fn>;
const resendMock = resendOtp as unknown as ReturnType<typeof vi.fn>;
const verifyMock = verifyOtp as unknown as ReturnType<typeof vi.fn>;

function fillCredentials() {
  fireEvent.change(screen.getByLabelText("Email"), { target: { value: "user@example.com" } });
  fireEvent.change(screen.getByLabelText("Password"), { target: { value: "a-good-password" } });
}

beforeEach(() => {
  vi.clearAllMocks();
  window.localStorage.clear();
  document.cookie = "sustentra_realm=; Path=/; Max-Age=0";
});

async function signInThroughOtp(props: Partial<Parameters<typeof LoginFlow>[0]> = {}) {
  loginMock.mockResolvedValueOnce({ challenge_id: "ch_1" });
  verifyMock.mockResolvedValueOnce(undefined);
  const onAuthenticated = vi.fn();
  render(<LoginFlow realm={{ kind: "org", slug: "acme" }} onAuthenticated={onAuthenticated} {...props} />);
  fillCredentials();
  fireEvent.click(screen.getByRole("button", { name: /sign in/i }));
  const digit1 = await screen.findByLabelText("Digit 1");
  fireEvent.paste(digit1, { clipboardData: { getData: () => "123456" } });
  await waitFor(() => expect(onAuthenticated).toHaveBeenCalled());
  return onAuthenticated.mock.calls[0][0] as string;
}

describe("LoginFlow", () => {
  it("validates an empty submit without calling the API", () => {
    render(<LoginFlow realm={{ kind: "provider" }} />);
    fireEvent.click(screen.getByRole("button", { name: /sign in/i }));
    expect(screen.getByRole("alert")).toHaveTextContent(/enter your email and password/i);
    expect(loginMock).not.toHaveBeenCalled();
  });

  it("renders a generic error for a 401", async () => {
    loginMock.mockRejectedValueOnce(new ApiError(401, "unauthorized", null, null));
    render(<LoginFlow realm={{ kind: "provider" }} />);
    fillCredentials();
    fireEvent.click(screen.getByRole("button", { name: /sign in/i }));
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent(/invalid email or password/i));
  });

  it("shows a lockout message with minutes from Retry-After on a 429", async () => {
    loginMock.mockRejectedValueOnce(new ApiError(429, "locked", null, 120));
    render(<LoginFlow realm={{ kind: "provider" }} />);
    fillCredentials();
    fireEvent.click(screen.getByRole("button", { name: /sign in/i }));
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent(/try again in 2 minutes/i));
  });

  it("auto-submits the OTP on the 6th digit and navigates home", async () => {
    loginMock.mockResolvedValueOnce({ challenge_id: "ch_1" });
    verifyMock.mockResolvedValueOnce(undefined);
    const onAuthenticated = vi.fn();
    render(<LoginFlow realm={{ kind: "org", slug: "acme" }} onAuthenticated={onAuthenticated} />);
    fillCredentials();
    fireEvent.click(screen.getByRole("button", { name: /sign in/i }));

    const digit1 = await screen.findByLabelText("Digit 1");
    expect(verifyMock).not.toHaveBeenCalled();
    fireEvent.paste(digit1, { clipboardData: { getData: () => "123456" } });

    await waitFor(() => expect(verifyMock).toHaveBeenCalledWith("ch_1", "123456", true));
    await waitFor(() => expect(onAuthenticated).toHaveBeenCalledWith("/"));
  });

  it.each([
    ["ticked, as it starts", 0, true],
    ["unticked", 1, false],
  ])("tells the server whether to keep the person signed in: %s", async (_, clicks, keep) => {
    loginMock.mockResolvedValueOnce({ challenge_id: "ch_1" });
    verifyMock.mockResolvedValueOnce(undefined);
    render(<LoginFlow realm={{ kind: "org", slug: "acme" }} onAuthenticated={vi.fn()} />);
    fillCredentials();
    for (let n = 0; n < clicks; n++) fireEvent.click(screen.getByRole("checkbox", { name: "Keep me signed in" }));
    fireEvent.click(screen.getByRole("button", { name: /sign in/i }));
    fireEvent.paste(await screen.findByLabelText("Digit 1"), { clipboardData: { getData: () => "123456" } });
    await waitFor(() => expect(verifyMock).toHaveBeenCalledWith("ch_1", "123456", keep));
  });

  it("returns to a same-origin ?next= path after login (FE-007)", async () => {
    expect(await signInThroughOtp({ next: "/?view=evidence" })).toBe("/?view=evidence");
  });

  it.each(["//evil.example", "https://evil.example/", "/\\evil.example", "javascript:alert(1)"])(
    "ignores an off-site ?next= (%s) and goes home",
    async (next) => {
      expect(await signInThroughOtp({ next })).toBe("/");
    },
  );

  it("remembers the org it signed in to, for the workpaper's session-ended redirect", async () => {
    await signInThroughOtp();
    expect(window.localStorage.getItem("sustentra.lastRealm")).toBe("org:acme");
    expect(document.cookie).toContain("sustentra_realm=org%3Aacme");
  });

  it("sends provider admins to their org list (FE-006)", async () => {
    expect(await signInThroughOtp({ realm: { kind: "provider" } })).toBe("/provider-admin/orgs");
  });
});

const THROTTLED = "Too many failed attempts. Try again later.";

/** One tick per render, so each interval and countdown step runs. */
async function tick(seconds: number) {
  for (let i = 0; i < seconds; i += 1) await act(() => vi.advanceTimersByTimeAsync(1000));
}

async function toCodeStep() {
  loginMock.mockResolvedValueOnce({ challenge_id: "ch_1" });
  render(<LoginFlow realm={{ kind: "org", slug: "acme" }} onAuthenticated={vi.fn()} />);
  fillCredentials();
  fireEvent.click(screen.getByRole("button", { name: /sign in/i }));
  return screen.findByLabelText("Digit 1");
}

async function enterCode() {
  const digit1 = await screen.findByLabelText("Digit 1");
  await waitFor(() => expect(digit1).not.toBeDisabled());
  fireEvent.paste(digit1, { clipboardData: { getData: () => "123456" } });
}

describe("LoginFlow sign-in throttle (S-13)", () => {
  beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: true }));
  afterEach(() => vi.useRealTimers());

  it("counts a password-step wait down and keeps Sign in off until it ends", async () => {
    loginMock.mockRejectedValueOnce(new ApiError(429, THROTTLED, { detail: THROTTLED }, 90));
    render(<LoginFlow realm={{ kind: "org", slug: "acme" }} />);
    fillCredentials();
    fireEvent.click(screen.getByRole("button", { name: /sign in/i }));

    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Too many attempts. Try again in 2 minutes."));
    expect(screen.getByRole("button", { name: "Sign in" })).toBeDisabled();
    await tick(31);
    expect(screen.getByRole("alert")).toHaveTextContent("Too many attempts. Try again in under a minute.");
    expect(screen.getByRole("button", { name: "Sign in" })).toBeDisabled();
    await tick(60);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sign in" })).toBeEnabled();
  });

  it("says under a minute for a short wait and never which check failed", async () => {
    loginMock.mockRejectedValueOnce(new ApiError(429, THROTTLED, { detail: THROTTLED }, 45));
    render(<LoginFlow realm={{ kind: "provider" }} />);
    fillCredentials();
    fireEvent.click(screen.getByRole("button", { name: /sign in/i }));
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Too many attempts. Try again in under a minute."));
    expect(screen.getByRole("alert")).not.toHaveTextContent(/locked|code|password/i);
  });

  it("says later, and leaves Sign in on, when the 429 has no Retry-After", async () => {
    loginMock.mockRejectedValueOnce(new ApiError(429, "Request failed (429)", { error: "Rate limit exceeded: 100 per 5 minutes" }, null));
    render(<LoginFlow realm={{ kind: "provider" }} />);
    fillCredentials();
    fireEvent.click(screen.getByRole("button", { name: /sign in/i }));
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Too many attempts. Try again later."));
    expect(screen.getByRole("button", { name: "Sign in" })).toBeEnabled();
  });

  it("a 429 on the code step goes back to email and password with the wait", async () => {
    await toCodeStep();
    verifyMock.mockRejectedValueOnce(new ApiError(429, THROTTLED, { detail: THROTTLED }, 300));
    await enterCode();
    expect(await screen.findByLabelText("Email")).toHaveValue("user@example.com");
    expect(screen.getByRole("alert")).toHaveTextContent("Too many attempts. Try again in 5 minutes.");
    expect(screen.getByRole("button", { name: "Sign in" })).toBeDisabled();
  });

  it("ends the challenge on the third wrong code in all, resends included", async () => {
    await toCodeStep();
    verifyMock.mockRejectedValue(new ApiError(401, "Invalid or expired code", null, null));
    resendMock.mockResolvedValue(undefined);

    await enterCode();
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("That code is incorrect."));
    await tick(61);
    fireEvent.click(screen.getByRole("button", { name: "Resend code" }));
    await waitFor(() => expect(screen.getByText("A new code is on its way.")).toBeInTheDocument());
    expect(document.body).not.toHaveTextContent(/3 (more )?(tries|attempts)|fresh/i);

    await enterCode();
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("That code is incorrect."));
    await enterCode();

    expect(await screen.findByLabelText("Email")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent(CODE_EXPIRED_MESSAGE);
    expect(verifyMock).toHaveBeenCalledTimes(3);
  });

  it("does not count a failure that isn't a wrong code", async () => {
    await toCodeStep();
    verifyMock.mockRejectedValueOnce(new ApiError(503, "Service unavailable", null, null));
    await enterCode();
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Could not check the code. Try again in a moment."));
    expect(screen.getByLabelText("Digit 1")).toBeInTheDocument();
  });

  it("a 410 on resend goes straight back to email and password", async () => {
    await toCodeStep();
    resendMock.mockRejectedValueOnce(new ApiError(410, "This code has expired. Sign in again.", null, null));
    await tick(61);
    fireEvent.click(screen.getByRole("button", { name: "Resend code" }));
    expect(await screen.findByLabelText("Email")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent(CODE_EXPIRED_MESSAGE);
  });

  it("a resend 429 with Retry-After counts the server's wait down on the link", async () => {
    await toCodeStep();
    resendMock.mockRejectedValueOnce(new ApiError(429, "Please wait before requesting another code.", null, 40));
    await tick(61);
    fireEvent.click(screen.getByRole("button", { name: "Resend code" }));
    expect(await screen.findByRole("button", { name: "Resend code in 40s" })).toBeDisabled();
  });

  it("a resend 429 with no wait means the resends are used: Resend goes away", async () => {
    await toCodeStep();
    resendMock.mockRejectedValueOnce(new ApiError(429, "Too many codes requested. Sign in again.", null, null));
    await tick(61);
    fireEvent.click(screen.getByRole("button", { name: "Resend code" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: /resend code/i })).not.toBeInTheDocument());
    expect(screen.getByRole("alert")).toHaveTextContent(RESENDS_USED_MESSAGE);
    expect(screen.getByRole("alert")).not.toHaveTextContent("Too many codes requested");
    expect(screen.getByLabelText("Digit 1")).toBeInTheDocument();
  });

  it("hides Resend after three resends", async () => {
    await toCodeStep();
    resendMock.mockResolvedValue(undefined);
    for (let n = 0; n < 3; n += 1) {
      await tick(61);
      fireEvent.click(screen.getByRole("button", { name: "Resend code" }));
      await waitFor(() => expect(resendMock).toHaveBeenCalledTimes(n + 1));
    }
    await tick(61);
    expect(screen.queryByRole("button", { name: /resend code/i })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Use a different email" })).toBeInTheDocument();
  });
});

describe("LoginFlow notices", () => {
  it("shows the account-ready message after an accepted invite (FE-003)", () => {
    render(<LoginFlow realm={{ kind: "org", slug: "acme" }} initialNotice={ACCOUNT_READY_NOTICE} />);
    expect(screen.getByText("Your account is ready. Sign in to continue.")).toBeInTheDocument();
  });
});
