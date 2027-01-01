"use client";

import { useRef, useState, type ReactNode } from "react";

import { UPLOAD_ACCEPT } from "../s1/constants/uploads";
import type { PortalEngagement } from "./api";
import type { Line, PortalStore } from "./store";
import { dayOf, periodText } from "./format";
import { PORTAL_TEXT } from "./text";
import styles from "./portal.module.css";

/** One place to drop files, and what became of them: the general upload, or one document's (`line`). */
export function Uploader({
  engagement,
  store,
  line,
  onRefused,
  children,
}: {
  engagement: PortalEngagement;
  store: PortalStore;
  line?: Line;
  onRefused: (error: unknown) => void;
  children?: ReactNode;
}) {
  const [over, setOver] = useState(false);
  const picker = useRef<HTMLInputElement>(null);
  const archived = engagement.status === "archived";
  const { items, progress } = store.uploadsOf(engagement.id, line?.id);

  const add = (picked: File[]) => {
    if (!archived && picked.length) store.addUploads(engagement.id, engagement.name, picked, onRefused, line);
  };

  const retry = items.filter((i) => i.state === "failed" && !i.refused && i.file);

  return (
    <>
      {archived ? (
        <p className={styles.note}>{PORTAL_TEXT.archived}</p>
      ) : (
        <div
          className={`${styles.drop}${over ? ` ${styles.dropOver}` : ""}`}
          data-testid={line ? "document-drop" : "drop-area"}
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
            data-testid={line ? "document-files" : "upload-files"}
            onChange={(e) => {
              add(Array.from(e.target.files ?? []));
              e.target.value = "";
            }}
          />
          <button type="button" className="s1-button" onClick={() => picker.current?.click()}>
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
              <span className={styles.wrap}>{item.name}</span>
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
          <button type="button" className="s1-button" onClick={() => store.retryUploads(engagement.id, line?.id ?? null, onRefused)}>
            {PORTAL_TEXT.tryAgain}
          </button>
        ) : null}
        {children}
      </div>
    </>
  );
}

/** Documents not tied to a request, and the Done button. The uploads themselves run in the store. */
export function UploadArea({
  engagement,
  store,
  onRefused,
}: {
  engagement: PortalEngagement;
  store: PortalStore;
  onRefused: (error: unknown) => void;
}) {
  const archived = engagement.status === "archived";
  const uploads = store.uploadsOf(engagement.id);
  const { progress, done } = uploads;
  const doneAt = uploads.doneAt ?? engagement.lastDoneAt;
  // "All files received" is only true while nothing is still to go or was refused, for any document.
  const allIn =
    store.itemsOf(engagement.id).every((i) => i.state === "sent") &&
    !store.failedDrafts().some((d) => d.engagementId === engagement.id && d.files.length > 0);

  return (
    <section className={styles.upload}>
      <p className={styles.intro}>
        {PORTAL_TEXT.intro(engagement.auditorName, engagement.clientName ?? engagement.name, periodText(engagement.periodStart, engagement.periodEnd))}
      </p>
      <Uploader engagement={engagement} store={store} onRefused={onRefused}>
        {!archived ? (
          <button
            type="button"
            className="s1-button s1-button--pri"
            disabled={progress !== null || done === "sending"}
            onClick={() => void store.finish(engagement.id, onRefused)}
          >
            {PORTAL_TEXT.done}
          </button>
        ) : null}
        {done === "sent" && allIn ? (
          <span role="status">{PORTAL_TEXT.doneSent(engagement.auditorName)}</span>
        ) : doneAt ? (
          <span className={styles.meta}>{PORTAL_TEXT.doneOn(dayOf(doneAt))}</span>
        ) : null}
        {done === "failed" ? (
          <span className="s1-field-error" role="alert">
            {PORTAL_TEXT.doneFailed}
          </span>
        ) : null}
      </Uploader>
    </section>
  );
}
