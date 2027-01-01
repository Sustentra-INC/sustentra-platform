import { shortDay } from "./format";
import type { ListItem } from "./api";
import { IconBell, StatusMark } from "./marks";
import { T } from "./text";
import { readablePeriod } from "../utils/formatPeriod";
import styles from "./requests.module.css";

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
      <div className={styles.columnsHead} aria-hidden="true">
        <span>{T.columns.number}</span>
        <span>{T.columns.type}</span>
        <span>{T.columns.category}</span>
        <span>{T.columns.reminder}</span>
        <span className={styles.statusCell}>{T.columns.status}</span>
      </div>
      <ul className={styles.rows}>
        {items.map((item) => (
          <li key={item.id}>
            <button
              type="button"
              className={`${styles.row} ${selected === item.id ? styles.rowOn : ""}`}
              aria-current={selected === item.id ? "true" : undefined}
              title={hover(item)}
              data-request={item.id}
              onClick={() => onSelect(item.id)}
            >
              <span className={`${styles.cell} ${styles.number}`}>{item.number}</span>
              <span className={styles.cell}>{T.typeName(item.type)}</span>
              <span className={styles.cell}>{item.category.label}</span>
              <span className={`${styles.cell} ${styles.reminder}`}>
                {item.followUpOn ? (
                  <>
                    <IconBell />
                    <span className={item.followUpDue ? styles.due : undefined}>{item.followUpDue ? T.today : shortDay(item.followUpOn)}</span>
                  </>
                ) : null}
              </span>
              <span className={styles.statusCell}>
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
