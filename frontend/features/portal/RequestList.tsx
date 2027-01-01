import { REQUEST_TYPES } from "../s1/types/requests";
import { Badge } from "./Badge";
import type { PortalGroup, PortalRequest } from "./api";
import { PORTAL_TEXT } from "./text";
import styles from "./portal.module.css";

/** Who wrote the last message (the request itself counts as the team's). Absent: not known. */
export type LastBy = Record<string, { kind: "team" | "client"; name: string | null }>;

export const typeLabel = (type: string) => REQUEST_TYPES.find((t) => t.value === type)?.label ?? null;

export const requestTitle = (request: PortalRequest) => request.title || PORTAL_TEXT.requestNumber(request.requestNumber ?? 0);

export function RequestList({
  groups,
  lastBy,
  selected,
  auditor,
  onSelect,
}: {
  groups: PortalGroup[];
  lastBy: LastBy;
  selected: string | null;
  auditor: string;
  onSelect: (id: string) => void;
}) {
  if (groups.every((g) => g.requests.length === 0)) return <p className={styles.note}>{PORTAL_TEXT.noRequests}</p>;
  return (
    <>
      {groups.map((group) => (
        <section key={group.key} className={styles.group}>
          <h2 className={styles.groupTitle}>{group.label}</h2>
          <ul className={styles.rows}>
            {group.requests.map((request) => {
              const last = lastBy[request.id];
              return (
                <li key={request.id}>
                  <button
                    type="button"
                    className={`${styles.row}${selected === request.id ? ` ${styles.rowOn}` : ""}`}
                    aria-current={selected === request.id ? "true" : undefined}
                    onClick={() => onSelect(request.id)}
                  >
                    <span className={styles.number}>{request.requestNumber}</span>
                    <span className={styles.rowMain}>
                      <span className={styles.rowTitle} title={requestTitle(request)}>
                        {requestTitle(request)}
                      </span>
                      {typeLabel(request.type) ? <span className={styles.meta}>{typeLabel(request.type)}</span> : null}
                      {last ? (
                        <span className={styles.last}>
                          <Badge kind={last.kind} name={last.name ?? auditor} small />
                          <span className={styles.meta}>{last.kind === "client" ? PORTAL_TEXT.lastYours : PORTAL_TEXT.lastTheirs(last.name ?? auditor)}</span>
                        </span>
                      ) : null}
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
        </section>
      ))}
    </>
  );
}
