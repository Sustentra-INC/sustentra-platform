"use client";

import { useEffect, useState } from "react";

import { listNotifications, readAllNotifications, readNotification, type PortalNotification } from "./api";
import { messageTime } from "./format";
import { PORTAL_TEXT } from "./text";
import styles from "./portal.module.css";

type State = "failed" | { items: PortalNotification[]; unreadCount: number } | null;

export function Notifications({ onOpen }: { onOpen: (engagementId: string, askId: string | null) => void }) {
  const [state, setState] = useState<State>(null);
  const [open, setOpen] = useState(false);
  const [round, setRound] = useState(0);

  useEffect(() => {
    let on = true;
    listNotifications()
      .then((r) => on && setState(r))
      .catch(() => on && setState("failed"));
    return () => {
      on = false;
    };
  }, [round]);

  const list = state && state !== "failed" ? state : null;
  const reload = () => setRound((n) => n + 1);

  return (
    <div
      className={styles.bell}
      onKeyDown={(e) => e.key === "Escape" && setOpen(false)}
    >
      <button
        type="button"
        className="s1-button s1-button--compact"
        aria-expanded={open}
        onClick={() => {
          if (!open) reload();
          setOpen(!open);
        }}
      >
        {list?.unreadCount ? PORTAL_TEXT.notificationsUnread(list.unreadCount) : PORTAL_TEXT.notifications}
      </button>
      {open ? (
        <div className={styles.bellPanel}>
          {state === "failed" ? (
            <p className="s1-field-error" role="alert">
              {PORTAL_TEXT.notificationsFailed}{" "}
              <button type="button" className="s1-linklike" onClick={reload}>
                {PORTAL_TEXT.tryAgain}
              </button>
            </p>
          ) : !list ? (
            <p className={styles.meta}>{PORTAL_TEXT.loading}</p>
          ) : !list.items.length ? (
            <p className={styles.meta}>{PORTAL_TEXT.noNotifications}</p>
          ) : (
            <>
              {list.unreadCount ? (
                <button type="button" className="s1-linklike" onClick={() => void readAllNotifications().then(reload, reload)}>
                  {PORTAL_TEXT.markAllRead}
                </button>
              ) : null}
              <ul className={styles.rows}>
                {list.items.map((n) => (
                  <li key={n.id}>
                    <button
                      type="button"
                      className={styles.row}
                      onClick={() => {
                        setOpen(false);
                        if (!n.readAt) void readNotification(n.id).then(reload, () => {});
                        onOpen(n.engagementId, n.askId);
                      }}
                    >
                      <span className={styles.rowMain}>
                        <span className={`${styles.wrap}${n.readAt ? "" : ` ${styles.unread}`}`}>{n.title}</span>
                        <span className={styles.meta}>{messageTime(n.createdAt)}</span>
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>
      ) : null}
    </div>
  );
}
