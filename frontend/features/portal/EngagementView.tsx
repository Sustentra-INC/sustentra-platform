"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { Composer } from "./Composer";
import { Conversation } from "./Conversation";
import { RequestList, requestTitle, typeLabel, type LastBy } from "./RequestList";
import { UploadArea } from "./UploadArea";
import { codeOf, getThread, listRequests, type PortalEngagement, type PortalGroup, type PortalThread } from "./api";
import { PORTAL_TEXT } from "./text";
import styles from "./portal.module.css";

/** Threads read at once to learn whose message is last (the list does not say). */
const READS_AT_ONCE = 4;

/** Whose message is last; a system line is not a message, and the request itself is the team's. */
export function lastByOf(thread: PortalThread): LastBy[string] {
  const last = thread.replies.filter((r) => r.kind !== "system").at(-1);
  return { kind: last?.kind === "client" ? "client" : "team", name: last?.authorName ?? null };
}

export function EngagementView({
  engagement,
  refresh,
  selected,
  onSelect,
  onRefused,
}: {
  engagement: PortalEngagement;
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
      setLastBy(Object.fromEntries(requests.filter((r) => r.replyCount === 0).map((r) => [r.id, { kind: "team" as const, name: null }])));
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

  const request = Array.isArray(groups) ? (groups.flatMap((g) => g.requests).find((r) => r.id === selected) ?? null) : null;

  return (
    <>
      <UploadArea engagement={engagement} onRefused={onRefused} />
      <div className={`${styles.columns}${selected ? ` ${styles.hasOpen}` : ""}`}>
        <nav className={styles.list} aria-label={PORTAL_TEXT.title}>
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
            <RequestList groups={groups} lastBy={lastBy} selected={selected} auditor={engagement.auditorName} onSelect={onSelect} />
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
              <OpenRequest
                key={selected}
                engagement={engagement}
                askId={selected}
                refresh={refresh}
                onRead={note}
                onSent={() => setRound((n) => n + 1)}
                onRefused={onRefused}
              />
            </>
          ) : (
            <p className={styles.note}>{PORTAL_TEXT.chooseRequest}</p>
          )}
        </section>
      </div>
    </>
  );
}

function OpenRequest({
  engagement,
  askId,
  refresh,
  onRead,
  onSent,
  onRefused,
}: {
  engagement: PortalEngagement;
  askId: string;
  refresh: number;
  onRead: (id: string, thread: PortalThread) => void;
  onSent: () => void;
  onRefused: (error: unknown) => void;
}) {
  const [thread, setThread] = useState<PortalThread | "failed" | "gone" | null>(null);
  const [round, setRound] = useState(0);
  const onSentRef = useRef(onSent);
  useEffect(() => {
    onSentRef.current = onSent;
  });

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
  }, [engagement.id, askId, round, refresh, onRead, onRefused]);

  if (thread === null) return <p className={styles.note}>{PORTAL_TEXT.loading}</p>;
  if (thread === "gone") return <p className={styles.note}>{PORTAL_TEXT.requestGone}</p>;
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
  const reread = () => setRound((n) => n + 1);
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
        <p className="s1-reqthread__closed">{closed}</p>
      ) : (
        <Composer
          engagementId={engagement.id}
          askId={askId}
          onSent={() => {
            reread();
            onSentRef.current();
          }}
          onRefused={(error) => {
            // The server may have taken it (or the request changed): show what it holds now.
            reread();
            onRefused(error);
          }}
        />
      )}
    </div>
  );
}
