"use client";

import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";

import { ApiError } from "../../lib/api";
import { loginUrlFor } from "../../lib/realm-cookie";
import { PORTAL_PATH } from "../../lib/portal-path";
import { logout } from "../auth/api";
import { lastRealm } from "../auth/lastRealm";
import { Dropdown } from "../s1/components/Dropdown";
import { codeOf, listEngagements, type PortalEngagement } from "./api";
import { Notifications } from "./Notifications";
import { documentKey, EngagementView } from "./EngagementView";
import { periodText } from "./format";
import { createStore, draftKey } from "./store";
import { Dialog } from "../s1/components/Dialog";
import { PORTAL_TEXT } from "./text";
import styles from "./portal.module.css";

const go = (path: string) => window.location.assign(path);

/** The portal. It has no auditor action in it and calls only the portal routes (and sign-out). */
export function PortalApp({
  email,
  initialEngagementId,
  initialAskId,
  navigate = go,
}: {
  email: string;
  initialEngagementId: string | null;
  initialAskId: string | null;
  /** Injectable for tests. */
  navigate?: (path: string) => void;
}) {
  const [engagements, setEngagements] = useState<PortalEngagement[] | "failed" | null>(null);
  const [chosen, setChosen] = useState({ e: initialEngagementId, ask: initialAskId, round: 0 });
  const [lost, setLost] = useState(false);
  const [round, setRound] = useState(0);
  // Someone else's session now: the server decides again where this browser belongs.
  const [store] = useState(() => createStore(email, () => navigate(PORTAL_PATH)));
  const [leaving, setLeaving] = useState(false);
  useSyncExternalStore(store.subscribe, store.version, () => 0);
  const chosenRef = useRef(chosen);
  useEffect(() => {
    chosenRef.current = chosen;
  });

  const signIn = useCallback(() => {
    const realm = lastRealm();
    const { e, ask } = chosenRef.current;
    const query = new URLSearchParams();
    if (e) query.set("e", e);
    if (ask) query.set("ask", ask);
    const next = query.size ? `${PORTAL_PATH}?${query}` : PORTAL_PATH;
    store.leave(); // what is typed is kept in this tab and comes back after signing in
    navigate(loginUrlFor(realm?.kind === "org" ? realm : null, next));
  }, [navigate, store]);

  /** A refused call: signed out, not a client's session any more, or access to the engagement removed. */
  const refused = useCallback(
    (error: unknown) => {
      if (!(error instanceof ApiError)) return;
      if (error.status === 401) return signIn();
      // The portal's answer to someone who is not a client (another account signed in in this browser).
      if (codeOf(error) === "not_found") {
        store.clear(); // what this client typed is not for the next person
        return navigate("/");
      }
      if (codeOf(error) === "engagement_not_found") {
        setLost(true);
        setRound((n) => n + 1);
      }
    },
    [navigate, signIn, store]
  );

  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => {
      if (store.unsaved()) event.preventDefault();
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [store]);

  useEffect(() => {
    let on = true;
    listEngagements()
      .then((items) => {
        if (!on) return;
        const wanted = chosenRef.current.e;
        const found = items.find((i) => i.id === wanted);
        if (wanted && !found) setLost(true);
        // From here on the shown engagement is named. A request is only ever opened in the engagement it came with.
        setChosen((now) => ({
          e: (found ?? items[0])?.id ?? null,
          ask: found && now.e === found.id ? now.ask : null,
          round: now.round,
        }));
        setEngagements(items);
      })
      .catch((error) => {
        if (!on) return;
        setEngagements("failed");
        refused(error);
      });
    return () => {
      on = false;
    };
  }, [round, refused]);

  // Restored from the browser's back/forward cache (Back after signing out): reload, so the server checks again.
  useEffect(() => {
    const onShow = (event: PageTransitionEvent) => {
      if (event.persisted) window.location.reload();
    };
    window.addEventListener("pageshow", onShow);
    return () => window.removeEventListener("pageshow", onShow);
  }, []);

  const list = Array.isArray(engagements) ? engagements : null;
  const engagement = list ? (list.find((i) => i.id === chosen.e) ?? list[0] ?? null) : null;

  // The address keeps what is open, so a reload or a sign-in returns to it.
  useEffect(() => {
    if (!engagement) return;
    const query = new URLSearchParams({ e: engagement.id });
    if (chosen.ask) query.set("ask", chosen.ask);
    window.history.replaceState(window.history.state, "", `${PORTAL_PATH}?${query}`);
  }, [engagement, chosen.ask]);

  // Sends that failed on a screen the client is not looking at, and anything left for an engagement no longer theirs.
  const openKey = engagement && chosen.ask ? draftKey(engagement.id, chosen.ask) : null;
  const mine = (id: string) => Boolean(list?.some((i) => i.id === id));
  const elsewhere = list
    ? [
        ...store
          .unsentDrafts()
          .filter((d) => (d.failed || !mine(d.engagementId)) && draftKey(d.engagementId, d.askId) !== openKey)
          .map((d) => ({
            key: draftKey(d.engagementId, d.askId),
            e: d.engagementId,
            ask: d.askId as string | null,
            text: `${d.engagementId === engagement?.id ? "" : `${d.engagementName} · `}${d.title}: ${d.problems.join(" ") || PORTAL_TEXT.noAccess}`,
            dismiss: d.final || !mine(d.engagementId) ? () => store.dismiss(d.engagementId, d.askId) : null,
          })),
        ...store
          .failedUploads()
          // Shown where it happened while that is on screen: the general upload, or the open document.
          .filter((u) => u.engagementId !== engagement?.id || (u.lineId !== null && chosen.ask !== documentKey(u.lineId)))
          .map((u) => ({
            key: u.item.id,
            e: u.engagementId,
            ask: u.lineId ? documentKey(u.lineId) : null,
            text: `${u.engagementId === engagement?.id ? "" : `${u.engagementName} · `}${u.lineTitle ? `${u.lineTitle} · ` : ""}${u.item.name}: ${PORTAL_TEXT.notUploaded}. ${u.item.problem}`,
            dismiss: mine(u.engagementId) && !u.item.refused ? null : () => store.dismissUpload(u.engagementId, u.lineId, u.item.id),
          })),
      ]
    : [];

  function signOut() {
    store.clear();
    void logout()
      .catch(() => {})
      .then(() => {
        const realm = lastRealm();
        navigate(loginUrlFor(realm?.kind === "org" ? realm : null, PORTAL_PATH));
      });
  }

  const select = useCallback((ask: string | null) => setChosen((now) => ({ ...now, ask })), []);

  return (
    <div className={`s1-app ${styles.page}`}>
      <header className={styles.header}>
        <div className={styles.titles}>
          <h1>{PORTAL_TEXT.title}</h1>
          {engagement ? (
            <span className={styles.meta}>
              {[engagement.clientName, engagement.name, periodText(engagement.periodStart, engagement.periodEnd), engagement.auditorName]
                .filter(Boolean)
                .join(" · ")}
            </span>
          ) : null}
        </div>
        <div className={styles.tools}>
          {list && list.length > 1 && engagement ? (
            <div className={styles.picker}>
              <Dropdown
                ariaLabel={PORTAL_TEXT.engagement}
                value={engagement.id}
                options={list.map((i) => ({ value: i.id, label: i.name, description: i.auditorName }))}
                onChange={(e) => {
                  setLost(false);
                  setChosen((now) => ({ e, ask: null, round: now.round + 1 }));
                }}
                descriptionInTrigger={false}
              />
            </div>
          ) : null}
          {list ? (
            <Notifications
              onOpen={(e, ask) => {
                setLost(false);
                setChosen((now) => ({ e, ask, round: now.round + 1 }));
                // Given after the page loaded: read the list again, which says if it is not theirs.
                if (!mine(e)) {
                  setEngagements(null);
                  setRound((n) => n + 1);
                }
              }}
            />
          ) : null}
          <span className={`${styles.meta} ${styles.email}`} title={email}>
            {email}
          </span>
          <button type="button" className="s1-linklike" onClick={() => (store.unsaved() ? setLeaving(true) : signOut())}>
            {PORTAL_TEXT.signOut}
          </button>
        </div>
      </header>
      <main className={styles.main}>
        {lost ? (
          <p className={styles.banner} role="alert">
            {PORTAL_TEXT.noAccess}
          </p>
        ) : null}
        {elsewhere.map((failed) => (
          <p key={failed.key} className={styles.banner} role="alert">
            {mine(failed.e) ? (
              <button
                type="button"
                className={`s1-linklike ${styles.wrap}`}
                onClick={() => setChosen((now) => ({ e: failed.e, ask: failed.ask, round: now.round + 1 }))}
              >
                {failed.text}
              </button>
            ) : (
              <span className={styles.wrap}>{failed.text}</span>
            )}
            {failed.dismiss ? (
              <button
                type="button"
                className="s1-button s1-button--compact"
                aria-label={PORTAL_TEXT.removeFile(failed.text)}
                onClick={failed.dismiss}
              >
                ×
              </button>
            ) : null}
          </p>
        ))}
        {engagements === null ? (
          <p className={styles.note}>{PORTAL_TEXT.loading}</p>
        ) : engagements === "failed" ? (
          <p className={styles.banner} role="alert">
            {PORTAL_TEXT.engagementsFailed}{" "}
            <button
              type="button"
              className="s1-linklike"
              onClick={() => {
                setEngagements(null);
                setRound((n) => n + 1);
              }}
            >
              {PORTAL_TEXT.tryAgain}
            </button>
          </p>
        ) : !engagement ? (
          <p className={styles.note}>{PORTAL_TEXT.noEngagements}</p>
        ) : (
          <EngagementView
            key={engagement.id}
            store={store}
            refresh={chosen.round}
            engagement={engagement}
            selected={chosen.ask}
            onSelect={select}
            onRefused={refused}
          />
        )}
      </main>
      {leaving ? (
        <Dialog title={PORTAL_TEXT.signOut} onClose={() => setLeaving(false)}>
          <p>{PORTAL_TEXT.unsentLost}</p>
          <div className="s1-modal__actions">
            <button type="button" className="s1-button" onClick={() => setLeaving(false)}>
              {PORTAL_TEXT.cancel}
            </button>
            <button type="button" className="s1-button s1-button--pri" onClick={signOut}>
              {PORTAL_TEXT.signOut}
            </button>
          </div>
        </Dialog>
      ) : null}
    </div>
  );
}
