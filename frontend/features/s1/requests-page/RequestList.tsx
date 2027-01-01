import { shortDay } from "./format";
import type { ListItem } from "./api";
import { IconBell, StatusMark } from "./marks";
import { T } from "./text";
import { readablePeriod } from "../utils/formatPeriod";

const hover = (item: ListItem) =>
  [item.title, item.facility ?? T.facilityUnknown, item.period ? readablePeriod(item.period) : T.periodUnknown].filter(Boolean).join(" · ");

/** The list of one tab: number, type, category, the next reminder and the status mark (the sheet's row 17). */
export function RequestList({
  items,
  selected,
  onSelect,
}: {
  items: ListItem[];
  selected: string | null;
  onSelect: (askId: string) => void;
}) {
  return (
    <>
      <div className="s1-rq-columns-head" aria-hidden="true">
        <span>{T.columns.number}</span>
        <span>{T.columns.type}</span>
        <span>{T.columns.category}</span>
        <span>{T.columns.reminder}</span>
        <span className="s1-rq-status-cell">{T.columns.status}</span>
      </div>
      <ul className="s1-rq-rows">
        {items.map((item) => (
          <li key={item.id}>
            <button
              type="button"
              className={`s1-linklike s1-rq-row ${selected === item.id ? "s1-rq-row-on" : ""}`}
              aria-current={selected === item.id ? "true" : undefined}
              title={hover(item)}
              data-request={item.id}
              onClick={() => onSelect(item.id)}
            >
              <span className={`s1-rq-cell s1-rq-number`}>{item.number}</span>
              <span className="s1-rq-cell">{T.typeName(item.type)}</span>
              <span className="s1-rq-cell">{item.category?.label}</span>
              <span className={`s1-rq-cell s1-rq-reminder`}>
                {item.followUpOn ? (
                  <>
                    <IconBell />
                    <span className={item.followUpDue ? "s1-rq-due" : undefined}>{item.followUpDue ? T.today : shortDay(item.followUpOn)}</span>
                  </>
                ) : null}
              </span>
              <span className="s1-rq-status-cell">
                <StatusMark status={item.status} />
              </span>
              <span className="s1-sr-only">{hover(item)}</span>
            </button>
          </li>
        ))}
      </ul>
    </>
  );
}
