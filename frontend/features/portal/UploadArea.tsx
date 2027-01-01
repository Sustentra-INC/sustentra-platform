"use client";

import { useEffect, useRef, useState } from "react";

import { UPLOAD_ACCEPT } from "../s1/constants/uploads";
import { markDone, newId, uploadFile, codeOf, type PortalEngagement } from "./api";
import { fileProblem, problemText } from "./files";
import { dayOf, periodText } from "./format";
import { PORTAL_TEXT } from "./text";
import styles from "./portal.module.css";

interface Item {
  id: string; // also the server's upload id: trying again stores no second copy
  file: File;
  state: "waiting" | "sent" | "failed";
  problem: string | null;
  /** The browser refused it: trying again cannot help. */
  refused: boolean;
}

/** Documents not tied to a request, and the Done button. */
export function UploadArea({ engagement, onRefused }: { engagement: PortalEngagement; onRefused: (error: unknown) => void }) {
  const [items, setItems] = useState<Item[]>([]);
  const [progress, setProgress] = useState<{ at: number; of: number } | null>(null);
  const [over, setOver] = useState(false);
  const [done, setDone] = useState<"idle" | "sending" | "sent" | "failed">("idle");
  const [doneAt, setDoneAt] = useState(engagement.lastDoneAt);
  const busy = useRef(false);
  const picker = useRef<HTMLInputElement>(null);
  const archived = engagement.status === "archived";

  useEffect(() => {
    if (!progress) return;
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [progress]);

  const patch = (id: string, change: Partial<Item>) =>
    setItems((now) => now.map((item) => (item.id === id ? { ...item, ...change } : item)));

  async function run(queue: Item[]) {
    if (busy.current || !queue.length) return;
    busy.current = true;
    setDone("idle");
    for (const [index, item] of queue.entries()) {
      setProgress({ at: index + 1, of: queue.length });
      patch(item.id, { state: "waiting", problem: null });
      try {
        await uploadFile(engagement.id, item.file, item.id);
        patch(item.id, { state: "sent" });
      } catch (error) {
        const problem = problemText(error);
        patch(item.id, { state: "failed", problem });
        onRefused(error);
        // Over the hourly limit, no access or a closed engagement: the rest would be refused the same way.
        if (["too_many_uploads", "engagement_not_found", "engagement_archived"].includes(codeOf(error) ?? "")) {
          for (const rest of queue.slice(index + 1)) patch(rest.id, { state: "failed", problem });
          break;
        }
      }
    }
    setProgress(null);
    busy.current = false;
  }

  function add(picked: File[]) {
    if (busy.current || archived) return;
    const added = picked.map((file): Item => {
      const problem = fileProblem(file);
      return { id: newId(), file, state: problem ? "failed" : "waiting", problem, refused: problem !== null };
    });
    setItems((now) => [...now, ...added]);
    void run(added.filter((i) => !i.refused));
  }

  async function finish() {
    setDone("sending");
    try {
      const answer = await markDone(engagement.id);
      setDoneAt(answer.doneAt);
      setDone("sent");
    } catch (error) {
      setDone("failed");
      onRefused(error);
    }
  }

  const retry = items.filter((i) => i.state === "failed" && !i.refused);

  return (
    <section className={styles.upload}>
      <p className={styles.intro}>
        {PORTAL_TEXT.intro(engagement.auditorName, engagement.clientName ?? engagement.name, periodText(engagement.periodStart, engagement.periodEnd))}
      </p>
      {archived ? (
        <p className={styles.note}>{PORTAL_TEXT.archived}</p>
      ) : (
        <div
          className={`${styles.drop}${over ? ` ${styles.dropOver}` : ""}`}
          data-testid="drop-area"
          onDragOver={(e) => {
            e.preventDefault();
            setOver(true);
          }}
          onDragLeave={() => setOver(false)}
          onDrop={(e) => {
            e.preventDefault();
            setOver(false);
            add(Array.from(e.dataTransfer.files));
          }}
        >
          <input
            ref={picker}
            type="file"
            multiple
            hidden
            accept={UPLOAD_ACCEPT}
            data-testid="upload-files"
            onChange={(e) => {
              add(Array.from(e.target.files ?? []));
              e.target.value = "";
            }}
          />
          <button type="button" className="s1-button" disabled={progress !== null} onClick={() => picker.current?.click()}>
            {PORTAL_TEXT.chooseFiles}
          </button>
        </div>
      )}
      {progress ? (
        <p className={styles.note} role="status">
          {PORTAL_TEXT.uploading(progress.at, progress.of)}
        </p>
      ) : null}
      {items.length ? (
        <ul className={styles.uploads}>
          {items.map((item) => (
            <li key={item.id}>
              <span className={styles.wrap}>{item.file.name}</span>
              {item.state === "sent" ? <span className={styles.meta}>{PORTAL_TEXT.uploaded}</span> : null}
              {item.state === "failed" ? (
                <span className="s1-field-error" role="alert">
                  {PORTAL_TEXT.notUploaded}. {item.problem}
                </span>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
      <div className={styles.doneRow}>
        {retry.length && !progress && !archived ? (
          <button type="button" className="s1-button" onClick={() => void run(retry)}>
            {PORTAL_TEXT.tryAgain}
          </button>
        ) : null}
        {!archived ? (
          <button
            type="button"
            className="s1-button s1-button--pri"
            disabled={progress !== null || done === "sending"}
            onClick={() => void finish()}
          >
            {PORTAL_TEXT.done}
          </button>
        ) : null}
        {done === "sent" ? (
          <span role="status">{PORTAL_TEXT.doneSent(engagement.auditorName)}</span>
        ) : doneAt ? (
          <span className={styles.meta}>{PORTAL_TEXT.doneOn(dayOf(doneAt))}</span>
        ) : null}
        {done === "failed" ? (
          <span className="s1-field-error" role="alert">
            {PORTAL_TEXT.doneFailed}
          </span>
        ) : null}
      </div>
    </section>
  );
}
