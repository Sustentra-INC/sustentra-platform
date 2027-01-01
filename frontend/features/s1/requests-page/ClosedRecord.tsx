import type { ListItem } from "./api";
import { dayOf } from "./format";
import { Badge } from "./marks";
import type { Draft } from "./pageState";
import { T } from "./text";
import styles from "./requests.module.css";

/** In place of the conclusion card once a request is closed. One closed without a conclusion (before this page, or on
 *  the old screen) shows who closed it and its note: no result is made up. */
export function ClosedRecord({ item, draft, onReopen }: { item: ListItem; draft: Draft; onReopen: () => void }) {
  const { conclusion, resolution } = item;
  return (
    <section className={styles.card} aria-label={T.closed}>
      <div className={styles.record}>
        {item.status === "withdrawn" ? (
          <p>{T.withdrawnBecause(item.withdrawReason)}</p>
        ) : conclusion ? (
          <>
            <p>
              <strong>{T.conclusion(conclusion.label)}</strong>
            </p>
            <p>{T.reason(conclusion.reason)}</p>
            <div className={styles.by}>
              <Badge kind="team" name={conclusion.by} />
              <span>
                {dayOf(conclusion.at)}
                {conclusion.reasonDraftedByAi ? ` · ${T.draftedByAi}` : ""}
              </span>
            </div>
          </>
        ) : (
          <>
            <p>{resolution ? T.closedBy(resolution.by, dayOf(resolution.at)) : T.closed}</p>
            {resolution?.link ? <p className="s1-muted">{T.answeredBy(resolution.link)}</p> : null}
            {resolution?.note ? <p>{resolution.note}</p> : null}
          </>
        )}
      </div>
      {draft.closeProblem || draft.problem ? (
        <p className="s1-field-error" role="alert">
          {draft.closeProblem || draft.problem}
        </p>
      ) : null}
      {item.state === "resolved" ? (
        <div className={styles.boxEnd}>
          <button className="s1-button" type="button" disabled={Boolean(draft.busy)} title={T.reopenTitle} onClick={onReopen}>
            {T.reopen}
          </button>
        </div>
      ) : null}
    </section>
  );
}
