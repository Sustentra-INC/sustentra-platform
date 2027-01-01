import { dayOf, shortDay } from "../format";
import { Badge, StatusMark } from "../marks";
import { T } from "../text";
import type { Line } from "./api";
import styles from "../requests.module.css";

/** What the Missing column says. Never blank for a sent line that is not Done. */
export function missingWords(line: Line): { text: string; amber: boolean } {
  if (line.state !== "sent" || line.status === "done") return { text: "", amber: false };
  if (line.missing) return { text: line.missing, amber: true };
  if (line.noDates) return { text: T.inquiry.noDates, amber: true };
  return { text: line.received.length ? T.inquiry.checkFacilities : "", amber: false };
}

const ORDER: Record<string, number> = { pending: 0, sent: 1, done: 2, draft: 3 };

/** The sent lines by the day they were sent (the viewer's), Pending first, then Sent, then Done. */
export function sentGroups(lines: Line[]): { date: string; lines: Line[] }[] {
  const groups = new Map<string, Line[]>();
  for (const line of [...lines].sort((a, b) => (a.sentAt ?? "").localeCompare(b.sentAt ?? ""))) {
    const date = dayOf(line.sentAt ?? "");
    groups.set(date, [...(groups.get(date) ?? []), line]);
  }
  return [...groups].map(([date, group]) => ({ date, lines: group.sort((a, b) => ORDER[a.status] - ORDER[b.status]) }));
}

function Rows({ lines, track, selected, onSelect }: { lines: Line[]; track: boolean; selected: string | null; onSelect: (id: string) => void }) {
  return (
    <ul className={styles.rows}>
      {lines.map((line) => {
        const missing = missingWords(line);
        const gaps = line.missingByFacility.map((m) => T.inquiry.missingAt(m.facility, m.missing)).join(" ");
        return (
          <li key={line.id}>
            <button
              type="button"
              className={`${styles.row} ${track ? styles.trackRow : styles.buildRow} ${selected === line.id ? styles.rowOn : ""}`}
              aria-current={selected === line.id ? "true" : undefined}
              data-line={line.id}
              onClick={() => onSelect(line.id)}
            >
              <span className={styles.cell}>{line.document || <span className="s1-muted">{T.inquiry.unnamed}</span>}</span>
              <span className={styles.cell}>{line.category}</span>
              <span className={styles.cell}>{line.facility}</span>
              <span className={styles.cell}>{line.to ? <Badge name={line.to.name} kind="client" /> : null}</span>
              {track ? (
                <span className={`${styles.cell} ${missing.amber ? styles.due : "s1-muted"}`} title={gaps || undefined}>
                  {missing.text}
                </span>
              ) : null}
              <span className={styles.cell}>{line.due && line.status !== "done" ? shortDay(line.due) : ""}</span>
              <span className={styles.statusCell}>
                <StatusMark status={line.status} />
              </span>
            </button>
          </li>
        );
      })}
    </ul>
  );
}

/** One step's list (the sheet's row 11): Missing is a column of Track only. */
export function InquiryList({
  lines,
  track,
  selected,
  onSelect,
}: {
  lines: Line[];
  track: boolean;
  selected: string | null;
  onSelect: (id: string) => void;
}) {
  const c = T.inquiry.columns;
  const groups = track ? sentGroups(lines) : [];
  return (
    <>
      <div className={`${styles.columnsHead} ${track ? styles.trackRow : styles.buildRow}`} aria-hidden="true">
        <span>{c.document}</span>
        <span>{c.category}</span>
        <span>{c.facility}</span>
        <span>{c.to}</span>
        {track ? <span>{c.missing}</span> : null}
        <span>{c.due}</span>
        <span className={styles.statusCell}>{c.status}</span>
      </div>
      {!track ? (
        <Rows lines={lines} track={false} selected={selected} onSelect={onSelect} />
      ) : groups.length > 1 ? (
        groups.map((g) => (
          <section key={g.date} aria-label={T.inquiry.sentGroup(g.date, g.lines.length)}>
            <h3 className={styles.group}>{T.inquiry.sentGroup(g.date, g.lines.length)}</h3>
            <Rows lines={g.lines} track selected={selected} onSelect={onSelect} />
          </section>
        ))
      ) : (
        <Rows lines={groups[0]?.lines ?? []} track selected={selected} onSelect={onSelect} />
      )}
    </>
  );
}
