"use client";

import type { ConcludeBody } from "./api";
import type { Draft } from "./pageState";
import { T } from "./text";

/** The answers as the server takes them, or null while a question is open or there is no reason. */
export function answersOf(draft: Draft): ConcludeBody | null {
  const { outcome, corrected, material } = draft;
  const reason = draft.why?.trim();
  if (!outcome || !reason) return null;
  const said = draft.whyByAi ? { reason, reasonDraftedByAi: true } : { reason };
  if (outcome === "no_issue" || outcome === "no_evidence") return { outcome, ...said };
  if (corrected === undefined) return null;
  if (outcome === "nonconformity" || corrected) return { outcome, corrected, ...said };
  return material === undefined ? null : { outcome, corrected, material, ...said };
}

/** The sheet's result, two words at most, as the answers stand; null while a question is open. */
export function resultOf({ outcome, corrected, material }: Draft): string | null {
  if (!outcome) return null;
  if (outcome === "no_issue" || outcome === "no_evidence") return T.results[outcome];
  if (corrected === undefined) return null;
  if (outcome === "nonconformity") return corrected ? T.results.corrected_nonconformity : T.results.open_nonconformity;
  if (corrected) return T.results.corrected_misstatement;
  return material === undefined ? null : material ? T.results.material_misstatement : T.results.immaterial_misstatement;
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
    <fieldset className="s1-rq-question">
      <legend>{legend}</legend>
      {options.map((o) => (
        <label key={String(o.value)}>
          <input type="radio" className="s1-checkbox" name={name} checked={value === o.value} onChange={() => onPick(o.value)} />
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
  suggestion,
}: {
  askId: string;
  draft: Draft;
  onDraft: (patch: Draft) => void;
  onClose: (answers: ConcludeBody) => void;
  /** Sustentra's AI's reason as grey text; Tab turns it into typed text. */
  suggestion?: string;
}) {
  const answers = answersOf(draft);
  const result = resultOf(draft);
  const grey = !draft.why && !draft.busy ? suggestion : undefined;
  const hintId = `why-hint-${askId}`;
  const asks = draft.outcome === "misstatement" || draft.outcome === "nonconformity";
  return (
    <section className="s1-rq-card" aria-label={T.conclusionTitle}>
      <h3 className="s1-rq-card-title">{T.conclusionTitle}</h3>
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
      <label className="s1-rq-box">
        <span className="s1-field-label">{T.why}</span>
        <textarea className="s1-textarea" rows={3} maxLength={2000} value={draft.why ?? ""}
          placeholder={grey}
          aria-describedby={grey ? hintId : undefined}
          onChange={(e) => onDraft({ why: e.target.value, ...(e.target.value ? {} : { whyByAi: false }) })}
          onKeyDown={(e) => {
            if (e.key !== "Tab" || e.shiftKey || e.ctrlKey || e.metaKey || e.altKey || !grey) return;
            e.preventDefault();
            onDraft({ why: grey, whyByAi: true });
          }}
        />
      </label>
      {grey ? (
        <span id={hintId} className="s1-sr-only">
          {T.inquiry.tabHint}
        </span>
      ) : null}
      {result ? <p className="s1-rq-wait">{T.result(result)}</p> : null}
      {draft.closeProblem ? (
        <p className="s1-field-error" role="alert">
          {draft.closeProblem}
        </p>
      ) : null}
      <div className="s1-rq-box-end">
        <button className="s1-button s1-button--pri" type="button" disabled={!answers || Boolean(draft.busy)} onClick={() => answers && onClose(answers)}>
          {T.closeRequest}
        </button>
      </div>
    </section>
  );
}
