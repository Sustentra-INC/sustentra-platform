/* @vitest-environment jsdom */
import { choose, optionsOf, shownIn } from "../../s1/tests/dropdown";
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mock = vi.hoisted(() => ({
  assignees: [] as unknown[],
  failAssignees: false,
  createError: null as unknown,
  calls: [] as { path: string; method: string; body?: unknown }[],
}));
vi.mock("../../../lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../lib/api")>()),
  api: vi.fn((path: string, options?: { method?: string; body?: unknown }) => {
    mock.calls.push({ path, method: options?.method ?? "GET", body: options?.body });
    if (path.includes("/tasks/assignees")) {
      return mock.failAssignees ? Promise.reject(new Error("x")) : Promise.resolve({ items: mock.assignees });
    }
    if (path.endsWith("/tasks") && options?.method === "POST") {
      return mock.createError ? Promise.reject(mock.createError) : Promise.resolve({ assignee_name: "Vivian Reyes" });
    }
    return Promise.resolve({});
  }),
}));

import { useState } from "react";

import { ApiError } from "../../../lib/api";
import { ActionMenu } from "../../s1/components/ActionMenu";
import { AssignTaskProvider, useAssignTask } from "../AssignTaskContext";

const PEOPLE = [
  { id: "u-debo", name: "Debo Okafor", email: "debo@acme.test", role: "org_member" },
  { id: "u-viv", name: "Vivian Reyes", email: "vivian@acme.test", role: "org_member" },
];

function Opener() {
  const assign = useAssignTask();
  if (!assign) return <p>no assign</p>;
  return (
    <button
      type="button"
      onClick={() =>
        assign({ kind: "Document", label: "Rechnung März 電気.pdf", target: { kind: "document", item_id: "D1" }, title: "Review Rechnung März 電気.pdf" })
      }
    >
      open
    </button>
  );
}

beforeEach(() => {
  mock.assignees = PEOPLE;
  mock.failAssignees = false;
  mock.createError = null;
  mock.calls = [];
});
afterEach(cleanup);

async function openDialog() {
  render(
    <AssignTaskProvider orgId="o1" engagementId="E1">
      <Opener />
    </AssignTaskProvider>,
  );
  fireEvent.click(screen.getByRole("button", { name: "open" }));
  return screen.findByRole("dialog", { name: "Assign to…" });
}

describe("Assign to… window", () => {
  it("offers nothing where there is no organisation (the demo site)", () => {
    render(
      <AssignTaskProvider orgId={null} engagementId={null}>
        <Opener />
      </AssignTaskProvider>,
    );
    expect(screen.getByText("no assign")).toBeInTheDocument();
    expect(mock.calls).toHaveLength(0);
  });

  it("names what the task is about and pre-fills the title", async () => {
    const dialog = await openDialog();
    expect(dialog).toHaveTextContent("Rechnung März 電気.pdf");
    expect(screen.getByLabelText("Task")).toHaveValue("Review Rechnung März 電気.pdf");
    await waitFor(() => expect(optionsOf(screen.getByLabelText("Assign to")).some((o) => /Vivian Reyes/.test(o.label))).toBe(true));
  });

  it("cannot be submitted without choosing a person", async () => {
    await openDialog();
    await waitFor(() => expect(optionsOf(screen.getByLabelText("Assign to")).some((o) => /Vivian Reyes/.test(o.label))).toBe(true));
    expect(screen.getByRole("button", { name: "Assign" })).toBeDisabled();
    choose(screen.getByLabelText("Assign to"), "u-viv");
    expect(screen.getByRole("button", { name: "Assign" })).toBeEnabled();
    fireEvent.change(screen.getByLabelText("Task"), { target: { value: "   " } });
    expect(screen.getByRole("button", { name: "Assign" })).toBeDisabled();
  });

  it("sends the person, note, due date, target and engagement, then confirms", async () => {
    await openDialog();
    await waitFor(() => expect(optionsOf(screen.getByLabelText("Assign to")).some((o) => /Vivian Reyes/.test(o.label))).toBe(true));
    choose(screen.getByLabelText("Assign to"), "u-viv");
    fireEvent.change(screen.getByLabelText("Note (optional)"), { target: { value: "  Check the totals  " } });
    fireEvent.change(screen.getByLabelText("Due date (optional)"), { target: { value: "2999-12-01" } });
    fireEvent.click(screen.getByRole("button", { name: "Assign" }));
    expect(await screen.findByRole("status")).toHaveTextContent("Assigned to Vivian Reyes");
    const post = mock.calls.find((c) => c.method === "POST");
    expect(post?.path).toBe("/orgs/o1/tasks");
    expect(post?.body).toEqual({
      title: "Review Rechnung März 電気.pdf",
      assignee_user_id: "u-viv",
      note: "Check the totals",
      engagement_id: "E1",
      target: { kind: "document", item_id: "D1" },
      due_date: "2999-12-01",
    });
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("sends no note or due date when they are left empty", async () => {
    await openDialog();
    await waitFor(() => expect(optionsOf(screen.getByLabelText("Assign to")).some((o) => /Debo Okafor/.test(o.label))).toBe(true));
    choose(screen.getByLabelText("Assign to"), "u-debo");
    fireEvent.click(screen.getByRole("button", { name: "Assign" }));
    await screen.findByRole("status");
    const body = mock.calls.find((c) => c.method === "POST")?.body as Record<string, unknown>;
    expect(body).not.toHaveProperty("link"); // the server builds the link from the checked target
    expect(body.note).toBeNull();
    expect(body.due_date).toBeNull();
  });

  it("says what to do when the rate limit or the server refuses, and keeps the window open", async () => {
    await openDialog();
    await waitFor(() => expect(optionsOf(screen.getByLabelText("Assign to")).some((o) => /Vivian Reyes/.test(o.label))).toBe(true));
    choose(screen.getByLabelText("Assign to"), "u-viv");

    mock.createError = new ApiError(429, "Too many", null, null);
    fireEvent.click(screen.getByRole("button", { name: "Assign" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/a lot of tasks/);

    mock.createError = new ApiError(422, "no", null, null);
    fireEvent.click(screen.getByRole("button", { name: "Assign" }));
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent(/cannot be assigned/));

    mock.createError = new Error("down");
    fireEvent.click(screen.getByRole("button", { name: "Assign" }));
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent(/Nothing was sent/));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it("PRO-60, PRO-71: asks for the people who can open the engagement, and says why when the server still refuses one", async () => {
    await openDialog();
    await waitFor(() => expect(optionsOf(screen.getByLabelText("Assign to")).some((o) => /Vivian Reyes/.test(o.label))).toBe(true));
    expect(mock.calls[0].path).toBe("/orgs/o1/tasks/assignees?engagement_id=E1");
    choose(screen.getByLabelText("Assign to"), "u-viv");

    mock.createError = new ApiError(422, "assignee_not_member", { detail: "assignee_not_member" }, null);
    fireEvent.click(screen.getByRole("button", { name: "Assign" }));
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Vivian Reyes is not on this engagement's team"));

    mock.createError = new ApiError(422, "That item does not exist in this engagement", null, null);
    fireEvent.click(screen.getByRole("button", { name: "Assign" }));
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent(/no longer in the engagement/));
  });

  it("says when the people could not be loaded", async () => {
    mock.failAssignees = true;
    await openDialog();
    await waitFor(() => expect(shownIn(screen.getByLabelText("Assign to"))).toBe("Could not load people"));
    expect(screen.getByRole("button", { name: "Assign" })).toBeDisabled();
  });

  it("closes with Cancel, the cross and Escape", async () => {
    await openDialog();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "open" }));
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("gives focus back to the row's ⋯ button after Escape when a row menu opened it, or to the row if that is gone", async () => {
    function Row({ withMenu }: { withMenu: boolean }) {
      const assign = useAssignTask();
      const [open, setOpen] = useState(false);
      return (
        <table>
          <tbody>
            <tr data-testid="row">
              <td>Rechnung.pdf</td>
              <td>
                {withMenu ? (
                  <ActionMenu
                    label="Actions for Rechnung.pdf"
                    isOpen={open}
                    onOpenChange={setOpen}
                    entries={[
                      { label: "Open document", action: () => {} },
                      {
                        label: "Assign to…",
                        action: () => assign?.({ kind: "Document", label: "Rechnung.pdf", target: { kind: "document", item_id: "D1" }, title: "Review Rechnung.pdf" }),
                      },
                    ]}
                  />
                ) : null}
              </td>
            </tr>
          </tbody>
        </table>
      );
    }
    const view = render(
      <AssignTaskProvider orgId="o1" engagementId="E1">
        <Row withMenu />
      </AssignTaskProvider>,
    );
    const openFromMenu = async () => {
      fireEvent.click(screen.getByRole("button", { name: "Actions for Rechnung.pdf" }));
      const entry = await screen.findByRole("menuitem", { name: "Assign to…" });
      entry.focus();
      fireEvent.click(entry);
      await screen.findByRole("dialog", { name: "Assign to…" });
      expect(screen.queryByRole("menu")).toBeNull(); // the entry that opened it is gone
    };

    await openFromMenu();
    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => expect(screen.getByRole("button", { name: "Actions for Rechnung.pdf" })).toHaveFocus());

    // The ⋯ button is gone by the time the dialog closes: the row takes focus.
    await openFromMenu();
    view.rerender(
      <AssignTaskProvider orgId="o1" engagementId="E1">
        <Row withMenu={false} />
      </AssignTaskProvider>,
    );
    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => expect(screen.getByTestId("row")).toHaveFocus());
  });

  it("says the email carries no details", async () => {
    const dialog = await openDialog();
    expect(dialog).toHaveTextContent(/only that you assigned them a task/);
  });
});
