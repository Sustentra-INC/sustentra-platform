import { AI_VALUE } from "../constants/copy";
import type { ReviewValue } from "../types/review";
import { StateIndicator } from "./StateIndicator";

/** The bill says the utility estimated this reading (backend flag `estimated_read`): the value is as printed. */
export function EstimatedReadNote({ value }: { value: Pick<ReviewValue, "estimatedRead"> }) {
  if (!value.estimatedRead) return null;
  return (
    <div className="s1-muted" data-testid="estimated-read-note">
      <StateIndicator
        dimension="valueProperty"
        value="estimated_read"
        label="Estimated read"
        explain="The utility estimated this reading instead of reading the meter. The value is as printed on the bill."
      />
    </div>
  );
}

/**
 * Where two readings of a value differ (backend services/ai_extraction.py), on the value's card: the rules read a
 * value and Sustentra's AI another, or the AI read two. A value only the AI read carries no note here.
 */
export function AiValueNote({ value }: { value: Pick<ReviewValue, "ai" | "reviewState"> }) {
  const ai = value.ai;
  if (!ai) return null;
  if (!ai.disagrees && !(ai.conflict && value.reviewState === "to_review")) return null;
  return (
    <div className="s1-muted" data-testid="ai-value-note">
      {ai.conflict && value.reviewState === "to_review" ? (
        <div>
          <StateIndicator
            dimension="valueProperty"
            value="ai_conflict"
            label={AI_VALUE.conflict}
            explain={AI_VALUE.conflictHelp}
          />
        </div>
      ) : null}
      {ai.disagrees ? (
        <>
          {/* When the rules read the other value, only that value is shown: no reader is named. */}
          {ai.disagrees.readBy === "rules" ? null : (
            <StateIndicator
              dimension="valueProperty"
              value="ai_disagrees"
              label={AI_VALUE.disagrees}
              explain={AI_VALUE.disagreesHelp}
            />
          )}
          <div>
            {ai.disagrees.value}
            {ai.disagrees.unit ? ` ${ai.disagrees.unit}` : ""}
            {ai.disagrees.quote ? ` · “${ai.disagrees.quote}”` : ""}
            {ai.disagrees.page != null ? ` · page ${ai.disagrees.page}` : ""}
          </div>
        </>
      ) : null}
    </div>
  );
}
