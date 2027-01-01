import { NOT_SAVED_TITLE } from "../requests/maybePromise";
import { T } from "./text";

/** Words typed that no box shows any more: still on screen to copy, until the person lets them go. */
export function Stranded({ words, onDrop }: { words: string[]; onDrop: () => void }) {
  if (!words.length) return null;
  return (
    <div className="s1-system-banner" role="alert">
      <strong>{NOT_SAVED_TITLE}</strong>
      <span className="s1-rq-typed">
        {T.inquiry.typed} {words.join(" · ")}
      </span>
      <button className="s1-button s1-button--compact" type="button" onClick={onDrop}>
        {T.cancel}
      </button>
    </div>
  );
}
