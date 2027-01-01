"use client";

import { createPortal } from "react-dom";
import { portalRoot } from "./portalRoot";
import { useCallback, useEffect, useId, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";

import { ACTIVITY_TABS, activityCode, activityMessage, tabOf, type ActivityFilters, type ActivityItem, type ActivityPage, type EngagementMember } from "../api/activity";
import { avatarTone, initials } from "../utils/personAvatar";
import { Dropdown, type DropdownOption } from "./Dropdown";
import { IconActivity, IconAlert, IconCheck, IconChecklist, IconClose, IconCompose, IconDownload, IconNote, IconSearch, IconSend, IconUpload } from "./icons";
import { fullName } from "./Initials";

/**
 * The engagement's activity log (activity-log.md): the server's feed, newest first, in day groups. The kind tabs and
 * the people filter are the server's filters (`types`, `user_id`); the search box only narrows the rows already
 * loaded, because the feed has no text search. "Load older activity" asks for the next page with the same filters.
 */

/** The routes the drawer uses, for one engagement. */
export interface ActivityApi {
  load: (filters: ActivityFilters, cursor: string | null) => Promise<ActivityPage>;
  /** The engagement's members, for the people filter. */
  members: () => Promise<EngagementMember[]>;
  /** Starts the CSV download with these filters: a normal browser download, not a fetch into memory. */
  exportCsv: (filters: ActivityFilters) => void;
}

const BADGE_ICON: Record<string, ReactNode> = {
  upload: <IconUpload size={11} />,
  review: <IconCheck size={11} />,
  document: <IconCompose size={11} />,
  request: <IconSend size={11} />,
  finding: <IconAlert size={11} />,
  methodology: <IconChecklist size={11} />,
  note: <IconNote size={11} />,
  signoff: <IconCheck size={11} />,
  other: <IconActivity size={11} />,
};

const EVERYONE = "";

/** Codes that mean the page asked for is not this list's: drop the cursor and load the list again. */
const RELOAD = new Set(["invalid_cursor", "cursor_mismatch"]);

export function ActivityDrawer({ api, onClose, onEngagementGone }: { api: ActivityApi; onClose: () => void; onEngagementGone?: () => void }) {
  const [kind, setKind] = useState("all");
  const [userId, setUserId] = useState(EVERYONE);
  const [query, setQuery] = useState("");
  // The list on screen, with the filters it was read for: while another list loads, nothing of this one shows.
  const [page, setPage] = useState<{ key: string; items: ActivityItem[]; next: string | null } | null>(null);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [members, setMembers] = useState<EngagementMember[]>([]);
  const id = useId();
  const search = useRef<HTMLInputElement>(null);
  const kindsRow = useRef<HTMLDivElement>(null);
  const tabs = useRef(new Map<string, HTMLButtonElement>());
  const [cut, setCut] = useState({ start: false, end: false });
  // Taken at first render: the button that opened the log gets focus back when it closes.
  const opener = useRef(typeof document === "undefined" ? null : document.activeElement);
  const restoreTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  // The list on screen: an answer for an older list (filters changed meanwhile) is dropped.
  const list = useRef(0);

  useEffect(() => {
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose]);

  useEffect(() => {
    // React's dev double-run remounts at once: cancel the hand-back its cleanup scheduled.
    if (restoreTimer.current !== null) {
      clearTimeout(restoreTimer.current);
      restoreTimer.current = null;
    }
    const openedFrom = opener.current;
    search.current?.focus();
    return () => {
      restoreTimer.current = setTimeout(() => {
        restoreTimer.current = null;
        if (openedFrom instanceof HTMLElement && openedFrom.isConnected) openedFrom.focus();
      });
    };
  }, []);

  const filters = useMemo<ActivityFilters>(
    () => ({ types: ACTIVITY_TABS.find((t) => t.key === kind)?.types ?? [], userId: userId || null }),
    [kind, userId]
  );

  /** What a refused read does: say it inside the drawer (it stays open) and undo what the server refused. */
  const refused = useCallback(
    (error: unknown) => {
      const code = activityCode(error);
      if (code === "engagement_not_found") {
        onEngagementGone?.();
        return;
      }
      setProblem(activityMessage(error));
      if (code === "invalid_types") setKind("all");
      if (code === "invalid_user_id") setUserId(EVERYONE);
    },
    [onEngagementGone]
  );

  // A new list: the first page with these filters, no cursor (a changed filter never reuses one).
  const [reload, setReload] = useState(0);
  const listKey = `${kind}|${userId}|${reload}`;
  useEffect(() => {
    const mine = (list.current += 1);
    api
      .load(filters, null)
      .then((answer) => {
        if (list.current === mine) setPage({ key: listKey, items: answer.items, next: answer.next_cursor });
      })
      .catch((error: unknown) => {
        if (list.current !== mine) return;
        setPage({ key: listKey, items: [], next: null });
        refused(error);
      });
  }, [api, filters, listKey, refused]);
  const items = page?.key === listKey ? page.items : null;
  const nextCursor = page?.key === listKey ? page.next : null;

  useEffect(() => {
    let live = true;
    api
      .members()
      .then((found) => {
        if (live) setMembers(found);
      })
      // Without the members the filter still offers Everyone.
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [api]);

  const loadOlder = () => {
    if (!nextCursor || loadingOlder) return;
    const mine = list.current;
    setLoadingOlder(true);
    setProblem(null);
    api
      .load(filters, nextCursor)
      .then((answer) => {
        if (list.current !== mine) return;
        setPage((cur) => (cur ? { ...cur, items: [...cur.items, ...answer.items], next: answer.next_cursor } : cur));
      })
      .catch((error: unknown) => {
        if (list.current !== mine) return;
        refused(error);
        // The cursor is not this list's any more: start the list again.
        if (RELOAD.has(activityCode(error) ?? "")) setReload((n) => n + 1);
      })
      .finally(() => setLoadingOlder(false));
  };

  // The search narrows the loaded rows only: the feed has no text search.
  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (items ?? []).filter((e) => !q || e.summary.toLowerCase().includes(q) || e.actor.name.toLowerCase().includes(q) || (e.target?.name ?? "").toLowerCase().includes(q));
  }, [items, query]);

  const days = useMemo(() => {
    const groups: { day: string; entries: ActivityItem[] }[] = [];
    for (const entry of shown) {
      const day = dayLabel(entry.at);
      const last = groups[groups.length - 1];
      if (last && last.day === day) last.entries.push(entry);
      else groups.push({ day, entries: [entry] });
    }
    return groups;
  }, [shown]);

  const people: DropdownOption[] = [
    { value: EVERYONE, label: "Everyone" },
    ...members.map((m) => ({
      value: m.user_id,
      label: m.name,
      leading: <span className={`s1-team-avatar s1-team-avatar--sm s1-team-avatar--${avatarTone(m.name)}`} title={m.name}>{initials(m.name)}</span>,
    })),
  ];

  // The kind row scrolls sideways when it does not fit; a soft fade marks each cut edge.
  const measure = () => {
    const row = kindsRow.current;
    if (!row) return;
    // A few pixels of slack: the track's own padding is not hidden content.
    const slack = 8;
    const start = row.scrollLeft > slack;
    const end = row.scrollLeft + row.clientWidth < row.scrollWidth - slack;
    setCut((c) => (c.start === start && c.end === end ? c : { start, end }));
  };
  useEffect(() => {
    measure();
    window.addEventListener("resize", measure);
    return () => window.removeEventListener("resize", measure);
  });
  useEffect(() => {
    tabs.current.get(kind)?.scrollIntoView?.({ block: "nearest", inline: "nearest" });
  }, [kind]);

  const pickKind = (next: string) => {
    setProblem(null);
    setKind(next);
  };
  const onTabKey = (e: KeyboardEvent<HTMLButtonElement>) => {
    const keys = ACTIVITY_TABS.map((k) => k.key);
    const at = keys.indexOf(kind);
    const next =
      e.key === "ArrowRight" ? keys[(at + 1) % keys.length]
      : e.key === "ArrowLeft" ? keys[(at - 1 + keys.length) % keys.length]
      : e.key === "Home" ? keys[0]
      : e.key === "End" ? keys[keys.length - 1]
      : null;
    if (!next) return;
    e.preventDefault();
    pickKind(next);
    tabs.current.get(next)?.focus();
  };

  return createPortal(
    <div className="s1-drawer-scrim" onPointerDown={(e) => e.target === e.currentTarget && onClose()}>
      <aside className="s1-actlog" role="dialog" aria-modal="true" aria-labelledby="s1-actlog-title">
        <div className="s1-actlog__top">
          <div className="s1-actlog__head">
            <span className="s1-actlog__head-icon" aria-hidden>
              <IconActivity size={20} />
            </span>
            <h2 id="s1-actlog-title">Activity log</h2>
            <button className="s1-button s1-button--icon" type="button" aria-label="Export as CSV" title="Export as CSV" onClick={() => api.exportCsv(filters)}>
              <IconDownload size={16} aria-hidden />
            </button>
            <button className="s1-button s1-button--icon" type="button" aria-label="Close" onClick={onClose}>
              <IconClose size={15} aria-hidden />
            </button>
          </div>
          <div className="s1-actlog__filters">
            <label className="s1-search s1-actlog__search">
              <IconSearch size={15} aria-hidden />
              <input ref={search} type="search" aria-label="Search loaded activity" placeholder="Search loaded activity" value={query} onChange={(e) => setQuery(e.target.value)} />
            </label>
            <span className="s1-actlog__people">
              <span id={`${id}-people`} className="s1-sr-only">
                Show activity by
              </span>
              <Dropdown
                value={userId}
                onChange={(next) => {
                  setProblem(null);
                  setUserId(next);
                }}
                options={people}
                labelId={`${id}-people`}
              />
            </span>
          </div>
          <div
            ref={kindsRow}
            className={`s1-ws-factabs s1-ws-factabs--seg s1-actlog__kinds${cut.start ? " is-cut-start" : ""}${cut.end ? " is-cut-end" : ""}`}
            role="tablist"
            aria-label="Filter by change"
            onScroll={measure}
          >
            {ACTIVITY_TABS.map((k) => {
              const on = kind === k.key;
              return (
                <button
                  key={k.key}
                  ref={(el) => {
                    if (el) tabs.current.set(k.key, el);
                    else tabs.current.delete(k.key);
                  }}
                  id={`${id}-tab-${k.key}`}
                  className={`s1-ws-factab${on ? " is-on" : ""}`}
                  type="button"
                  role="tab"
                  aria-selected={on}
                  aria-controls={`${id}-panel`}
                  tabIndex={on ? 0 : -1}
                  onClick={() => pickKind(k.key)}
                  onKeyDown={onTabKey}
                >
                  {k.label}
                </button>
              );
            })}
          </div>
        </div>
        <div className="s1-actlog__body" id={`${id}-panel`} role="tabpanel" aria-labelledby={`${id}-tab-${kind}`}>
          {problem ? (
            <p className="s1-actlog__problem" role="alert">
              {problem}
            </p>
          ) : null}
          {items === null ? (
            <p className="s1-actlog__empty">Loading activity.</p>
          ) : days.length === 0 ? (
            <p className="s1-actlog__empty">
              {query.trim()
                ? nextCursor
                  ? "Nothing in the loaded activity. Load older to search further."
                  : "Nothing recorded matches that search."
                : "Nothing recorded yet."}
            </p>
          ) : (
            days.map((group) => (
              <section key={group.day} className="s1-actlog__day">
                <h3>
                  <span>{group.day}</span>
                  <span className="s1-actlog__daycount">{group.entries.length}</span>
                </h3>
                <ul>
                  {group.entries.map((entry) => {
                    const tab = tabOf(entry.event_type);
                    return (
                      <li key={entry.id} className={`s1-actlog__row s1-actlog__row--${tab}`}>
                        <Avatar entry={entry} kind={tab} />
                        <span className="s1-actlog__what">
                          {/* The server's sentence; it starts with who did it. */}
                          <Summary entry={entry} />
                          {entry.count && entry.count > 1 ? <> <span className="s1-chip">×{entry.count}</span></> : null}
                          {entry.actor.kind === "client" ? <> <span className="s1-chip">Client</span></> : null}
                        </span>
                        <time className="s1-actlog__when" dateTime={entry.at}>
                          {timeLabel(entry.at)}
                        </time>
                      </li>
                    );
                  })}
                </ul>
              </section>
            ))
          )}
          {nextCursor ? (
            <div className="s1-actlog__older">
              <button className="s1-button" type="button" disabled={loadingOlder} onClick={loadOlder}>
                Load older activity
              </button>
            </div>
          ) : null}
        </div>
      </aside>
    </div>,
    portalRoot()
  );
}

/** The server's summary, with the actor's name in the strong weight when the sentence starts with it. */
function Summary({ entry }: { entry: ActivityItem }) {
  const name = entry.actor.name;
  if (name && entry.summary.startsWith(`${name} `)) {
    return (
      <>
        <strong>{name}</strong>
        {entry.summary.slice(name.length)}
      </>
    );
  }
  return <>{entry.summary}</>;
}

/** The actor's initials on their usual tone (the server's initials; an automatic event has none), with a small badge
 *  for the kind of change. */
function Avatar({ entry, kind }: { entry: ActivityItem; kind: string }) {
  const { actor } = entry;
  const text = actor.initials || initials(actor.name);
  const tone = avatarTone(actor.name);
  return (
    <span className="s1-actlog__avatar" aria-hidden>
      <span className={`s1-team-avatar s1-team-avatar--md s1-team-avatar--${tone}`} title={fullName(actor.name)}>{text}</span>
      <span className={`s1-actlog__badge s1-actlog__badge--${kind}`}>{BADGE_ICON[kind] ?? BADGE_ICON.other}</span>
    </span>
  );
}

function dayLabel(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "Undated";
  return d.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric", year: "numeric" });
}

function timeLabel(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
}
