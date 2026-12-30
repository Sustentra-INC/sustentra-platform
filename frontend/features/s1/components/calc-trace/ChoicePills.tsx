"use client";

import { METHODOLOGY_HOVER } from "./methodologyDependency";
import { ProvenanceLabel } from "../ProvenanceLabel";
import { useContext, useState } from "react";

import { decideChoice, type TraceChoice, type TraceChoiceOption, type TraceTag } from "../../api/calcTrace";
import { NotAppliedNote, useNotApplied } from "./NotApplied";
import { Dropdown } from "../Dropdown";
import { EditModeContext } from "./panelEditing";
import { ReasonRow, SuggestionChip, useTraceActions } from "./TraceActions";

const TAG_TEXT: Partial<Record<TraceTag, string>> = { detected_from_evidence: "Detected from the evidence", not_used_for_this_line: "Not used for this line" };

/** The option used when nobody has decided: the backend's `default_option`. Any other pick needs a reason. */
const automaticOption = (choice: TraceChoice): string | null => (choice.chosen_by === "default" ? choice.chosen : null);

/** An equation shown as its empty template: picked on the panel while the line lacks what it needs, saved once that is typed. */
export interface Template {
  shown: string | null;
  show: (optionId: string | null) => void;
}

type Mode = { kind: "choose"; option: TraceChoiceOption } | { kind: "reject" } | null;

/**
 * The options of a choice, the one used marked. Where the reviewer can act, an enabled option is a
 * button that chooses it (a reason is asked for when it is not the automatic one), a disabled option
 * says why in its tooltip, and a decided choice says who decided and can be reverted. A pending AI
 * suggestion is a chip with Accept; it never sets the chosen option.
 */
export function ChoicePills({
  choice,
  compact = false,
  as = "pills",
  template,
  onOpenDocument,
}: {
  choice: TraceChoice;
  compact?: boolean;
  /** "select": the options in a dropdown (Claire's stationary panel); the rest (suggestion, decision, reason) is the same. */
  as?: "pills" | "select";
  /** Given: an option the line can't be calculated on yet can still be picked, to show its template. */
  template?: Template;
  onOpenDocument?: (documentId: string, valueId?: string) => void;
}) {
  const actions = useTraceActions();
  const canReject = useContext(EditModeContext) === "menu";
  // "In one click" (Claire's calculation panel spec, L5): a stationary line's source and GWP set ask for no reason.
  const oneClick = !canReject && (choice.id === "ef_source" || choice.id === "gwp_set");
  const notApplied = useNotApplied("choice", choice.id);
  const [mode, setMode] = useState<Mode>(null);
  const editable = Boolean(actions);
  const decision = choice.decision && choice.decision.status !== "pending" ? choice.decision : null;
  // The option the latest decision picked (a choose or an accepted suggestion), else the one the calculation used.
  const decidedId = decision && decision.status !== "rejected" && decision.value !== null && decision.value !== undefined ? String(decision.value) : null;
  const refused = notApplied.length > 0; // the working did not use the decision: the option it used stays marked
  const shown = !refused && decidedId && choice.options.some((o) => o.id === decidedId) ? decidedId : choice.chosen;
  const awaitingApply = shown !== choice.chosen;
  const suggested = !decision && choice.suggestion ? choice.suggestion : null;
  const suggestedOption = suggested ? choice.options.find((o) => o.id === String(suggested.value)) : undefined;

  const post = (body: Parameters<typeof decideChoice>[3], inline = false) =>
    actions ? actions.act(() => decideChoice(actions.engagementId, actions.lineKey, choice.id, body), { inline }) : Promise.resolve(null);

  function pick(option: TraceChoiceOption) {
    if (!option.available || option.id === shown) return;
    if (oneClick || option.id === automaticOption(choice)) void post({ action: "choose", option_id: option.id });
    else setMode({ kind: "choose", option });
  }

  return (
    <div className="s1-cp-pills" role="group" aria-label={choice.label}>
      {compact ? null : <span className="s1-cp-pills__label">{choice.label}</span>}
      {as === "select" ? (
        <Dropdown
          ariaLabel={choice.label}
          value={template?.shown ?? shown}
          disabled={!editable || Boolean(actions?.busy)}
          descriptionInTrigger={choice.id !== "ef_source" && !template} // why it can't be used is said in the panel's note, and in the list
          onChange={(id) => {
            const option = choice.options.find((o) => o.id === id);
            if (!option) return;
            if (template) {
              setMode(null);
              template.show(option.available ? null : option.id);
            }
            pick(option);
          }}
          options={choice.options.map((o) => ({ value: o.id, label: o.label, disabled: !o.available && !template, description: o.available ? undefined : (o.why_unavailable ?? "not available for this line") }))}
        />
      ) : null}
      {(as === "select" ? [] : choice.options).map((o) => {
        const chosen = o.id === shown;
        const why = o.why_unavailable ?? "not available for this line";
        // A choice that follows Methodology says so on its chosen option.
        const fromMethodology = chosen && Boolean(choice.depends_on?.length);
        const className = `s1-cp-pill${chosen ? " is-chosen" : ""}${o.available ? "" : " is-unavailable"}${fromMethodology ? " s1-meth-dep" : ""}`;
        const hover = o.available ? (fromMethodology ? METHODOLOGY_HOVER : undefined) : why;
        const tag = o.detection && TAG_TEXT[o.detection] ? <span className="s1-cp-pill__tag"> · {TAG_TEXT[o.detection]}</span> : null;
        if (!editable) {
          return (
            <span key={o.id} className={className} aria-current={chosen ? "true" : undefined} title={hover}>
              {o.label}
              {o.available ? null : <span className="s1-cp-sr"> (not available: {why})</span>}
              {tag}
            </span>
          );
        }
        return (
          <button
            key={o.id}
            type="button"
            className={`${className} is-button`}
            aria-pressed={chosen}
            aria-disabled={!o.available || undefined}
            disabled={actions?.busy && o.available && !chosen}
            title={hover}
            onClick={() => pick(o)}
          >
            {o.label}
            {o.available ? null : <span className="s1-cp-sr"> (not available: {why})</span>}
            {tag}
          </button>
        );
      })}
      {editable && suggested ? (
        <span className="s1-cp-suggest">
          <SuggestionChip suggestion={suggested} onOpenDocument={onOpenDocument} />
          <span className="s1-muted">{suggestedOption ? suggestedOption.label : String(suggested.value)}</span>
          {suggestedOption?.available === false ? null : (
            <button type="button" className="s1-button s1-button--compact" aria-label={`Accept: ${choice.label}`} disabled={actions?.busy} onClick={() => void post({ action: "accept" })}>
              Accept
            </button>
          )}
          {canReject ? (
            <button type="button" className="s1-button s1-button--compact" aria-label={`Reject suggestion: ${choice.label}`} disabled={actions?.busy} onClick={() => setMode({ kind: "reject" })}>
              Reject
            </button>
          ) : null}
        </span>
      ) : null}
      {decision ? (
        <span className="s1-cp-change s1-muted">
          <ProvenanceLabel
            source="human"
            action={decision.status === "rejected" ? "rejected" : decision.status === "accepted" ? "accepted" : "chosen"}
            by={decision.by}
            at={decision.at}
            detail={decision.reason || undefined}
          />
          {editable ? (
            <>
              {" · "}
              <button type="button" className="s1-linklike" aria-label={`Revert: ${choice.label}`} disabled={actions?.busy} onClick={() => void post({ action: "revert" })}>
                Revert
              </button>
            </>
          ) : null}
        </span>
      ) : null}
      {awaitingApply ? <span className="s1-cp-change s1-muted">Recorded. The total updates when the calculation is applied.</span> : null}
      <NotAppliedNote entries={notApplied} choice={choice} />
      {mode?.kind === "choose" ? (
        <ReasonRow
          label={`Reason: ${choice.label}`}
          placeholder="Why is this not the automatic choice?"
          submitLabel={`Use ${mode.option.label}`}
          onCancel={() => setMode(null)}
          onSubmit={async (reason) => {
            const message = await post({ action: "choose", option_id: mode.option.id, reason }, true);
            if (!message) setMode(null);
            return message;
          }}
        />
      ) : null}
      {mode?.kind === "reject" ? (
        <ReasonRow
          label={`Reason: ${choice.label}`}
          placeholder="Why is this wrong?"
          submitLabel="Reject"
          onCancel={() => setMode(null)}
          onSubmit={async (reason) => {
            const message = await post({ action: "reject", reason }, true);
            if (!message) setMode(null);
            return message;
          }}
        />
      ) : null}
    </div>
  );
}
