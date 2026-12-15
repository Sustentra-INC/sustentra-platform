"use client";

import { useEffect, useState } from "react";

import { ApiError } from "../../lib/api";
import { Dialog } from "../s1/components/Dialog";
import { Dropdown } from "../s1/components/Dropdown";
import type { AssignTarget } from "./AssignTaskContext";
import { createTask, listAssignees, todayIso, type Assignee } from "./tasksApi";

/** What went wrong, in words that say what to do. The server's 422 detail tells the causes apart. */
function problemFor(error: unknown, person: string | null): string {
  if (!(error instanceof ApiError)) return "Could not assign the task. Nothing was sent. Try again.";
  if (error.status === 429) return "You have assigned a lot of tasks in the last hour. Try again a little later.";
  if (error.status === 422 && error.detail === "assignee_not_member") {
    return `${person ?? "That person"} is not on this engagement's team, so they could not open the task. Choose another teammate, or add them to the team first.`;
  }
  if (error.status === 422 && /does not exist in this engagement/i.test(error.detail)) {
    return "This item is no longer in the engagement, so it cannot be assigned. Reload the page and try again.";
  }
  if (error.status === 422) return "That person cannot be assigned this task. Choose another teammate.";
  return "Could not assign the task. Nothing was sent. Try again.";
}

/**
 * "Assign to…": pick a teammate, add a note and an optional due date. The person is told in Sustentra
 * and by email (the email says only who assigned a task, with a link to the app; nothing about the work). On the shared Dialog:
 * it focuses the first field, closes on Escape, the cross or the scrim, and nothing closes it while the task is being sent.
 */
export function AssignTaskDialog({
  orgId,
  engagementId,
  target,
  onClose,
}: {
  orgId: string;
  engagementId: string | null;
  target: AssignTarget;
  onClose: () => void;
}) {
  const [people, setPeople] = useState<Assignee[] | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [assigneeId, setAssigneeId] = useState("");
  const [title, setTitle] = useState(target.title);
  const [note, setNote] = useState("");
  const [due, setDue] = useState("");
  const [pending, setPending] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [assignedTo, setAssignedTo] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    listAssignees(orgId, engagementId)
      .then((result) => active && setPeople(result.items))
      .catch(() => active && setLoadFailed(true));
    return () => {
      active = false;
    };
  }, [orgId, engagementId]);

  const close = () => {
    if (!pending) onClose();
  };

  const submit = async () => {
    if (pending || !assigneeId || !title.trim()) return;
    setPending(true);
    setProblem(null);
    try {
      const task = await createTask(orgId, {
        title: title.trim(),
        assignee_user_id: assigneeId,
        note: note.trim() || null,
        engagement_id: engagementId,
        target: engagementId ? target.target : null,
        due_date: due || null,
      });
      setAssignedTo(task.assignee_name);
    } catch (error) {
      setProblem(problemFor(error, people?.find((p) => p.id === assigneeId)?.name ?? null));
    } finally {
      setPending(false);
    }
  };

  return (
    <Dialog title="Assign to…" onClose={close} closeOnScrim closeDisabled={pending}>
      <dl className="s1-atr__about">
        <div className="s1-atr__fact">
          <dt>{target.kind}</dt>
          <dd>{target.label}</dd>
        </div>
      </dl>

      {assignedTo ? (
        <div className="s1-atr__form">
          <p role="status">
            Assigned to {assignedTo}. They have a notification in Sustentra and an email with a link.
          </p>
          <div className="s1-atr__foot">
            <span />
            <div className="s1-modal__actions">
              <button className="s1-button s1-button--pri" type="button" onClick={onClose}>
                Done
              </button>
            </div>
          </div>
        </div>
      ) : (
        <form
          className="s1-atr__form"
          onSubmit={(e) => {
            e.preventDefault();
            void submit();
          }}
        >
          <div className="s1-modal__field">
            <span id="s1-assign-person">Assign to</span>
            <Dropdown
              labelId="s1-assign-person"
              value={assigneeId}
              onChange={setAssigneeId}
              disabled={!people}
              placeholder={
                people ? "Choose a person" : loadFailed ? "Could not load people" : "Loading people…"
              }
              options={(people ?? []).map((person) => ({
                value: person.id,
                label: `${person.name}${person.name !== person.email ? ` (${person.email})` : ""}`,
              }))}
            />
          </div>

          <label className="s1-modal__field">
            <span>Task</span>
            <input
              className="s1-input"
              type="text"
              maxLength={200}
              value={title}
              onChange={(e) => setTitle(e.target.value)}
            />
          </label>

          <label className="s1-modal__field">
            <span>Note (optional)</span>
            <textarea
              className="s1-textarea"
              rows={3}
              maxLength={2000}
              value={note}
              onChange={(e) => setNote(e.target.value)}
            />
          </label>

          <label className="s1-modal__field">
            <span>Due date (optional)</span>
            <input
              className="s1-input"
              type="date"
              min={todayIso()}
              value={due}
              onChange={(e) => setDue(e.target.value)}
            />
          </label>

          {problem ? (
            <p className="s1-system-banner" role="alert">
              {problem}
            </p>
          ) : null}

          <div className="s1-atr__foot">
            <p className="s1-muted s1-modal__note">
              They are told in Sustentra and by email. The email says only that you assigned them a task and
              links to Sustentra; the details show after they sign in.
            </p>
            <div className="s1-modal__actions">
              <button className="s1-button" type="button" disabled={pending} onClick={close}>
                Cancel
              </button>
              <button
                className="s1-button s1-button--pri"
                type="submit"
                disabled={!assigneeId || !title.trim() || pending}
              >
                Assign
              </button>
            </div>
          </div>
        </form>
      )}
    </Dialog>
  );
}
