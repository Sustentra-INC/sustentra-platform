/**
 * What is said of something a document sent, once that document has left the screen, and on the page of a session that
 * ended: the one place for these sentences. And what they rest on: which writes have had no answer.
 */
import { ApiError } from "../../../lib/api";

export const AFTER_LEAVING = {
  notSaved: (file: string, why: string) => ({ title: `Your changes to ${file} weren't saved`, message: why }),
  notAccepted: (file: string, why: string) => ({ title: `${file} wasn't accepted`, message: why }),
  /** A colleague accepted it meanwhile, with other figures than this reviewer saw. */
  changed: (file: string) => ({ title: file, message: "The document changed. Open it to check." }),
  /** No answer came: nobody here can know whether it was saved. */
  unsure: (file: string) => ({ title: `${file} may not have saved`, message: "Open it and check." }),
};
export type AfterLeaving = keyof typeof AFTER_LEAVING;

export const TYPE_AGAIN = "Type it again.";
export const ACCEPT_AGAIN = "Open it and accept again.";
export const CHANGED_ACCEPT_AGAIN = "The document changed. Open it and accept again.";
export const OPEN_TO_CHECK = "Open it to check them.";

export const SESSION_ENDED = {
  notSaved: "Your last change wasn't saved.",
  /** It was sent, and the session ended before its answer. */
  unsure: "Your last change may not have been saved.",
};

let waiting = 0;
const unanswered = new WeakSet<object>();
const signedOut = new WeakSet<object>();

/** Follows a write until it is answered. When the connection drops, or a proxy gives up on the server, the error is
 *  marked (`noAnswerCame`): the server may have saved it all the same. */
export async function answered<T>(call: Promise<T>): Promise<T> {
  waiting += 1;
  try {
    return await call;
  } catch (error) {
    if (error instanceof Object && (!(error instanceof ApiError) || error.status === 502 || error.status === 504)) unanswered.add(error);
    if (error instanceof ApiError && error.status === 401) signedOut.add(error);
    throw error;
  } finally {
    waiting -= 1;
  }
}

export const noAnswerCame = (error: unknown) => error instanceof Object && unanswered.has(error);
/** The answer to a write was that the session has ended: it was not saved. */
export const refusedSignedOut = (error: unknown) => error instanceof Object && signedOut.has(error);
/** A write was sent and its answer has not come yet. */
export const awaitingAnswer = () => waiting > 0;

/** Sends whose result is not known: no answer came, or stored but not yet shown again. */
const doubtful = new Set<string>();
export const resultUnknown = () => doubtful.size > 0;
export const resultSeen = (key: string) => void doubtful.delete(key);
export const resultNotSeen = (key: string) => void doubtful.add(key);
export const forgetResults = () => doubtful.clear();

/** `answered`, and remembers under `key` a send that may have been stored, until the same one is answered. */
export async function tracked<T>(key: string, call: Promise<T>): Promise<T> {
  try {
    const answer = await answered(call);
    doubtful.delete(key);
    return answer;
  } catch (error) {
    const status = (error as { status?: number | null } | null)?.status;
    if (!status || status === 408 || status >= 502) doubtful.add(key);
    else if (status !== 401) doubtful.delete(key);
    throw error;
  }
}
