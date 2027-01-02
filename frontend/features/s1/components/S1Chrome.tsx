"use client";

import { CountBadge } from "./CountBadge";
import { ChevronDown } from "lucide-react";
import { IconSearch, IconSparkle, IconTrash } from "./icons";
import Link from "next/link";
import { useEffect, useId, useRef, useState, useSyncExternalStore, type ReactNode, type RefObject } from "react";

import { ApiError } from "../../../lib/api";
import { getBoundaryApproach } from "../api/engagements";
import type { EngagementConfig } from "../types";
import { formatReportingPeriod } from "../utils/formatPeriod";
import { useAssignTask } from "../../tasks/AssignTaskContext";
import { NotificationBell } from "../../tasks/NotificationBell";
import { ActionMenu, type ActionMenuEntry } from "./ActionMenu";
import { AnchoredPopover } from "./AnchoredPopover";
import { AssistantWidget, type AssistantConnection, type ServerAssistant } from "./AssistantWidget";
import { KeyHint } from "./KeyHint";
import { SearchPanel, type SearchData, type SearchPage } from "./SearchPanel";

export type NavKey =
  | "dashboard"
  | "setup"
  | "upload"
  | "evidence"
  | "requests"
  | "coverage"
  | "methodology"
  | "results"
  | "output";

/** The signed-in user shown in the workpaper header (FE-006). */
export interface WorkpaperUser {
  /** The user's id (GET /auth/me `id`): their own request replies can be deleted. */
  id?: string;
  email: string;
  firstName: string | null;
  role: "provider_admin" | "org_admin" | "org_member";
  orgSlug: string | null;
  /** The user's organisation: the Setup team picker, tasks and notifications. */
  orgId?: string | null;
  /** The organisation's name (`GET /auth/me` `org_name`); null for a provider admin. */
  orgName?: string | null;
}

const ROLE_LABEL: Record<WorkpaperUser["role"], string> = {
  provider_admin: "Provider admin",
  org_admin: "Org admin",
  org_member: "Member",
};

interface S1ChromeProps {
  /** Changes when Methodology review is read or saved: the accepted boundary approach is read again (PRO-125). */
  methodologyData?: unknown;
  engagement: EngagementConfig;
  /** The engagement has not loaded yet: the context bar shows a placeholder, not "Company not set". */
  engagementLoading?: boolean;
  /** Backend mode: who is signed in, with sign-out (FE-006). */
  user?: WorkpaperUser;
  onSignOut?: () => void;
  children: ReactNode;
  current?: NavKey;
  onNavigate?: (key: NavKey) => void;
  onOpenGlossary?: () => void;
  /** The Glossary page is showing: its footer link is the current item and no main nav item is. */
  glossaryOpen?: boolean;
  onOpenActivity?: () => void;
  /** The Activity log page is showing: its footer link is the current item and no main nav item is. */
  activityOpen?: boolean;
  onReset?: () => void;
  /** The live assistant's data and links; without it the assistant gives built-in help. */
  assistant?: AssistantConnection;
  /** Ask Sustentra on the real engagement (B-8); takes the place of `assistant`. */
  serverAssistant?: ServerAssistant;
  /** Destinations this data mode does not have yet. */
  hiddenNav?: NavKey[];
  /** Live counts shown as badges on nav items. */
  navCounts?: Partial<Record<"evidence" | "requests" | "results", number>>;
  /** What top-bar search finds besides pages: the loaded documents and facilities. */
  search?: SearchData & { onOpenDocument: (documentId: string) => void };
  /** Backend mode: the sidebar's "Switch engagement" lists the engagements the user can open. */
  switcher?: EngagementSwitcher;
  /** A document is open in the panel over the screen. */
  documentOpen?: boolean;
}

/** The engagements the user can open (GET /engagements), the open one, and how to open another. */
export interface EngagementSwitcher {
  currentId: string;
  load: () => Promise<Array<{ id: string; name: string }>>;
  onSelect: (id: string) => void;
}

const DESTINATIONS: Array<{ key: NavKey; label: string }> = [
  { key: "dashboard", label: "Dashboard" },
  { key: "setup", label: "Engagement setup" },
  { key: "upload", label: "Upload" },
  { key: "evidence", label: "Supporting documents" },
  { key: "methodology", label: "Methodology review" },
  { key: "results", label: "Verification" },
  { key: "output", label: "Findings and conclusions" },
  // In the bottom-left group, first, before Activity log and Glossary.
  { key: "requests", label: "Requests" },
];

const TABLET = "(min-width: 48rem) and (max-width: 64rem)";
const isTablet = () => typeof window !== "undefined" && Boolean(window.matchMedia?.(TABLET).matches);
function subscribeTablet(onChange: () => void) {
  const query = typeof window !== "undefined" ? window.matchMedia?.(TABLET) : undefined;
  query?.addEventListener?.("change", onChange);
  return () => query?.removeEventListener?.("change", onChange);
}
const WORKFLOW_KEYS: NavKey[] = ["dashboard", "setup", "upload", "evidence"];
const ASSURANCE_KEYS: NavKey[] = ["methodology", "results", "output"];

export function S1Chrome({
  engagement,
  engagementLoading = false,
  user,
  onSignOut,
  children,
  current,
  onNavigate,
  onOpenGlossary,
  glossaryOpen = false,
  onOpenActivity,
  activityOpen = false,
  onReset,
  assistant,
  serverAssistant,
  hiddenNav,
  navCounts,
  search,
  switcher,
  documentOpen = false,
  methodologyData,
}: S1ChromeProps) {
  // A tablet (768 to 1024 px) starts with the icon rail, so the screens keep their width, and so does any screen while a
  // document is open over the tree, so the other documents' names stay in view. The toggle still opens it.
  const onTablet = useSyncExternalStore(subscribeTablet, isTablet, () => false);
  const [navChoice, setNavChoice] = useState<boolean | null>(null);
  const navExpanded = navChoice ?? !(onTablet || documentOpen);
  const [ctxExpanded, setCtxExpanded] = useState(false);
  const [assistantOpen, setAssistantOpen] = useState(false);
  const assistantPanelId = useId();
  const askButton = useRef<HTMLButtonElement>(null);
  const [moreOpen, setMoreOpen] = useState(false);
  const [searchOpen, setSearchOpen] = useState(false);
  const searchButton = useRef<HTMLButtonElement>(null);
  const changeAssistant = (open: boolean) => {
    setAssistantOpen(open);
    if (open) setSearchOpen(false);
    // Closed from the panel (X or Escape): focus goes back to the button that opens it.
    if (!open) setTimeout(() => askButton.current?.focus());
  };
  const changeMore = (open: boolean) => {
    setMoreOpen(open);
    if (open) setSearchOpen(false);
  };
  const openSearch = () => {
    // One panel at a time: search takes over from the assistant and the ⋯ menu.
    setAssistantOpen(false);
    setMoreOpen(false);
    setSearchOpen(true);
  };
  const closeSearch = () => {
    // Focus moves back before the panel goes, so a drawer opened from a result returns it here too.
    searchButton.current?.focus();
    setSearchOpen(false);
  };

  // ⌘K / Ctrl+K anywhere toggles search, except while another modal dialog is open.
  // Re-bound each render so it always sees the current state.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!(e.metaKey || e.ctrlKey) || e.altKey || e.shiftKey || e.key.toLowerCase() !== "k") return;
      if (searchOpen) {
        e.preventDefault();
        closeSearch();
        return;
      }
      if (document.querySelector('[role="dialog"][aria-modal="true"]')) return;
      e.preventDefault();
      openSearch();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  const searchPages: Array<SearchPage & { open: () => void }> = [
    ...DESTINATIONS.filter((d) => !hiddenNav?.includes(d.key)).map((d) => ({
      id: d.key,
      label: d.label,
      icon: <NavIcon nav={d.key} />,
      hint: WORKFLOW_KEYS.includes(d.key) ? "Workflow" : ASSURANCE_KEYS.includes(d.key) ? "Assurance" : undefined,
      open: () => onNavigate?.(d.key),
    })),
    ...(onOpenActivity ? [{ id: "activity", label: "Activity log", icon: <ActivityIcon />, open: onOpenActivity }] : []),
    ...(onOpenGlossary ? [{ id: "glossary", label: "Glossary", icon: <GlossaryIcon />, open: onOpenGlossary }] : []),
  ];
  return (
    <div className="s1-shell">
      <Sidebar
        current={glossaryOpen || activityOpen ? undefined : current}
        glossaryOpen={glossaryOpen}
        activityOpen={activityOpen}
        onNavigate={onNavigate}
        hidden={hiddenNav}
        expanded={navExpanded}
        onToggle={() => setNavChoice(!navExpanded)}
        engagement={engagement}
        user={user}
        onOpenActivity={onOpenActivity}
        onOpenGlossary={onOpenGlossary}
        navCounts={navCounts}
        switcher={switcher}
        onSignOut={onSignOut}
      />
      <section className="s1-main">
        <TopRow
          onReset={onReset}
          assistantOpen={assistantOpen}
          onToggleAssistant={() => changeAssistant(!assistantOpen)}
          assistantPanelId={assistantPanelId}
          askRef={askButton}
          moreOpen={moreOpen}
          onMoreOpenChange={changeMore}
          searchOpen={searchOpen}
          onOpenSearch={() => (searchOpen ? closeSearch() : openSearch())}
          searchRef={searchButton}
        />
        <ContextBar
          engagement={engagement}
          loading={engagementLoading}
          expanded={ctxExpanded}
          onToggle={() => setCtxExpanded((v) => !v)}
          user={user}
          onSignOut={onSignOut}
          page={current}
          methodologyData={methodologyData}
        />
        {children}
      </section>
      {/* A signed-in user means live data: the assistant explains methods, not demo figures. */}
      <AssistantWidget
        key={engagement.engagementId} // its answers are about one engagement
        page={current}
        live={Boolean(user)}
        assistant={assistant}
        server={serverAssistant}
        open={assistantOpen}
        onOpenChange={changeAssistant}
        panelId={assistantPanelId}
      />
      {searchOpen ? (
        <SearchPanel
          pages={searchPages}
          data={search}
          onOpenDocument={(documentId) => {
            closeSearch();
            search?.onOpenDocument(documentId);
          }}
          onClose={closeSearch}
          onPick={(page) => {
            closeSearch();
            searchPages.find((p) => p.id === page.id)?.open();
          }}
        />
      ) : null}
    </div>
  );
}

/* =============================== sidebar =============================== */

/** The list under "Switch engagement": read again each time it opens; the open engagement is marked. */
function EngagementSwitcherPopover({
  switcher,
  anchor,
  onClose,
}: {
  switcher: EngagementSwitcher;
  anchor: HTMLElement;
  onClose: () => void;
}) {
  const [items, setItems] = useState<Array<{ id: string; name: string }> | null>(null);
  const [failed, setFailed] = useState(false);
  const load = useRef(switcher.load);
  useEffect(() => {
    let live = true;
    load.current()
      .then((list) => {
        if (live) setItems(list);
      })
      .catch(() => {
        if (live) setFailed(true);
      });
    return () => {
      live = false;
    };
  }, []);
  const others = items?.filter((item) => item.id !== switcher.currentId) ?? [];
  return (
    <AnchoredPopover anchor={anchor} label="Switch engagement" onClose={onClose} className="s1-filepop">
      <div className="s1-filepop__body" role="radiogroup" aria-label="Switch engagement">
        {failed ? (
          <span className="s1-muted">Couldn&rsquo;t load engagements</span>
        ) : items ? (
          <div className="s1-filepop__list">
            {items.map((item) => {
              const on = item.id === switcher.currentId;
              return (
                <button
                  key={item.id}
                  type="button"
                  role="radio"
                  aria-checked={on}
                  className={`s1-dd__opt s1-filepop__opt${on ? " is-on" : ""}`}
                  onClick={() => {
                    onClose();
                    if (!on) switcher.onSelect(item.id);
                  }}
                >
                  {item.name}
                </button>
              );
            })}
            {others.length === 0 ? <span className="s1-muted">No other engagements</span> : null}
          </div>
        ) : null}
      </div>
    </AnchoredPopover>
  );
}

function Sidebar({
  current,
  onNavigate,
  hidden,
  expanded,
  onToggle,
  engagement,
  user,
  onOpenActivity,
  activityOpen,
  onOpenGlossary,
  glossaryOpen,
  navCounts,
  switcher,
  onSignOut,
}: {
  current?: NavKey;
  glossaryOpen?: boolean;
  onNavigate?: (key: NavKey) => void;
  hidden?: NavKey[];
  expanded: boolean;
  onToggle: () => void;
  engagement: EngagementConfig;
  user?: WorkpaperUser;
  onOpenActivity?: () => void;
  activityOpen?: boolean;
  onOpenGlossary?: () => void;
  navCounts?: Partial<Record<"evidence" | "requests" | "results", number>>;
  switcher?: EngagementSwitcher;
  /** Signs the user out: the Account menu's one entry. Without it the account card does nothing. */
  onSignOut?: () => void;
}) {
  const [switcherAnchor, setSwitcherAnchor] = useState<HTMLElement | null>(null);
  const [accountAnchor, setAccountAnchor] = useState<HTMLElement | null>(null);
  // No company yet: fall back to the engagement's own name, and show no "?" placeholder.
  const switcherName = engagement.clientName.trim() || engagement.engagementName?.trim() || "";
  const initials = switcherName
    .split(/\s+/)
    .slice(0, 2)
    .map((w) => w[0] ?? "")
    .join("")
    .toUpperCase();

  const workflowDests = DESTINATIONS.filter(
    (d) => WORKFLOW_KEYS.includes(d.key) && !hidden?.includes(d.key),
  );
  const assuranceDests = DESTINATIONS.filter(
    (d) => ASSURANCE_KEYS.includes(d.key) && !hidden?.includes(d.key),
  );
  const showRequests = !hidden?.includes("requests");
  // Requests waiting on the team: a client replied last (W-05 brings replies).
  const awaitingReview = navCounts?.requests ?? 0;

  return (
    <aside className={`s1-side${expanded ? "" : " s1-side--min"}`}>
      {/* Logo */}
      <div className="s1-side__top">
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img
          className="s1-side__logo"
          src={expanded ? "/sustentra-logo.png" : "/sustentra-mark.png"}
          alt="Sustentra"
        />
      </div>

      {/* Engagement switcher */}
      <button
        className="s1-side__switcher"
        type="button"
        aria-label="Switch engagement"
        aria-haspopup={switcher ? "dialog" : undefined}
        aria-expanded={switcher ? switcherAnchor !== null : undefined}
        onClick={switcher ? (e) => setSwitcherAnchor(switcherAnchor ? null : e.currentTarget) : undefined}
      >
        {initials ? <span className="s1-side__switcher-av" aria-hidden="true">{initials}</span> : null}
        <span className="s1-side__switcher-body">
          <span className="s1-side__switcher-name">{switcherName || "No engagement yet"}</span>
          <span className="s1-side__switcher-sub">
            {engagement.reportingPeriod.start
              ? `FY ${engagement.reportingPeriod.start.slice(0, 4)}`
              : engagement.assuranceLevel || engagement.regulation}
          </span>
        </span>
        <span className="s1-side__switcher-arr" aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d="M8 9l4-4 4 4M8 15l4 4 4-4" />
          </svg>
        </span>
      </button>
      {switcher && switcherAnchor ? (
        <EngagementSwitcherPopover switcher={switcher} anchor={switcherAnchor} onClose={() => setSwitcherAnchor(null)} />
      ) : null}

      {/* Main nav */}
      <nav className="s1-side__nav" aria-label="Primary">
        {workflowDests.length > 0 && (
          <span className="s1-side__group" aria-hidden="true">WORKFLOW</span>
        )}
        {workflowDests.map((dest) => {
          const count = dest.key === "evidence" ? navCounts?.evidence : undefined;
          return (
            <button
              key={dest.key}
              className={`s1-side__item${current === dest.key ? " is-on" : ""}`}
              type="button"
              title={dest.label}
              aria-current={current === dest.key ? "page" : undefined}
              onClick={() => onNavigate?.(dest.key)}
            >
              <span className="s1-side__icon"><NavIcon nav={dest.key} /></span>
              <span className="s1-side__label">{dest.label}</span>
              {count != null && count > 0 && (
                <span className="s1-side__badge" aria-label={`${count} items`}>{count}</span>
              )}
            </button>
          );
        })}
        {assuranceDests.length > 0 && (
          <span className="s1-side__group s1-side__group--mt" aria-hidden="true">ASSURANCE</span>
        )}
        {assuranceDests.map((dest) => {
          const count = dest.key === "results" ? navCounts?.results : undefined;
          return (
            <button
              key={dest.key}
              className={`s1-side__item${current === dest.key ? " is-on" : ""}`}
              type="button"
              title={dest.label}
              aria-current={current === dest.key ? "page" : undefined}
              onClick={() => onNavigate?.(dest.key)}
            >
              <span className="s1-side__icon"><NavIcon nav={dest.key} /></span>
              <span className="s1-side__label">{dest.label}</span>
              {count != null && count > 0 && (
                <span className="s1-side__badge" aria-label={`${count} items`}>{count}</span>
              )}
            </button>
          );
        })}
      </nav>

      {/* Spacer */}
      <div className="s1-side__spacer" aria-hidden="true" />

      {/* Footer links: Requests, Activity log and Glossary */}
      {(showRequests || onOpenActivity || onOpenGlossary) && (
        <div className="s1-side__footer">
          {showRequests && (
            <button
              className={`s1-side__item${current === "requests" ? " is-on" : ""}`}
              type="button"
              title="Requests"
              aria-current={current === "requests" ? "page" : undefined}
              onClick={() => onNavigate?.("requests")}
            >
              <span className="s1-side__icon"><NavIcon nav="requests" /></span>
              <span className="s1-side__label">Requests</span>
              {awaitingReview > 0 && (
                <CountBadge variant={current === "requests" ? "on-indigo" : "indigo"} aria-label={`${awaitingReview} awaiting your review`}>
                  {awaitingReview}
                </CountBadge>
              )}
            </button>
          )}
          {onOpenActivity && (
            <button
              className={`s1-side__item${activityOpen ? " is-on" : ""}`}
              type="button"
              aria-current={activityOpen ? "page" : undefined}
              onClick={onOpenActivity}
            >
              <span className="s1-side__icon"><ActivityIcon /></span>
              <span className="s1-side__label">Activity log</span>
            </button>
          )}
          {onOpenGlossary && (
            <button
              className={`s1-side__item${glossaryOpen ? " is-on" : ""}`}
              type="button"
              aria-current={glossaryOpen ? "page" : undefined}
              onClick={onOpenGlossary}
            >
              <span className="s1-side__icon"><GlossaryIcon /></span>
              <span className="s1-side__label">Glossary</span>
            </button>
          )}
        </div>
      )}

      {/* Account card */}
      {user && (
        <button
          className="s1-side__account"
          type="button"
          aria-label="Account menu"
          aria-haspopup={onSignOut ? "dialog" : undefined}
          aria-expanded={onSignOut ? accountAnchor !== null : undefined}
          onClick={onSignOut ? (e) => setAccountAnchor((cur) => (cur ? null : e.currentTarget)) : undefined}
        >
          <span className="s1-side__account-av" aria-hidden="true">
            {(user.firstName || user.email)[0]?.toUpperCase() ?? ""}
          </span>
          <span className="s1-side__account-body">
            <span className="s1-side__account-name">
              {user.firstName || ROLE_LABEL[user.role]}
            </span>
            {user.firstName && (
              <span className="s1-side__account-email">{user.email}</span>
            )}
          </span>
          <span className="s1-side__account-arr" aria-hidden="true">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="M6 9l6 6 6-6" />
            </svg>
          </span>
        </button>
      )}

      {user && onSignOut && accountAnchor ? (
        <AnchoredPopover anchor={accountAnchor} label="Account menu" onClose={() => setAccountAnchor(null)} className="s1-filepop">
          <div className="s1-filepop__body">
            {user.orgName ? <p className="s1-muted">{user.orgName}</p> : null}
            <div className="s1-filepop__list">
              <button
                type="button"
                className="s1-dd__opt s1-filepop__opt"
                onClick={() => {
                  setAccountAnchor(null);
                  onSignOut();
                }}
              >
                Sign out
              </button>
            </div>
          </div>
        </AnchoredPopover>
      ) : null}

      {/* Collapse toggle */}
      <button
        className="s1-side__toggle"
        type="button"
        onClick={onToggle}
        aria-label={expanded ? "Minimize sidebar" : "Expand sidebar"}
        title={expanded ? "Minimize" : "Expand"}
      >
        <span className="s1-side__icon"><ChevronsIcon collapsed={!expanded} /></span>
        <span className="s1-side__label">Collapse</span>
      </button>
    </aside>
  );
}

/* ========================= top row: ⋯ More actions ========================= */

function TopRow({
  onReset,
  assistantOpen,
  onToggleAssistant,
  assistantPanelId,
  askRef,
  moreOpen,
  onMoreOpenChange,
  searchOpen,
  onOpenSearch,
  searchRef,
}: {
  onReset?: () => void;
  assistantOpen: boolean;
  onToggleAssistant: () => void;
  assistantPanelId: string;
  askRef: RefObject<HTMLButtonElement | null>;
  moreOpen: boolean;
  onMoreOpenChange: (open: boolean) => void;
  searchOpen: boolean;
  onOpenSearch: () => void;
  searchRef: RefObject<HTMLButtonElement | null>;
}) {
  const mac = useSyncExternalStore(noSubscribe, isMac, () => null);
  const entries: ActionMenuEntry[] = [];
  if (onReset) {
    entries.push({
      label: "Reset",
      danger: true,
      icon: <IconTrash size={16} />,
      action: () => {
        if (window.confirm("Reset the workspace to the start? This clears the current session.")) {
          onReset();
        }
      },
    });
  }
  return (
    <div className="s1-toprow">
      <button
        ref={searchRef}
        className="s1-toprow__search"
        type="button"
        aria-haspopup="dialog"
        aria-expanded={searchOpen}
        aria-keyshortcuts="Meta+K Control+K"
        onClick={onOpenSearch}
      >
        <IconSearch size={17} aria-hidden />
        <span className="s1-toprow__search-text">Search documents, facilities, pages</span>
        {mac === null ? null : <KeyHint className="s1-toprow__search-key">{mac ? "⌘K" : "Ctrl K"}</KeyHint>}
      </button>
      <button
        ref={askRef}
        className={`s1-toprow__ask${assistantOpen ? " is-on" : ""}`}
        type="button"
        aria-pressed={assistantOpen}
        aria-expanded={assistantOpen}
        aria-controls={assistantPanelId}
        onClick={onToggleAssistant}
      >
        <IconSparkle size={18} aria-hidden />
        Ask Sustentra
      </button>
      {entries.length ? <ActionMenu label="More actions" entries={entries} isOpen={moreOpen} onOpenChange={onMoreOpenChange} /> : null}
    </div>
  );
}

const noSubscribe = () => () => {};
/** Apple keyboards show ⌘K; everything else Ctrl K. */
function isMac(): boolean {
  const nav = navigator as Navigator & { userAgentData?: { platform?: string } };
  return /mac|iphone|ipad|ipod/i.test(nav.userAgentData?.platform || nav.platform || nav.userAgent);
}

/* ===================== engagement context bar (relocated, collapsed) ===================== */

function ContextBar({
  engagement,
  loading,
  expanded,
  onToggle,
  user,
  onSignOut,
  page,
  methodologyData,
}: {
  engagement: EngagementConfig;
  loading: boolean;
  expanded: boolean;
  onToggle: () => void;
  user?: WorkpaperUser;
  onSignOut?: () => void;
  page?: NavKey;
  methodologyData?: unknown;
}) {
  const assign = useAssignTask();
  const contextTitle = loading ? { title: "Loading…", sub: "" } : contextBarTitle(engagement);
  const detail = (value: string) => (loading ? "—" : value);
  const boundaryApproach = useBoundaryApproach(engagement.engagementId, expanded, page, methodologyData);
  return (
    <div className={`s1-ctx${expanded ? " s1-ctx--open" : ""}`}>
      <div className="s1-ctx__bar">
        {/* Two looks only: the client, then everything else in the small secondary style. */}
        <button className="s1-ctx__summary" type="button" onClick={onToggle} aria-expanded={expanded}>
          <span className="s1-ctx__client" title={contextTitle.title}>
            {contextTitle.title}
          </span>
          <span className="s1-ctx__meta">
            {contextTitle.sub ? (
              <span className="s1-ctx__id" title={contextTitle.sub}>
                {contextTitle.sub}
              </span>
            ) : null}
            <span className="s1-ctx__hint">
              {expanded ? "Hide details" : "Details"}
              <ChevronDown className={`s1-ctx__chev${expanded ? " is-open" : ""}`} aria-hidden />
            </span>
          </span>
        </button>
        {/* Activity log and Glossary live in the sidebar only. */}
        {user || (assign && engagement.engagementId) ? (
          <div className="s1-ctx__actions">
            {assign && engagement.engagementId ? (
              <button
                className="s1-linklike"
                type="button"
                onClick={() =>
                  assign({
                    kind: "Engagement",
                    label: contextTitle.title,
                    target: { kind: "engagement" },
                    title: `Review engagement: ${engagement.clientName?.trim() || engagement.engagementName?.trim() || "this engagement"}`,
                  })
                }
              >
                Assign engagement
              </button>
            ) : null}
            {user ? (
            <div className="s1-ctx__user" aria-label="Signed in">
              {user.orgId ? (
                <NotificationBell orgId={user.orgId} tasksHref={user.orgSlug ? `/org/${user.orgSlug}/tasks` : "/"} />
              ) : null}
              {user.orgSlug && user.role !== "provider_admin" ? (
                <Link className="s1-linklike" href={`/org/${user.orgSlug}/tasks`}>
                  My tasks
                </Link>
              ) : null}
              <span className="s1-ctx__user-name" title={user.email}>
                {user.firstName || user.email}
              </span>
              <span className="s1-muted s1-ctx__user-role">{ROLE_LABEL[user.role]}</span>
              {user.role === "org_admin" && user.orgSlug ? (
                <Link className="s1-linklike" href={`/org/${user.orgSlug}`}>
                  Admin
                </Link>
              ) : null}
              {user.role === "org_admin" && user.orgSlug ? (
                <Link className="s1-linklike" href={`/org/${user.orgSlug}/admin/people?add=1`}>
                  Add people
                </Link>
              ) : null}
              {user.role === "provider_admin" ? (
                <Link className="s1-linklike" href="/provider-admin/orgs">
                  Organizations
                </Link>
              ) : null}
              {onSignOut ? (
                <button className="s1-linklike" type="button" onClick={onSignOut}>
                  Sign out
                </button>
              ) : null}
            </div>
            ) : null}
          </div>
        ) : null}
      </div>
      {expanded ? (
        <div className="s1-ctx__details">
          <CtxItem label="Engagement ID" value={detail(engagement.engagementId)} />
          <CtxItem
            label="Reporting period"
            value={detail(formatReportingPeriod(engagement.reportingPeriod.start, engagement.reportingPeriod.end))}
          />
          <CtxItem label="Regulation" value={detail(engagement.regulation)} />
          <CtxItem label="Assurance level" value={detail(engagement.assuranceLevel)} />
          <CtxItem label="Organizational boundary approach" value={detail(boundaryApproach)} />
        </div>
      ) : null}
    </div>
  );
}

/** The approach accepted on Methodology review, read only while the Details are open, and again on each change of page
 *  (it is accepted on one of them). */
function useBoundaryApproach(engagementId: string, open: boolean, page?: NavKey, methodologyData?: unknown): string {
  const [answer, setAnswer] = useState<{ id: string; value: string } | null>(null);
  useEffect(() => {
    if (!open || !engagementId) return;
    let live = true;
    const show = (value: string) => {
      if (live) setAnswer({ id: engagementId, value });
    };
    getBoundaryApproach(engagementId)
      .then((approach) => show(approach || "Not set"))
      // A server without the route (the demo) has no accepted approach to show.
      .catch((error: unknown) => show(error instanceof ApiError && error.status === 404 ? "Not set" : "Couldn't load"));
    return () => {
      live = false;
    };
  }, [engagementId, open, page, methodologyData]);
  if (!engagementId) return "Not set";
  return answer?.id === engagementId ? answer.value : "—";
}

/** What the context bar leads with. The company when it is set; otherwise the
 *  engagement name, labelled so it is not mistaken for the company, or "Company not
 *  set". The second line never repeats the first and is never empty. */
export function contextBarTitle(engagement: EngagementConfig): { title: string; sub: string } {
  const company = engagement.clientName?.trim();
  const name = engagement.engagementName?.trim();
  if (company) return { title: company, sub: name || engagement.engagementId || "" };
  if (name) return { title: `Engagement: ${name}`, sub: "" };
  return { title: "Company not set", sub: engagement.engagementId || "" };
}

function CtxItem({ label, value }: { label: string; value: string }) {
  return (
    <div className="s1-ctx__item">
      <div className="s1-label">{label}</div>
      <div className="s1-value">{value}</div>
    </div>
  );
}

/* =============================== icons =============================== */

function ChevronsIcon({ collapsed }: { collapsed: boolean }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      {collapsed ? <path d="m9 6 6 6-6 6M4 6l6 6-6 6" /> : <path d="m15 6-6 6 6 6M20 6l-6 6 6 6" />}
    </svg>
  );
}


function ActivityIcon() {
  return (
    <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <defs>
        <mask id="s1-nav-clock" maskUnits="userSpaceOnUse" x="0" y="0" width="24" height="24">
          <rect width="24" height="24" fill="#fff" />
          <path d="M12 7.5V12l3 2" stroke="#000" strokeWidth="2.3" strokeLinecap="round" strokeLinejoin="round" fill="none" />
        </mask>
      </defs>
      <g mask="url(#s1-nav-clock)">
        <circle cx="12" cy="12" r="9.5" fill="currentColor" />
      </g>
    </svg>
  );
}

function GlossaryIcon() {
  return (
    <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <defs>
        <mask id="s1-nav-book" maskUnits="userSpaceOnUse" x="0" y="0" width="24" height="24">
          <rect width="24" height="24" fill="#fff" />
          <path d="M9 7.5h6" stroke="#000" strokeWidth="2.3" strokeLinecap="round" strokeLinejoin="round" fill="none" />
        </mask>
      </defs>
      <g mask="url(#s1-nav-book)">
        <path d="M6.5 2.5H19a1 1 0 0 1 1 1V18H6.5a1.5 1.5 0 0 0 0 3H20v.5a1 1 0 0 1-1 1H6.5A2.5 2.5 0 0 1 4 20V5a2.5 2.5 0 0 1 2.5-2.5z" fill="currentColor" />
        <rect x="5" y="18" width="15" height="3" rx="1.5" fill="currentColor" fillOpacity=".38" />
      </g>
    </svg>
  );
}

function NavIcon({ nav }: { nav: NavKey }) {
  switch (nav) {
    case "dashboard":
      return (
        <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
          <rect x="3" y="3" width="8" height="8" rx="2.6" fill="currentColor" />
          <rect x="13" y="3" width="8" height="8" rx="2.6" fill="currentColor" fillOpacity=".38" />
          <rect x="3" y="13" width="8" height="8" rx="2.6" fill="currentColor" fillOpacity=".38" />
          <rect x="13" y="13" width="8" height="8" rx="2.6" fill="currentColor" />
        </svg>
      );
    case "setup":
      return (
        <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
          <rect x="3" y="6" width="18" height="2.6" rx="1.3" fill="currentColor" fillOpacity=".38" />
          <rect x="3" y="15.4" width="18" height="2.6" rx="1.3" fill="currentColor" fillOpacity=".38" />
          <circle cx="15.5" cy="7.3" r="3.4" fill="currentColor" />
          <circle cx="8.5" cy="16.7" r="3.4" fill="currentColor" />
        </svg>
      );
    case "upload":
      return (
        <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
          <path d="M3 13.5a1.5 1.5 0 0 1 3 0V18h12v-4.5a1.5 1.5 0 0 1 3 0v5A2.5 2.5 0 0 1 18.5 21h-13A2.5 2.5 0 0 1 3 18.5z" fill="currentColor" fillOpacity=".38" />
          <path d="M11 3.6a1.4 1.4 0 0 1 2 0l4.2 4.2c.9.9.3 2.2-.9 2.2H14v4.5a2 2 0 0 1-4 0V10H7.7c-1.2 0-1.8-1.3-.9-2.2z" fill="currentColor" />
        </svg>
      );
    case "evidence":
      return (
        <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
          <defs>
            <mask id="s1-nav-doc" maskUnits="userSpaceOnUse" x="0" y="0" width="24" height="24">
              <rect width="24" height="24" fill="#fff" />
              <path d="M8.5 13h7M8.5 17h4.5" stroke="#000" strokeWidth="2.3" strokeLinecap="round" strokeLinejoin="round" fill="none" />
            </mask>
          </defs>
          <g mask="url(#s1-nav-doc)">
            <path d="M6.5 2H14v4a2.5 2.5 0 0 0 2.5 2.5H20v11A2.5 2.5 0 0 1 17.5 22h-11A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z" fill="currentColor" />
            <path d="M15.5 2.4L19.6 6.5H16.5a1 1 0 0 1-1-1z" fill="currentColor" fillOpacity=".38" />
          </g>
        </svg>
      );
    case "requests":
      return (
        <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
          <path d="M6.3 3.5h11.4a2 2 0 0 1 1.9 1.4L21 9.5H3l1.4-4.6a2 2 0 0 1 1.9-1.4z" fill="currentColor" fillOpacity=".38" />
          <path d="M2.5 11h5.2a1 1 0 0 1 .9.6l.7 1.4a1 1 0 0 0 .9.6h3.6a1 1 0 0 0 .9-.6l.7-1.4a1 1 0 0 1 .9-.6h5.2v7.5A2.5 2.5 0 0 1 19 21H5a2.5 2.5 0 0 1-2.5-2.5z" fill="currentColor" />
        </svg>
      );
    case "coverage":
      return (
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M12 3.2 5 6v5.2c0 4.3 2.9 7.2 7 8.6 4.1-1.4 7-4.3 7-8.6V6z" />
          <path d="m9 12 2.1 2.1L15.2 10" />
        </svg>
      );
    case "methodology":
      return (
        <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
          <defs>
            <mask id="s1-nav-clip" maskUnits="userSpaceOnUse" x="0" y="0" width="24" height="24">
              <rect width="24" height="24" fill="#fff" />
              <path d="M8.5 13.5l2.5 2.5 4.5-5" stroke="#000" strokeWidth="2.3" strokeLinecap="round" strokeLinejoin="round" fill="none" />
            </mask>
          </defs>
          <g mask="url(#s1-nav-clip)">
            <rect x="4" y="4" width="16" height="18" rx="3" fill="currentColor" />
            <rect x="8" y="2" width="8" height="4.5" rx="1.8" fill="currentColor" fillOpacity=".38" />
          </g>
        </svg>
      );
    case "results":
      return (
        <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
          <rect x="3.5" y="12" width="4.6" height="9" rx="1.8" fill="currentColor" fillOpacity=".38" />
          <rect x="9.7" y="4" width="4.6" height="17" rx="1.8" fill="currentColor" />
          <rect x="15.9" y="8.5" width="4.6" height="12.5" rx="1.8" fill="currentColor" fillOpacity=".38" />
        </svg>
      );
    case "output":
      return (
        <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
          <defs>
            <mask id="s1-nav-out" maskUnits="userSpaceOnUse" x="0" y="0" width="24" height="24">
              <rect width="24" height="24" fill="#fff" />
              <path d="M12 11v6M9.5 14.5L12 17l2.5-2.5" stroke="#000" strokeWidth="2.3" strokeLinecap="round" strokeLinejoin="round" fill="none" />
            </mask>
          </defs>
          <g mask="url(#s1-nav-out)">
            <path d="M6.5 2H14v4a2.5 2.5 0 0 0 2.5 2.5H20v11A2.5 2.5 0 0 1 17.5 22h-11A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z" fill="currentColor" />
            <path d="M15.5 2.4L19.6 6.5H16.5a1 1 0 0 1-1-1z" fill="currentColor" fillOpacity=".38" />
          </g>
        </svg>
      );
  }
}
