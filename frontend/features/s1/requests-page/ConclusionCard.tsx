"use client";

import type { ConcludeBody } from "./api";
import type { Draft } from "./pageState";
import { T } from "./text";
import styles from "./requests.module.css";

/** The answers as the server takes them, or null while a question is open or there is no reason. */
export function answersOf(draft: Draft): ConcludeBody | null {
  const { outcome, corrected, material } = draft;
  const reason = draft.why?.trim();
  if (!outcome || !reason) return null;
  if (outcome === "no_issue" || outcome === "no_evidence") return { outcome, reason };
  if (corrected === undefined) return null;
  if (outcome === "nonconformity" || corrected) return { outcome, corrected, reason };
  return material === undefined ? null : { outcome, corrected, material, reason };
}

function Question<V extends string | boolean>({
  name,
  legend,
  options,
  value,
  onPick,
}: {
  name: string;
  legend: string;
  options: { value: V; label: string }[];
  value: V | undefined;
  onPick: (value: V) => void;
}) {
  return (
    <fieldset className={styles.question}>
      <legend>{legend}</legend>
      {options.map((o) => (
        <label key={String(o.value)}>
          <input type="radio" name={name} checked={value === o.value} onChange={() => onPick(o.value)} />
          {o.label}
        </label>
      ))}
    </fieldset>
  );
}

const YES_NO = [
  { value: true, label: T.yes },
  { value: false, label: T.no },
];

/**
 * "Conclusion · Not sent to the client": how a sent request ended. The server works out the result; the screen shows it
 * only once the server has returned it.
 */
export function ConclusionCard({
  askId,
  draft,
  onDraft,
  onClose,
}: {
  askId: string;
  draft: Draft;
  onDraft: (patch: Draft) => void;
  onClose: (answers: ConcludeBody) => void;
}) {
  const answers = answersOf(draft);
  const asks = draft.outcome === "misstatement" || draft.outcome === "nonconformity";
  return (
    <section className={styles.card} aria-label={T.conclusionTitle}>
      <h3 className={styles.cardTitle}>{T.conclusionTitle}</h3>
      <Question
        name={`outcome-${askId}`}
        legend={T.howEnded}
        options={T.outcomes}
        value={draft.outcome}
        onPick={(outcome) => onDraft({ outcome, corrected: undefined, material: undefined })}
      />
      {asks ? (
        <Question name={`corrected-${askId}`} legend={T.corrected} options={YES_NO} value={draft.corrected} onPick={(corrected) => onDraft({ corrected, material: undefined })} />
      ) : null}
      {draft.outcome === "misstatement" && draft.corrected === false ? (
        <Question name={`material-${askId}`} legend={T.material} options={[...YES_NO].reverse()} value={draft.material} onPick={(material) => onDraft({ material })} />
      ) : null}
      <label className={styles.box}>
        <span className="s1-field-label">{T.why}</span>
        <textarea className="s1-textarea" rows={3} maxLength={2000} value={draft.why ?? ""} onChange={(e) => onDraft({ why: e.target.value })} />
      </label>
      {draft.closeProblem ? (
        <p className="s1-field-error" role="alert">
          {draft.closeProblem}
        </p>
      ) : null}
      <div className={styles.boxEnd}>
        <button className="s1-button s1-button--pri" type="button" disabled={!answers || Boolean(draft.busy)} onClick={() => answers && onClose(answers)}>
          {T.closeRequest}
        </button>
      </div>
    </section>
  );
}
