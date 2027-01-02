"use client";

import { useEffect, useState, type ReactNode } from "react";

import { settle } from "../requests/maybePromise";
import { InfoTip } from "./InfoTip";
import type { Finding } from "../types/verification";
import { useToast } from "./Toast";
import { SignOffControl } from "./SignOff";
import { VerificationPage, type VerificationPageProps } from "./VerificationPage";
import type { FindingTarget } from "./VerificationWorkspace";

/**
 * Verification (screen 6): the page's title line and boxes (VerificationPage), with Register finding on a panel's line.
 * Examination state and findings are the verifier's, kept in the verification store.
 */

export function VerificationResults({
  inputs,
  onSaveFinding,
  registerFindings = false,
  under,
  basis,
  ...page
}: Omit<VerificationPageProps, "onRegisterFinding"> & {
  /** Shown above the boxes, e.g. the recalculation inputs. */
  inputs?: ReactNode;
  /**
   * Each calculation panel offers Register finding for its line. Findings show on Findings and conclusions and in the
   * Activity log.
   */
  registerFindings?: boolean;
  /** Saves a just-registered finding: "Finding registered." once it resolves; a rejection was already shown. */
  onSaveFinding?: (finding: Finding) => Promise<void>;
  /** What stands under the boxes (the lines not in scope). */
  under?: ReactNode;
  /** What the numbers rest on (documents, GWP basis, materiality), behind the ⓘ. */
  basis?: string;
}) {
  const [findingFor, setFindingFor] = useState<FindingTarget | null>(null);
  const { show: flash, toast } = useToast();
  const { store } = page;

  return (
    <section className="s1-content s1-vr">
      <header className="s1-ws-header">
        <div className="s1-ws-header__id">
          <h1>Verification</h1>
          <InfoTip label="Verification">
            What the client reported against what the evidence recomputes, down to the input that explains each difference.
            {basis ? ` ${basis}` : null}
          </InfoTip>
        </div>
        <div className="s1-vp-pagehead">
          <span>Materiality threshold ±{page.tolerancePct}%</span>
          <SignOffControl target={{ type: "page", key: "verification" }} name="Verification" />
        </div>
      </header>

      {inputs}
      <VerificationPage key={page.engagementId} {...page} onRegisterFinding={registerFindings ? setFindingFor : undefined} />
      {under}

      {findingFor ? (
        <RegisterFindingModal
          target={findingFor}
          onCancel={() => setFindingFor(null)}
          onRegister={(sentence, cause, magnitude) => {
            const finding = store.registerFinding({
              dataPointId: findingFor.dataPointId,
              dataPointLabel: findingFor.label,
              sentence,
              cause,
              magnitude,
              status: "Open",
              withClientSince: null,
            });
            setFindingFor(null);
            // Said once the server has it, as Close request does; a failed save shows its own error, not this.
            settle(() => onSaveFinding?.(finding), () => flash("Finding registered."), () => undefined);
          }}
        />
      ) : null}
      {toast}
    </section>
  );
}

function RegisterFindingModal({
  target,
  onCancel,
  onRegister,
}: {
  /** The data point (a legacy row, or a line of the boxes) the finding is about. */
  target: FindingTarget;
  onCancel: () => void;
  onRegister: (sentence: string, cause: string, magnitude: string) => void;
}) {
  const [sentence, setSentence] = useState("");
  const [cause, setCause] = useState("");
  const [magnitude, setMagnitude] = useState(target.delta ?? "");
  // Escape cancels the dialog, and only the dialog: it stops here, on the document, so the
  // calculation panel's window listener never sees it. (A DOM check there is not enough: in a
  // real browser React commits this close in the microtask between the two listeners.)
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      event.stopPropagation();
      onCancel();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onCancel]);
  return (
    <div className="s1-modal-scrim" role="presentation" onClick={onCancel}>
      <div className="s1-modal" role="dialog" aria-modal="true" aria-label="Register finding" onClick={(e) => e.stopPropagation()}>
        <div className="s1-modal__head">
          <strong>Register finding</strong>
          <div className="s1-muted">{target.label}</div>
        </div>
        <label className="s1-modal__field">
          <span>Finding — in one sentence</span>
          <textarea className="s1-textarea" rows={2} value={sentence} onChange={(e) => setSentence(e.target.value)} placeholder="What is wrong, in plain words" />
        </label>
        <label className="s1-modal__field">
          <span>Cause</span>
          <input className="s1-input" value={cause} onChange={(e) => setCause(e.target.value)} placeholder="e.g. Emission factor mismatch" />
        </label>
        <label className="s1-modal__field">
          <span>Magnitude</span>
          <input className="s1-input" value={magnitude} onChange={(e) => setMagnitude(e.target.value)} placeholder="e.g. +10.7% / 165 tCO₂e" />
        </label>
        <div className="s1-modal__actions">
          <button
            className="s1-button"
            type="button"
            disabled={!sentence.trim() || !cause.trim()}
            onClick={() => onRegister(sentence.trim(), cause.trim(), magnitude.trim() || "n/a")}
          >
            Register finding
          </button>
          <button className="s1-button" type="button" onClick={onCancel}>
            Cancel
          </button>
        </div>
      </div>
    </div>
  );
}
