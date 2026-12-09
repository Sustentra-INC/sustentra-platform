"use client";

import { useState, type FormEvent } from "react";

import { Dropdown } from "./Dropdown";

/**
 * Setup's engagement chooser (S1-BE-002): pick one of the org's engagements or
 * create a new one. Shown in backend mode only; the fixture demo has one engagement.
 */

export interface EngagementOption {
  id: string;
  name: string;
  clientName?: string | null;
}

export type SaveState = "idle" | "saving" | "saved" | "error";

export function EngagementPicker({
  engagements,
  selectedId,
  onSelect,
  onCreate,
  saveState = "idle",
  message,
}: {
  engagements: EngagementOption[];
  selectedId: string;
  onSelect: (id: string) => void;
  /** Resolves when the engagement exists; rejects with a user-facing message. */
  onCreate: (name: string) => Promise<void>;
  saveState?: SaveState;
  message?: string | null;
}) {
  const [creating, setCreating] = useState(engagements.length === 0);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!name.trim()) {
      setError("Give the engagement a name.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await onCreate(name);
      setName("");
      setCreating(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not create the engagement.");
    } finally {
      setBusy(false);
    }
  }

  const status =
    saveState === "saving" ? "Saving…" : saveState === "saved" ? "Saved" : saveState === "error" ? message : null;

  return (
    <div className="s1-setup-card" aria-label="Engagement">
      <div className="s1-setup-card__col-left">
        <h2>Engagement</h2>
        {engagements.length === 0 ? (
          <p className="s1-setup-hint">Create one to start uploading evidence. The client&apos;s company is added under Details.</p>
        ) : null}
      </div>
      <div className="s1-setup-card__col-right s1-setup-card__stack">
        {engagements.length > 0 ? (
          <div className="s1-setup-inline">
            <div className="s1-setup-field">
              <span id="picker-engagement-label">Working on</span>
              <Dropdown
                value={selectedId}
                onChange={(v) => onSelect(v)}
                options={engagements.map((e) => ({ value: e.id, label: e.clientName ? `${e.name} — ${e.clientName}` : e.name }))}
                labelId="picker-engagement-label"
              />
            </div>
            {!creating ? (
              <button className="s1-button" type="button" onClick={() => setCreating(true)}>
                New engagement
              </button>
            ) : null}
            {status ? (
              <span className="s1-muted" role={saveState === "error" ? "alert" : "status"}>
                {status}
              </span>
            ) : null}
          </div>
        ) : null}

        {creating ? (
          <form className="s1-setup-inline" onSubmit={submit}>
            <label className="s1-setup-field s1-setup-field--name">
              <span>New engagement name</span>
              <input
                className="s1-input"
                value={name}
                onChange={(e) => {
                  setName(e.target.value);
                  setError(null);
                }}
                placeholder="e.g. FY2025 GHG verification"
                maxLength={200}
                autoFocus
              />
            </label>
            <button className="s1-button s1-button--pri" type="submit" disabled={busy}>
              {busy ? "Creating…" : "Create"}
            </button>
            {engagements.length > 0 ? (
              <button className="s1-linklike" type="button" onClick={() => setCreating(false)}>
                Cancel
              </button>
            ) : null}
            {error ? (
              <span className="s1-muted" role="alert">
                {error}
              </span>
            ) : null}
          </form>
        ) : null}
      </div>
    </div>
  );
}
