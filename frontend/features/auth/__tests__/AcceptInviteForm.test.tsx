/* @vitest-environment jsdom */
import { describe, it, expect, vi, beforeEach } from "vitest";
import "@testing-library/jest-dom/vitest";
import { act, render, screen, fireEvent, waitFor } from "@testing-library/react";

const hoisted = vi.hoisted(() => ({ search: "token=invite-abc" }));

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(hoisted.search),
}));
vi.mock("../api", async () => {
  const actual = await vi.importActual<typeof import("../api")>("../api");
  return { ...actual, validateInvite: vi.fn(), acceptInvite: vi.fn() };
});

import { ApiError, validateInvite, acceptInvite } from "../api";
import { AcceptInviteForm } from "../AcceptInviteForm";

const validateMock = validateInvite as unknown as ReturnType<typeof vi.fn>;
const acceptMock = acceptInvite as unknown as ReturnType<typeof vi.fn>;

const INVITE = {
  org_name: "Acme Foods",
  org_slug: "acme",
  email: "sam@acme.com",
  first_name: "Sam",
  last_name: "Lee",
};

beforeEach(() => {
  vi.clearAllMocks();
  hoisted.search = "token=invite-abc";
});

describe("AcceptInviteForm", () => {
  it("shows the invalid state when the token is missing", () => {
    hoisted.search = "";
    render(<AcceptInviteForm />);
    expect(screen.getByText(/invalid or has expired/i)).toBeInTheDocument();
  });

  it("shows the invalid state when validation fails", async () => {
    validateMock.mockRejectedValueOnce(new Error("bad token"));
    render(<AcceptInviteForm />);
    await waitFor(() => expect(screen.getByText(/invalid or has expired/i)).toBeInTheDocument());
  });

  it("pre-fills the invitee details and submits a valid password", async () => {
    validateMock.mockResolvedValueOnce(INVITE);
    acceptMock.mockResolvedValueOnce(undefined);
    const onAccepted = vi.fn();
    render(<AcceptInviteForm onAccepted={onAccepted} />);

    await waitFor(() => expect(screen.getByText(/activate your account/i)).toBeInTheDocument());
    expect(screen.getByDisplayValue("Sam Lee")).toBeInTheDocument();
    expect(screen.getByDisplayValue("sam@acme.com")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "a-long-enough-password" } });
    fireEvent.change(screen.getByLabelText("Confirm password"), {
      target: { value: "a-long-enough-password" },
    });
    fireEvent.click(screen.getByRole("button", { name: /activate account/i }));

    await waitFor(() => expect(acceptMock).toHaveBeenCalledWith("invite-abc", "a-long-enough-password"));
    await waitFor(() => expect(onAccepted).toHaveBeenCalledWith("/org/acme/login?status=ready"));
  });

  it("blocks mismatched passwords before calling the API", async () => {
    validateMock.mockResolvedValueOnce(INVITE);
    render(<AcceptInviteForm />);
    await waitFor(() => expect(screen.getByText(/activate your account/i)).toBeInTheDocument());
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "a-long-enough-password" } });
    fireEvent.change(screen.getByLabelText("Confirm password"), { target: { value: "different-password" } });
    fireEvent.click(screen.getByRole("button", { name: /activate account/i }));
    expect(screen.getByRole("alert")).toHaveTextContent(/do not match/i);
    expect(acceptMock).not.toHaveBeenCalled();
  });

  it("shows the server's password-policy message on 422", async () => {
    validateMock.mockResolvedValueOnce(INVITE);
    acceptMock.mockRejectedValueOnce(
      new ApiError(
        422,
        "Password does not meet the requirements",
        {
          detail: "Password does not meet the requirements",
          violations: ["Password is too common; choose something less predictable."],
        },
        null,
      ),
    );
    render(<AcceptInviteForm />);
    await waitFor(() => expect(screen.getByText(/activate your account/i)).toBeInTheDocument());
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "password12345" } });
    fireEvent.change(screen.getByLabelText("Confirm password"), { target: { value: "password12345" } });
    fireEvent.click(screen.getByRole("button", { name: /activate account/i }));
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent(/too common/i));
  });

  it("shows the invite chip with the org name", async () => {
    validateMock.mockResolvedValueOnce(INVITE);
    render(<AcceptInviteForm />);
    await waitFor(() => expect(screen.getByText(/activate your account/i)).toBeInTheDocument());
    expect(screen.getByLabelText(/invitation from acme foods/i)).toBeInTheDocument();
  });

  it("password checklist ticks when the length rule is met", async () => {
    validateMock.mockResolvedValueOnce(INVITE);
    render(<AcceptInviteForm />);
    await waitFor(() => expect(screen.getByText(/activate your account/i)).toBeInTheDocument());

    const lengthHint = screen.getByText(/at least 12 characters/i);
    // Before typing: no SVG check icon beside the rule
    expect(lengthHint.closest("li")?.querySelector("svg")).toBeNull();

    fireEvent.change(screen.getByLabelText("Password"), {
      target: { value: "a-long-enough-password" },
    });
    // After typing 12+ chars: SVG check icon appears inside the same li
    expect(lengthHint.closest("li")?.querySelector("svg")).not.toBeNull();
  });

  it("confirms match and mismatch on the confirm field", async () => {
    validateMock.mockResolvedValueOnce(INVITE);
    render(<AcceptInviteForm />);
    await waitFor(() => expect(screen.getByText(/activate your account/i)).toBeInTheDocument());

    // No indicator before the user types in Confirm
    expect(screen.queryByText(/passwords match/i)).toBeNull();
    expect(screen.queryByText(/passwords don/i)).toBeNull();

    fireEvent.change(screen.getByLabelText("Password"), {
      target: { value: "a-long-enough-password" },
    });
    fireEvent.change(screen.getByLabelText("Confirm password"), {
      target: { value: "different-password" },
    });
    expect(screen.getByText(/passwords don/i)).toBeInTheDocument();
    expect(screen.queryByText(/passwords match/i)).toBeNull();

    fireEvent.change(screen.getByLabelText("Confirm password"), {
      target: { value: "a-long-enough-password" },
    });
    expect(screen.getByText(/passwords match/i)).toBeInTheDocument();
    expect(screen.queryByText(/passwords don/i)).toBeNull();
  });
});

describe("AcceptInviteForm sign-in throttle (S-13)", () => {
  it("a 429 on the link check is a wait, not a dead link, and Try again checks again after it", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      validateMock.mockRejectedValueOnce(new ApiError(429, "Request failed (429)", { error: "Rate limit exceeded" }, 2));
      validateMock.mockResolvedValueOnce(INVITE);
      render(<AcceptInviteForm />);
      await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Too many attempts. Try again in under a minute."));
      expect(screen.queryByText(/invalid or has expired/i)).not.toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Try again" })).toBeDisabled();
      for (let i = 0; i < 3; i += 1) await act(() => vi.advanceTimersByTimeAsync(1000));
      fireEvent.click(screen.getByRole("button", { name: "Try again" }));
      expect(await screen.findByDisplayValue("Sam Lee")).toBeInTheDocument();
      expect(validateMock).toHaveBeenCalledTimes(2);
    } finally {
      vi.useRealTimers();
    }
  });

  it("a 429 on Activate account shows the wait and keeps the button off", async () => {
    validateMock.mockResolvedValueOnce(INVITE);
    acceptMock.mockRejectedValueOnce(new ApiError(429, "Request failed (429)", { error: "Rate limit exceeded" }, 600));
    render(<AcceptInviteForm />);
    await screen.findByDisplayValue("Sam Lee");
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "a-long-enough-password" } });
    fireEvent.change(screen.getByLabelText("Confirm password"), { target: { value: "a-long-enough-password" } });
    fireEvent.click(screen.getByRole("button", { name: /activate account/i }));
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Too many attempts. Try again in 10 minutes."));
    expect(screen.getByRole("button", { name: /activate account/i })).toBeDisabled();
  });
});
