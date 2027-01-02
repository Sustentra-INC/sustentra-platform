"use client";

import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";

import { activityCode, activityMessage, type LogFilters, type LogPage, type LogRow, type LogWho } from "../api/activity";
import { Dropdown, type DropdownOption } from "./Dropdown";
import { IconChevronDown, IconDownload } from "./icons";
import { StatusMark, WhoMark } from "./StatusMark";

export interface ActivityLogApi {
  load: (filters: LogFilters, cursor: string | null) => Promise<LogPage>;
  /** Starts the CSV download with these filters: a normal browser download. */
  exportCsv: (filters: LogFilters) => void;
}

const STEP_OPTIONS: DropdownOption[] = [
  { value: "", label: "Everything" },
  { value: "setup", label: "Setup" },
  { value: "documents", label: "Supporting documents" },
  { value: "methodology", label: "Methodology review" },
  { value: "verification", label: "Verification" },
  { value: "findings", label: "Findings" },
  { value: "requests", label: "Requests" },
];

const WHEN_OPTIONS: DropdownOption[] = [
  { value: "", label: "Any time" },
  { value: "today", label: "Today" },
  { value: "7d", label: "Last 7 days" },
  { value: "signoff", label: "Since last sign-off" },
  { value: "custom", label: "Custom range" },
];

/** Local midnight of `date`, `days` later: the reader's own day boundary (a day can be 23 or 25 hours). */
function midnight(date: Date, days = 0): string {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate() + days).toISOString();
}

/** A date field's value (`2027-01-12`) as a local date, or null while it is not a whole date. */
function fieldDate(value: string): Date | null {
  const found = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  if (!found || Number(found[1]) < 1900) return null;
  return new Date(Number(found[1]), Number(found[2]) - 1, Number(found[3]));
}

export function timeFilters(when: string, from: string, to: string, now = new Date()): LogFilters {
  if (when === "today") return { from: midnight(now), to: midnight(now, 1) };
  if (when === "7d") return { from: midnight(now, -6), to: midnight(now, 1) };
  if (when === "signoff") return { sinceSignoff: true };
  if (when !== "custom") return {};
  const start = fieldDate(from);
  const end = fieldDate(to);
  return { ...(start ? { from: midnight(start) } : {}), ...(end ? { to: midnight(end, 1) } : {}) };
}

/** "Today · 12 Jan", "Yesterday · 11 Jan", else the weekday; the year only when it is not this one. */
export function dayHeading(iso: string, now = new Date()): string {
  const d = new Date(iso);
  const day = midnight(d);
  const name = day === midnight(now) ? "Today" : day === midnight(now, -1) ? "Yesterday" : d.toLocaleDateString("en-GB", { weekday: "long" });
  const date = d.toLocaleDateString("en-GB", { day: "numeric", month: "short", ...(d.getFullYear() === now.getFullYear() ? {} : { year: "numeric" }) });
  return `${name} · ${date}`;
}

const timeOf = (iso: string) => new Date(iso).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });

function Badge({ who }: { who: LogWho }) {
  const label = who.kind === "client" ? [who.name, who.company].filter(Boolean).join(", ") + " (client)" : who.name;
  return (
    <span className="s1-alog__who" role="img" aria-label={label} title={label}>
      <WhoMark badge={who.kind === "system" ? { kind: "sustentra" } : { kind: who.kind, initials: who.initials }} />
    </span>
  );
}

export function ActivityLogPage({ api, onEngagementGone }: { api: ActivityLogApi; onEngagementGone?: () => void }) {
  const [who, setWho] = useState("");
  const [step, setStep] = useState("");
  const [when, setWhen] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [page, setPage] = useState<{ key: string; items: LogRow[]; next: string | null; shown: number; total: number } | null>(null);
  const [head, setHead] = useState<Pick<LogPage, "summary" | "people">>({});
  const [open, setOpen] = useState<ReadonlySet<string>>(new Set());
  const [problem, setProblem] = useState<string | null>(null);
  // The list whose older rows are on their way.
  const [olderOf, setOlderOf] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  // The list on screen: an answer for an older list (filters changed meanwhile) is dropped.
  const list = useRef(0);

  const filters = useMemo<LogFilters>(
    () => ({ ...(who ? { who } : {}), ...(step ? { step } : {}), ...timeFilters(when, from, to) }),
    [who, step, when, from, to]
  );
  const key = `${JSON.stringify(filters)}|${reload}`;
  const loadingOlder = olderOf === key;

  const refused = useCallback(
    (error: unknown) => {
      const code = activityCode(error);
      if (code === "engagement_not_found") {
        onEngagementGone?.();
        return;
      }
      setProblem(activityMessage(error));
      if (code === "invalid_date" || code === "invalid_date_range") {
        setFrom("");
        setTo("");
      }
    },
    [onEngagementGone]
  );

  useEffect(() => {
    const mine = (list.current += 1);
    api
      .load(filters, null)
      .then((answer) => {
        if (list.current !== mine) return;
        setHead({ summary: answer.summary, people: answer.people });
        setPage({ key, items: answer.items, next: answer.next_cursor ?? null, shown: answer.shown ?? 0, total: answer.total ?? 0 });
      })
      .catch((error: unknown) => {
        if (list.current === mine) refused(error);
      });
    // `filters` is what `key` spells out.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api, key, refused]);

  const current = page?.key === key ? page : null;

  const loadOlder = () => {
    if (!current?.next || loadingOlder) return;
    const mine = list.current;
    setOlderOf(key);
    setProblem(null);
    api
      .load(filters, current.next)
      .then((answer) => {
        if (list.current !== mine) return;
        setPage((p) => (p ? { ...p, items: [...p.items, ...answer.items], next: answer.next_cursor ?? null } : p));
      })
      .catch((error: unknown) => {
        if (list.current !== mine) return;
        refused(error);
        if (["invalid_cursor", "cursor_mismatch"].includes(activityCode(error) ?? "")) setReload((n) => n + 1);
      })
      .finally(() => {
        if (list.current === mine) setOlderOf(null);
      });
  };

  const days = useMemo(() => {
    const groups: { day: string; rows: LogRow[] }[] = [];
    for (const row of current?.items ?? []) {
      const day = dayHeading(row.at);
      const last = groups[groups.length - 1];
      if (last && last.day === day) last.rows.push(row);
      else groups.push({ day, rows: [row] });
    }
    return groups;
  }, [current]);

  const people: DropdownOption[] = [
    { value: "", label: "Everyone" },
    ...(head.people ?? []).map((p) => ({ value: p.user_id, label: p.initials, description: p.name })),
    { value: "client", label: "Client" },
    { value: "ai", label: "Sustentra's AI" },
  ];
  // Another list is asked for: older rows still on their way belong to the one left, which may be asked for again.
  const changed = <T,>(set: (value: T) => void) => (value: T) => {
    setOlderOf(null);
    setProblem(null);
    set(value);
  };
  const filtered = Boolean(who || step || when);
  const clear = () => {
    setOlderOf(null);
    setProblem(null);
    setWho("");
    setStep("");
    setWhen("");
    setFrom("");
    setTo("");
  };
  const toggle = (id: string) =>
    setOpen((was) => {
      const next = new Set(was);
      if (!next.delete(id)) next.add(id);
      return next;
    });

  return (
    <section className="s1-content s1-alog">
      <header className="s1-ws-header s1-ws-top s1-alog__head">
        <div className="s1-ws-header__id">
          <h1>Activity log</h1>
        </div>
        <button className="s1-button" type="button" onClick={() => api.exportCsv(filters)}>
          <IconDownload size={16} aria-hidden /> Export log
        </button>
      </header>

      {head.summary ? (
        <div className="s1-alog__summary">
          <h2>Decisions so far</h2>
          <p>
            <StatusMark tone="done" />
            <span>
              <strong>{head.summary.accepted.toLocaleString("en-US")} Accepted</strong>, {head.summary.after_edit.toLocaleString("en-US")} after an edit
            </span>
          </p>
        </div>
      ) : null}

      <div className="s1-alog__filters">
        {(
          [
            ["Who", who, changed(setWho), people],
            ["Step", step, changed(setStep), STEP_OPTIONS],
            ["When", when, changed(setWhen), WHEN_OPTIONS],
          ] as const
        ).map(([name, value, onChange, options]) => (
          <div key={name} className="s1-alog__filter">
            <span id={`s1-alog-${name}`} className="s1-field-label">
              {name}
            </span>
            <Dropdown value={value} onChange={onChange} options={options} labelId={`s1-alog-${name}`} descriptionInTrigger={false} />
          </div>
        ))}
        {when === "custom" ? (
          <>
            <label className="s1-alog__filter">
              <span className="s1-field-label">from</span>
              <input className="s1-input" type="date" value={from} onChange={(e) => changed(setFrom)(e.target.value)} />
            </label>
            <label className="s1-alog__filter">
              <span className="s1-field-label">to</span>
              <input className="s1-input" type="date" value={to} onChange={(e) => changed(setTo)(e.target.value)} />
            </label>
          </>
        ) : null}
        {filtered ? (
          <button className="s1-linklike" type="button" onClick={clear}>
            Clear
          </button>
        ) : null}
        <p className="s1-alog__shown" role="status">
          {current ? `${current.shown.toLocaleString("en-US")} of ${current.total.toLocaleString("en-US")} shown` : null}
        </p>
      </div>

      {problem ? (
        <p className="s1-actlog__problem" role="alert">
          {problem}
        </p>
      ) : null}

      {current === null ? (
        problem ? null : <p className="s1-actlog__empty">Loading activity.</p>
      ) : days.length === 0 ? (
        <p className="s1-actlog__empty">{filtered ? "Nothing matches. Clear a filter to see more." : "Nothing recorded yet."}</p>
      ) : (
        <div className="s1-table-wrap s1-alog__wrap">
          <table className="s1-table s1-alog__table" aria-label="Activity log">
            <thead>
              <tr>
                <th scope="col" className="s1-alog__time">Time</th>
                <th scope="col" className="s1-alog__whocol">Who</th>
                <th scope="col">Action</th>
                <th scope="col" className="s1-alog__step">Step</th>
                <th className="s1-alog__arrow" aria-hidden />
              </tr>
            </thead>
            {days.map((group) => (
              <tbody key={group.day}>
                <tr className="s1-alog__day">
                  <th scope="rowgroup" colSpan={5}>
                    {group.day}
                  </th>
                </tr>
                {group.rows.map((row) => {
                  const on = open.has(row.id);
                  return (
                    <Fragment key={row.id}>
                      <tr className={`s1-alog__row${row.detail ? " is-openable" : ""}${on ? " is-open" : ""}`} onClick={row.detail ? () => toggle(row.id) : undefined}>
                        <td className="s1-alog__time">
                          <time dateTime={row.at}>{timeOf(row.at)}</time>
                        </td>
                        <td className="s1-alog__whocol">
                          <Badge who={row.who} />
                        </td>
                        <td>{row.action}</td>
                        <td className="s1-alog__step">{row.step}</td>
                        <td className="s1-alog__arrow">
                          {row.detail ? (
                            <button
                              className="s1-button s1-button--icon"
                              type="button"
                              aria-expanded={on}
                              aria-label={row.action}
                              onClick={(e) => {
                                e.stopPropagation();
                                toggle(row.id);
                              }}
                            >
                              <IconChevronDown size={15} aria-hidden />
                            </button>
                          ) : null}
                        </td>
                      </tr>
                      {on && row.detail ? (
                        <tr className="s1-alog__detail">
                          <td colSpan={2} />
                          <td colSpan={3}>{row.detail}</td>
                        </tr>
                      ) : null}
                    </Fragment>
                  );
                })}
              </tbody>
            ))}
          </table>
        </div>
      )}
      {current?.next ? (
        <div className="s1-actlog__older">
          <button className="s1-button" type="button" disabled={loadingOlder} onClick={loadOlder}>
            Load older activity
          </button>
        </div>
      ) : null}
    </section>
  );
}
