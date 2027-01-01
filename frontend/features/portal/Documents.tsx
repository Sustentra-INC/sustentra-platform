/** The documents the audit team asked this client for: the rows at the top of the list, and the open one. */
import type { PortalDocument, PortalEngagement } from "./api";
import { dueDay, messageTime } from "./format";
import type { PortalStore } from "./store";
import { PORTAL_TEXT } from "./text";
import { Uploader } from "./UploadArea";
import styles from "./portal.module.css";

const factsOf = (document: PortalDocument) =>
  [document.period, document.due ? PORTAL_TEXT.due(dueDay(document.due)) : null].filter(Boolean).join(" · ");

export function DocumentRows({
  documents,
  failed,
  selected,
  onSelect,
}: {
  documents: PortalDocument[];
  /** Documents with a file that did not go through. */
  failed: ReadonlySet<string>;
  selected: string | null;
  onSelect: (id: string) => void;
}) {
  return (
    <section className={styles.group}>
      <h2 className={styles.groupTitle}>{PORTAL_TEXT.documents}</h2>
      <ul className={styles.rows}>
        {documents.map((document) => (
          <li key={document.id}>
            <button
              type="button"
              className={`${styles.row}${selected === document.id ? ` ${styles.rowOn}` : ""}`}
              aria-current={selected === document.id ? "true" : undefined}
              onClick={() => onSelect(document.id)}
            >
              <span className={styles.rowMain}>
                <span className={styles.rowTitle} title={document.title}>
                  {document.title}
                </span>
                {factsOf(document) ? <span className={styles.meta}>{factsOf(document)}</span> : null}
                {failed.has(document.id) ? <span className="s1-field-error">{PORTAL_TEXT.notUploaded}</span> : null}
              </span>
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}

export function OpenDocument({
  engagement,
  store,
  lineId,
  document,
  onRefused,
}: {
  engagement: PortalEngagement;
  store: PortalStore;
  lineId: string;
  /** Null: no longer on the list. */
  document: PortalDocument | null;
  onRefused: (error: unknown) => void;
}) {
  if (!document) {
    // Files picked for it that never arrived are still said, and can be let go.
    const left = store.uploadsOf(engagement.id, lineId).items.filter((i) => i.state !== "sent");
    return (
      <div className={styles.document}>
        <p className={styles.note}>{PORTAL_TEXT.documentGone}</p>
        {left.map((item) => (
          <p key={item.id} className={`s1-field-error ${styles.wrap}`} role="alert">
            {item.name}: {PORTAL_TEXT.notUploaded}.{" "}
            <button
              type="button"
              className="s1-button s1-button--compact"
              aria-label={PORTAL_TEXT.removeFile(item.name)}
              onClick={() => store.dismissUpload(engagement.id, lineId, item.id)}
            >
              ×
            </button>
          </p>
        ))}
      </div>
    );
  }
  // A file sent in this visit is already listed below as "Uploaded": not a second time under "Your files".
  const here = store.uploadsOf(engagement.id, lineId).items.flatMap((i) => (i.state === "sent" ? [i.listedAs ?? i.name] : []));
  const earlier = [...document.files]
    .reverse()
    .filter((file) => {
      const at = here.indexOf(file.name);
      if (at < 0) return true;
      here.splice(at, 1);
      return false;
    })
    .reverse();
  return (
    <div className={styles.document}>
      <header className={styles.wrap}>
        <h2 className={styles.documentTitle}>{document.title}</h2>
        {factsOf(document) ? <span className={styles.meta}>{factsOf(document)}</span> : null}
      </header>
      {document.message ? <p className={styles.message}>{document.message}</p> : null}
      {earlier.length ? (
        <section>
          <h3 className={styles.filesTitle}>{PORTAL_TEXT.yourFiles}</h3>
          <ul className={styles.uploads}>
            {earlier.map((file, i) => (
              <li key={`${file.name}-${i}`}>
                <span className={styles.wrap}>{file.name}</span>
                <span className={styles.meta}>{messageTime(file.uploadedAt)}</span>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
      <Uploader
        key={`${engagement.id}#${lineId}`}
        engagement={engagement}
        store={store}
        line={{ id: lineId, title: document.title }}
        onRefused={onRefused}
      />
    </div>
  );
}
