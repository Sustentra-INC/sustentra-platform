"use client";

import { useCallback, useEffect, useState } from "react";

import { Composer } from "./Composer";
import { Conversation } from "./Conversation";
import { RequestList, requestTitle, typeLabel, type LastBy } from "./RequestList";
import { UploadArea } from "./UploadArea";
import { DocumentRows, OpenDocument } from "./Documents";
import type { PortalStore } from "./store";
import { codeOf, getThread, listDocuments, listRequests, type PortalDocument, type PortalEngagement, type PortalGroup, type PortalThread } from "./api";
import { PORTAL_TEXT } from "./text";
import styles from "./portal.module.css";

/** Threads read at once to learn whose message is last (the list does not say). */
const READS_AT_ONCE = 4;

/** Whose message is last; a system line is not a message, and the request itself is the team's. */
export function lastByOf(thread: PortalThread): LastBy[string] {
  const last = thread.replies.filter((r) => r.kind !== "system").at(-1);
  return { kind: last?.kind === "client" ? "client" : "team", name: last?.authorName ?? null, mine: Boolean(last?.mine) };
}

export function EngagementView({
  engagement,
  store,
  refresh,
  selected,
  onSelect,
  onRefused,
}: {
  engagement: PortalEngagement;
  store: PortalStore;
  /** Changes when the lists are to be read again (a notification was opened). */
  refresh: number;
  selected: string | null;
  onSelect: (id: string | null) => void;
  onRefused: (error: unknown) => void;
}) {
  const [groups, setGroups] = useState<PortalGroup[] | "failed" | null>(null);
  const [lastBy, setLastBy] = useState<LastBy>({});
  const [round, setRound] = useState(0);
  const note = useCallback((id: string, thread: PortalThread) => setLastBy((now) => ({ ...now, [id]: lastByOf(thread) })), []);

  // A reply that got through is the last message, wherever the client is by then.
  useEffect(
    () =>
      store.onSent((draft, reply) => {
        if (draft.engagementId === engagement.id)
          setLastBy((now) => ({ ...now, [draft.askId]: { kind: "client", name: reply.authorName, mine: true } }));
      }),
    [store, engagement.id]
  );

  useEffect(() => {
    let on = true;
    (async () => {
      let found: PortalGroup[];
      try {
        found = await listRequests(engagement.id);
      } catch (error) {
        if (!on) return;
        setGroups("failed");
        onRefused(error);
        return;
      }
      if (!on) return;
      setGroups(found);
      const requests = found.flatMap((g) => g.requests);
      setLastBy(Object.fromEntries(requests.filter((r) => r.replyCount === 0).map((r) => [r.id, { kind: "team" as const, name: null, mine: false }])));
      const queue = requests.filter((r) => r.replyCount > 0);
      const read = async () => {
        for (let next = queue.shift(); next && on; next = queue.shift()) {
          try {
            const thread = await getThread(engagement.id, next.id);
            if (on) note(next.id, thread);
          } catch {
            // Unknown stays unknown: the row says nothing about the last message.
          }
        }
      };
      await Promise.all(Array.from({ length: READS_AT_ONCE }, read));
    })();
    return () => {
      on = false;
    };
  }, [engagement.id, round, refresh, onRefused, note]);

  // The documents asked for. Read again after a file arrives or is refused (the document may be gone).
  const [documents, setDocuments] = useState<PortalDocument[] | "failed" | null>(null);
  const settled = store.itemsOf(engagement.id).filter((i) => i.state !== "waiting").length;
  useEffect(() => {
    let on = true;
    listDocuments(engagement.id)
      .then((found) => on && setDocuments(found))
      .catch((error) => {
        if (!on) return;
        // A list already on the page stays; one never read is never shown as empty.
        setDocuments((now) => (Array.isArray(now) ? now : "failed"));
        onRefused(error);
      });
    return () => {
      on = false;
    };
  }, [engagement.id, round, refresh, settled, onRefused]);

  const lineId = lineOf(selected);
  const asked = Array.isArray(documents) ? documents : [];
  const notIn = new Set(store.failedUploads().flatMap((u) => (u.engagementId === engagement.id && u.lineId ? [u.lineId] : [])));

  const request = Array.isArray(groups) ? (groups.flatMap((g) => g.requests).find((r) => r.id === selected) ?? null) : null;

  return (
    <>
      <UploadArea engagement={engagement} store={store} onRefused={onRefused} />
      <div className={`${styles.columns}${selected ? ` ${styles.hasOpen}` : ""}`}>
        <nav className={styles.list} aria-label={PORTAL_TEXT.title}>
          {documents === "failed" ? (
            <p className={styles.note} role="alert">
              {PORTAL_TEXT.documentsFailed}{" "}
              <button
                type="button"
                className="s1-linklike"
                onClick={() => {
                  setDocuments(null);
                  setRound((n) => n + 1);
                }}
              >
                {PORTAL_TEXT.tryAgain}
              </button>
            </p>
          ) : asked.length ? (
            <DocumentRows documents={asked} failed={notIn} selected={lineId} onSelect={(id) => onSelect(documentKey(id))} />
          ) : null}
          {groups === null ? (
            <p className={styles.note}>{PORTAL_TEXT.loading}</p>
          ) : groups === "failed" ? (
            <p className={styles.note} role="alert">
              {PORTAL_TEXT.requestsFailed}{" "}
              <button
                type="button"
                className="s1-linklike"
                onClick={() => {
                  setGroups(null);
                  setRound((n) => n + 1);
                }}
              >
                {PORTAL_TEXT.tryAgain}
              </button>
            </p>
          ) : (
            <RequestList groups={groups} lastBy={lastBy} failed={new Set(store.failedDrafts().filter((d) => d.engagementId === engagement.id).map((d) => d.askId))} selected={selected} auditor={engagement.auditorName} onSelect={onSelect} />
          )}
        </nav>
        <section className={styles.detail}>
          {selected ? (
            <>
              <button type="button" className={`s1-linklike ${styles.back}`} onClick={() => onSelect(null)}>
                {PORTAL_TEXT.back}
              </button>
              {request ? (
                <header className={styles.detailHead}>
                  <span className={styles.meta}>
                    {[PORTAL_TEXT.requestNumber(request.requestNumber ?? 0), typeLabel(request.type)].filter(Boolean).join(" · ")}
                  </span>
                  <h2 className={styles.wrap}>{requestTitle(request)}</h2>
                </header>
              ) : null}
              {lineId ? null : (
              <OpenRequest
                key={selected}
                engagement={engagement}
                store={store}
                title={request ? requestTitle(request) : ""}
                askId={selected}
                refresh={refresh}
                onRead={note}
                onRefused={onRefused}
              />
              )}
              {!lineId ? null : documents === null ? (
                <p className={styles.note}>{PORTAL_TEXT.loading}</p>
              ) : documents === "failed" ? (
                <p className={styles.note}>{PORTAL_TEXT.documentsFailed}</p>
              ) : (
                <OpenDocument
                  key={lineId}
                  engagement={engagement}
                  store={store}
                  lineId={lineId}
                  document={documents.find((d) => d.id === lineId) ?? null}
                  onRefused={onRefused}
                />
              )}
            </>
          ) : (
            <p className={styles.note}>{PORTAL_TEXT.chooseRequest}</p>
          )}
        </section>
      </div>
    </>
  );
}

/** What is open is a request's id, or a document's behind this prefix (the address's `ask`). */
export const documentKey = (lineId: string) => `doc:${lineId}`;
export const lineOf = (selected: string | null) => (selected?.startsWith("doc:") ? selected.slice(4) : null);

function OpenRequest({
  engagement,
  store,
  title,
  askId,
  refresh,
  onRead,
  onRefused,
}: {
  engagement: PortalEngagement;
  store: PortalStore;
  title: string;
  askId: string;
  refresh: number;
  onRead: (id: string, thread: PortalThread) => void;
  onRefused: (error: unknown) => void;
}) {
  const [thread, setThread] = useState<PortalThread | "failed" | "gone" | null>(null);
  const [round, setRound] = useState(0);
  const draft = store.draftOf(engagement.id, askId);

  useEffect(() => {
    let on = true;
    getThread(engagement.id, askId)
      .then((found) => {
        if (!on) return;
        setThread(found);
        onRead(askId, found);
      })
      .catch((error) => {
        if (!on) return;
        // A conversation already on the page stays when a later read of it fails.
        setThread((now) => (codeOf(error) === "request_not_found" ? "gone" : now && now !== "failed" ? now : "failed"));
        onRefused(error);
      });
    return () => {
      on = false;
    };
  }, [engagement.id, askId, round, refresh, draft.rev, onRead, onRefused]);

  if (thread === null) return <p className={styles.note}>{PORTAL_TEXT.loading}</p>;
  const unsent = draft.failed || draft.text.trim() !== "" || draft.files.length > 0;
  /** A reply with nowhere to go: what was typed, and a way to let it go. */
  const stranded = unsent ? (
    <span className={`s1-field-error ${styles.wrap}`} role="alert">
      {[...draft.problems, draft.text, ...draft.files.map((f) => f.name)].join(" ")}{" "}
      <button
        type="button"
        className="s1-button s1-button--compact"
        aria-label={PORTAL_TEXT.removeFile(title || PORTAL_TEXT.replyLabel)}
        onClick={() => store.dismiss(engagement.id, askId)}
      >
        ×
      </button>
    </span>
  ) : null;
  if (thread === "gone")
    return (
      <p className={styles.note}>
        {PORTAL_TEXT.requestGone} {stranded}
      </p>
    );
  if (thread === "failed")
    return (
      <p className={styles.note} role="alert">
        {PORTAL_TEXT.threadFailed}{" "}
        <button
          type="button"
          className="s1-linklike"
          onClick={() => {
            setThread(null);
            setRound((n) => n + 1);
          }}
        >
          {PORTAL_TEXT.tryAgain}
        </button>
      </p>
    );

  const closed =
    engagement.status === "archived" ? PORTAL_TEXT.archived : thread.request.status === "withdrawn" ? PORTAL_TEXT.withdrawn : null;
  return (
    <div className="s1-reqthread">
      <Conversation
        engagementId={engagement.id}
        askId={askId}
        thread={thread}
        auditor={engagement.auditorName}
        onRefused={onRefused}
      />
      {closed ? (
        <div className="s1-reqthread__closed">
          <span>{closed}</span>
          {stranded}
        </div>
      ) : (
        <Composer store={store} draft={draft} about={{ engagementName: engagement.name, title }} onRefused={onRefused} />
      )}
    </div>
  );
}
