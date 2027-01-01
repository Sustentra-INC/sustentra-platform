import { CountBadge } from "../components/CountBadge";
import { IconPlus } from "../components/icons";
import { useToast } from "../components/Toast";
import { NOT_SAVED_TITLE } from "../requests/maybePromise";
import type { EngagementConfig } from "../types";
import { InquiryList, sentGroups } from "./inquiry/InquiryList";
import { LineCard } from "./inquiry/LineCard";
import type { Inquiry } from "./inquiry/useInquiry";
import type { InquiryState } from "./pageState";
import { T } from "./text";
import styles from "./requests.module.css";

const STEPS = ["build", "track"] as const;

export interface InquirySlotProps {
  engagement: EngagementConfig;
  inquiry: Inquiry;
  state: InquiryState;
  search: string;
  requestOf: (requestId: string) => { number: number | null; open: () => void } | null;
  onOpenDocument?: (documentId: string) => void;
  onOpenSupporting?: () => void;
}

/** The Inquiry list (the sheet's rows 9 to 15): Build, Track and the open line on the right. */
export function InquirySlot({ engagement, inquiry, state, search, requestOf, onOpenDocument, onOpenSupporting }: InquirySlotProps) {
  const { data, lines, loadProblem } = inquiry;
  const { step, selected } = state;
  const { show: flash, toast } = useToast();
  const track = step === "track";
  const build = lines.filter((l) => l.state === "draft");
  const sent = lines.filter((l) => l.state === "sent");
  const inStep = track ? sent : build;
  const q = search.trim().toLowerCase();
  const shown = q
    ? inStep.filter((l) => [l.document, l.category, l.facility, l.to?.name ?? "", l.period].join("\n").toLowerCase().includes(q))
    : inStep;
  const line = inStep.find((l) => l.id === selected);
  const count = { build: data?.build.documents, track: sent.length };
  const groups = sentGroups(sent);

  // A change that failed, or words typed for a line, that no open card shows: still said, never dropped.
  const elsewhere = [...new Set([...Object.keys(state.edits), ...Object.keys(state.problems)])].flatMap((id) => {
    if (id === line?.id) return [];
    const target = lines.find((l) => l.id === id);
    // A line someone else removed is said only when words typed for it would be lost with it.
    const lost = data && !target && Object.keys(state.edits[id] ?? {}).length > 0;
    const why = state.problems[id] ?? (lost ? T.inquiry.refusals.line_not_found : null);
    if (!why) return [];
    const typed = Object.values(state.edits[id] ?? {}).filter(Boolean).join(" · ");
    return [{ id, target, why, typed }];
  });

  const alertBanner = (title: string, body: string, action?: React.ReactNode) => (
    <div className="s1-system-banner" role="alert">
      <strong>{title}</strong>
      <span>{body}</span>
      {action}
    </div>
  );

  return (
    <>
      {loadProblem
        ? alertBanner(
            T.inquiry.loadFailed,
            loadProblem,
            <button className="s1-button s1-button--compact" type="button" onClick={inquiry.reload}>
              {T.tryAgain}
            </button>
          )
        : null}
      {inquiry.listProblem ? alertBanner(T.changeNotSaved, inquiry.listProblem) : null}
      {state.notice ? (
        <div className="s1-system-banner" role="status">
          <span>{state.notice}</span>
        </div>
      ) : null}
      {elsewhere.map((e) => (
        <div key={e.id} className="s1-system-banner" role="alert">
          <strong>{NOT_SAVED_TITLE}</strong>
          {e.target ? (
            <button
              type="button"
              className="s1-linklike"
              onClick={() => inquiry.update((s) => ({ ...s, step: e.target!.state === "sent" ? "track" : "build", selected: e.id }))}
            >
              {T.failedElsewhere(e.target.document || T.inquiry.unnamed, e.why)}
            </button>
          ) : (
            <>
              <span className={styles.typed}>
                {e.why} {e.typed ? `${T.inquiry.typed} ${e.typed}` : ""}
              </span>
              <button
                className="s1-button s1-button--compact"
                type="button"
                onClick={() => {
                  inquiry.forget(e.id);
                  inquiry.update((s) => ({ ...s, problems: { ...s.problems, [e.id]: null } }));
                }}
              >
                {T.cancel}
              </button>
            </>
          )}
        </div>
      ))}

      <div className={styles.bar}>
        <div
          role="tablist"
          aria-label={T.inquiry.stepsLabel}
          className="s1-ws-factabs s1-ws-factabs--page"
          onKeyDown={(e) => {
            if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
            e.preventDefault();
            const next = step === "build" ? "track" : "build";
            inquiry.update((s) => ({ ...s, step: next, selected: null }));
            (e.currentTarget.querySelector(`[data-step="${next}"]`) as HTMLElement | null)?.focus();
          }}
        >
          {STEPS.map((s) => (
            <button
              key={s}
              type="button"
              role="tab"
              data-step={s}
              aria-selected={s === step}
              tabIndex={s === step ? 0 : -1}
              className={`s1-ws-factab${s === step ? " is-on" : ""}`}
              onClick={() => inquiry.update((cur) => ({ ...cur, step: s, selected: null }))}
            >
              {T.inquiry.steps[s]}
              {data ? <CountBadge variant={s === step ? "indigo" : "neutral"}>{count[s]}</CountBadge> : null}
            </button>
          ))}
        </div>
      </div>

      {data ? (
        <div className={styles.bar}>
          <p className={styles.stepNote}>
            {!track
              ? build.length
                ? T.inquiry.notSent
                : sent.length
                  ? T.inquiry.allSent
                  : T.inquiry.noneListed
              : groups.length
                ? T.inquiry.listSent(
                    groups[0].date,
                    groups.slice(1).map((g) => ({ count: g.lines.length, date: g.date }))
                  )
                : T.inquiry.noneSent}
          </p>
          {track ? (
            <div className={styles.tools}>
              <span>
                <strong>{data.track.toCome}</strong> {T.inquiry.toCome}
              </span>
              <span className={styles.indigo}>
                <strong>{data.track.inRequests}</strong> {T.inquiry.inRequests}
              </span>
              <span className={styles.due}>
                <strong>{data.track.toCheck}</strong> {T.inquiry.toCheck}
              </span>
            </div>
          ) : (
            <div className={styles.tools}>
              <span>
                <strong>{data.build.documents}</strong> {T.inquiry.documents(data.build.documents)}
              </span>
              <span>
                <strong>{data.build.contacts}</strong> {T.inquiry.contacts(data.build.contacts)}
              </span>
              <button
                className="s1-button"
                type="button"
                disabled={inquiry.listBusy}
                onClick={() => void inquiry.suggest(() => flash(T.inquiry.suggestedNone))}
              >
                {T.inquiry.suggest}
              </button>
              <button className="s1-button s1-button--pri" type="button" disabled={inquiry.listBusy} onClick={() => void inquiry.add()}>
                <IconPlus size={15} aria-hidden /> {T.inquiry.add}
              </button>
            </div>
          )}
        </div>
      ) : null}

      <div className={`${styles.inquiry} ${line ? styles.inquiryOpen : ""}`}>
        <div className={styles.list} role="tabpanel" aria-label={T.inquiry.steps[step]}>
          {!data ? (
            loadProblem ? null : (
              <p className={styles.note} role="status">
                {T.inquiry.loading}
              </p>
            )
          ) : shown.length ? (
            <InquiryList
              lines={shown}
              track={track}
              selected={selected}
              onSelect={(id) => inquiry.update((s) => ({ ...s, notice: null, selected: s.selected === id ? null : id }))}
            />
          ) : inStep.length ? (
            <p className={styles.note}>{T.inquiry.noMatch}</p>
          ) : (
            <p className={styles.note}>{track ? T.inquiry.noneSent : sent.length ? T.inquiry.allSent : T.inquiry.noneListed}</p>
          )}
        </div>
        {line ? (
          <LineCard
            key={line.id}
            line={line}
            engagement={engagement}
            edits={state.edits[line.id] ?? {}}
            problem={state.problems[line.id] ?? null}
            inquiry={inquiry}
            request={line.requestId ? requestOf(line.requestId) : null}
            onSent={() => flash(T.inquiry.sent)}
            onOpenDocument={onOpenDocument}
            onOpenSupporting={onOpenSupporting}
          />
        ) : null}
      </div>
      {toast}
    </>
  );
}
