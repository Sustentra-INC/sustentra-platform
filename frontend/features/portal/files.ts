/** What the portal refuses before sending, with the same limits as the server (25 MB, its file types, no macros). */
import { isReadableUpload, MAX_UPLOAD_BYTES } from "../s1/constants/uploads";
import { CODE_TEXT, PORTAL_TEXT } from "./text";
import { codeOf } from "./api";
import { ApiError } from "../../lib/api";

export const MAX_REPLY_FILES = 10;

const MACRO = /\.(xlsm|xlsb|xltm|xlam|docm|dotm|pptm|potm|ppam|ppsm|sldm)$/i;

export function fileProblem(file: File): string | null {
  // The server goes by the extension alone, so the browser's media type is not trusted here.
  if (MACRO.test(file.name) || !file.name.includes(".") || !isReadableUpload({ name: file.name })) return PORTAL_TEXT.fileType(file.name);
  if (file.size === 0) return PORTAL_TEXT.fileEmpty(file.name);
  if (file.size > MAX_UPLOAD_BYTES) return PORTAL_TEXT.fileTooLarge(file.name);
  return null;
}

/** Why a reply's files can't go together (each file has already passed `fileProblem`). */
export function replyFilesProblem(files: File[]): string | null {
  if (files.length > MAX_REPLY_FILES) return PORTAL_TEXT.tooManyFiles;
  if (files.reduce((sum, f) => sum + f.size, 0) > MAX_UPLOAD_BYTES) return PORTAL_TEXT.filesTogether;
  return null;
}

/** A failed send as a sentence. */
export function problemText(error: unknown): string {
  const code = codeOf(error);
  if (code === "too_many_uploads") {
    const seconds = error instanceof ApiError ? error.retryAfter : null;
    return PORTAL_TEXT.tooManyUploads(seconds === null ? null : Math.max(1, Math.ceil(seconds / 60)));
  }
  return (code && CODE_TEXT[code]) || PORTAL_TEXT.failed;
}
