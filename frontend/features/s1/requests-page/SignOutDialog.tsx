import { Dialog } from "../components/Dialog";
import { T } from "./text";

/** Asked before Sign out while something typed on Requests is not sent: it would go with the session. */
export function SignOutDialog({ onAnswer }: { onAnswer: (leave: boolean) => void }) {
  return (
    <Dialog title={T.unsavedTitle} onClose={() => onAnswer(false)}>
      <p className="s1-modal__note">{T.unsentLost}</p>
      <div className="s1-modal__actions">
        <button className="s1-button" type="button" onClick={() => onAnswer(false)}>
          {T.cancel}
        </button>
        <button className="s1-button" type="button" onClick={() => onAnswer(true)}>
          {T.signOut}
        </button>
      </div>
    </Dialog>
  );
}
