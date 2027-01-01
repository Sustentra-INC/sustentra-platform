import { dayOf, shortDay } from "../format";
import { Badge, StatusMark } from "../marks";
import { T } from "../text";
import type { Line } from "./api";

/** What the Missing column says. Never blank for a sent line that is not Done. */
export function missingWords(line: Line): { text: string; noDates: boolean } {
  if (line.state !== "sent" || line.status === "done") return { text: "", noDates: false };
  if (line.missing) return { text: line.missing, noDates: line.noDates };
  if (line.noDates) return { text: "", noDates: true };
  return { text: line.received.length ? T.inquiry.checkFacilities : "", noDates: false };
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
    <ul className="s1-rq-rows">
      {lines.map((line) => {
        const missing = missingWords(line);
        const gaps = (line.missingByFacility ?? []).map((m) => T.inquiry.missingAt(m.facility, m.missing)).join(" ");
        return (
          <li key={line.id}>
            <button
              type="button"
              className={`s1-linklike s1-rq-row ${track ? "s1-rq-track-row" : "s1-rq-build-row"} ${selected === line.id ? "s1-rq-row-on" : ""}`}
              aria-current={selected === line.id ? "true" : undefined}
              data-line={line.id}
              onClick={() => onSelect(line.id)}
            >
              <span className="s1-rq-cell">{line.document || <span className="s1-muted">{T.inquiry.unnamed}</span>}</span>
              <span className="s1-rq-cell">{line.category}</span>
              <span className="s1-rq-cell">{line.facility}</span>
              <span className="s1-rq-cell">{line.to ? <Badge name={line.to.name} kind="client" /> : null}</span>
              {track ? (
                <span className="s1-rq-cell" title={gaps || undefined}>
                  {missing.text}
                  {missing.noDates ? <span className="s1-rq-due"> {T.inquiry.noDates}</span> : null}
                </span>
              ) : null}
              <span className="s1-rq-cell">{line.due && line.status !== "done" ? shortDay(line.due) : ""}</span>
              <span className="s1-rq-status-cell">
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
      <div className={`s1-rq-columns-head ${track ? "s1-rq-track-row" : "s1-rq-build-row"}`} aria-hidden="true">
        <span>{c.document}</span>
        <span>{c.category}</span>
        <span>{c.facility}</span>
        <span>{c.to}</span>
        {track ? <span>{c.missing}</span> : null}
        <span>{c.due}</span>
        <span className="s1-rq-status-cell">{c.status}</span>
      </div>
      {!track ? (
        <Rows lines={lines} track={false} selected={selected} onSelect={onSelect} />
      ) : groups.length > 1 ? (
        groups.map((g) => (
          <section key={g.date} aria-label={T.inquiry.sentGroup(g.date, g.lines.length)}>
            <h3 className="s1-rq-group">{T.inquiry.sentGroup(g.date, g.lines.length)}</h3>
            <Rows lines={g.lines} track selected={selected} onSelect={onSelect} />
          </section>
        ))
      ) : (
        <Rows lines={groups[0]?.lines ?? []} track selected={selected} onSelect={onSelect} />
      )}
    </>
  );
}
