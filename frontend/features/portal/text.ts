/**
 * Every word the client portal shows. Server sentences (a file name, a request's title and text, a notification's title,
 * a category's name) show as sent.
 *
 * Tags: SHEET = Claire's Requests design (29 Dec). APPROVED = the user's 30 Nov words or the API contract.
 * REUSED = a sentence the app already shows to the audit team. NEEDS OK = a draft that the user has not approved.
 */
export const PORTAL_TEXT = {
  title: "Requests", // SHEET
  signOut: "Sign out", // REUSED
  cancel: "Cancel", // REUSED
  unsentLost: "What you haven't sent will be lost.", // NEEDS OK
  engagement: "Engagement", // NEEDS OK
  loading: "Loading…", // REUSED
  tryAgain: "Try again", // REUSED
  engagementsFailed: "Couldn't load your engagements.", // NEEDS OK
  requestsFailed: "Couldn't load your requests.", // NEEDS OK
  threadFailed: "Couldn't load this request.", // NEEDS OK
  noEngagements: "You don't have access to any engagement.", // NEEDS OK
  noAccess: "You no longer have access to that engagement.", // NEEDS OK
  noRequests: "No requests yet.", // NEEDS OK
  chooseRequest: "Choose a request to read it.", // NEEDS OK
  requestGone: "That request is no longer there.", // REUSED
  back: "Back to requests", // NEEDS OK
  documents: "Documents", // NEEDS OK
  documentsFailed: "Couldn't load your documents.", // NEEDS OK
  documentGone: "That document is no longer asked for.", // NEEDS OK
  due: (date: string) => `Due ${date}`, // SHEET
  missing: (period: string) => `Missing: ${period}.`, // SHEET
  yourFiles: "Your files", // NEEDS OK
  requestNumber: (n: number) => `Request ${n}`, // SHEET ("Request #")
  lastYours: "Last message: yours", // NEEDS OK
  lastTheirs: (auditor: string) => `Last message: ${auditor}`, // NEEDS OK
  replyLabel: "Your reply", // NEEDS OK
  attach: "Attach files", // NEEDS OK
  removeFile: (name: string) => `Remove ${name}`, // REUSED
  send: "Send", // SHEET
  attachAgain: "Attach your files again.", // NEEDS OK
  sending: "Sending…", // NEEDS OK
  preview: "Preview", // SHEET
  download: "Download", // SHEET
  fileGone: "That file couldn't be opened. Try again.", // NEEDS OK
  withdrawn: "This request no longer takes a reply.", // NEEDS OK
  archived: "This engagement is archived: nothing can be added to it.", // REUSED
  intro: (auditor: string, client: string, period: string) =>
    `You've been invited by ${auditor} to share documents for ${client}'s ${period} GHG assurance. Drop your files below. We'll let ${auditor} know as soon as they arrive.`, // APPROVED
  chooseFiles: "Choose files", // NEEDS OK
  uploading: (n: number, of: number) => `Uploading ${n} of ${of}… please keep this page open.`, // APPROVED
  uploaded: "Uploaded", // NEEDS OK
  notUploaded: "Not uploaded", // NEEDS OK
  done: "Done", // APPROVED
  doneSent: (auditor: string) => `All files received. ${auditor} has been notified. You can close this page.`, // APPROVED
  doneOn: (date: string) => `You marked this done on ${date}.`, // APPROVED
  doneFailed: "That didn't go through. Try again.", // NEEDS OK
  notifications: "Notifications", // NEEDS OK
  notificationsUnread: (n: number) => `Notifications (${n})`, // NEEDS OK
  noNotifications: "No notifications.", // NEEDS OK
  markAllRead: "Mark all read", // NEEDS OK
  notificationsFailed: "Couldn't load notifications.", // NEEDS OK
  fileTooLarge: (name: string) => `${name} is over 25 MB.`, // REUSED
  fileType: (name: string) => `${name} can't be attached. Use a PDF, Word, Excel, CSV, text, email or image file.`, // NEEDS OK
  fileEmpty: (name: string) => `${name} is empty.`, // NEEDS OK
  filesTogether: "Together these files are over the 25 MB limit. Send them in more than one reply.", // NEEDS OK
  tooManyFiles: "Attach at most 10 files to one reply.", // REUSED
  emptyReply: "Write a reply or attach a file.", // REUSED
  tooManyUploads: (minutes: number | null) =>
    minutes === null
      ? "Too many files in the last hour. Try again later." // NEEDS OK
      : `Too many files in the last hour. Try again in ${minutes} ${minutes === 1 ? "minute" : "minutes"}.`, // NEEDS OK
  failed: "That didn't go through. Try again.", // NEEDS OK
} as const;

/** The server's refusal codes of the reply and upload routes, as sentences. */
export const CODE_TEXT: Record<string, string> = {
  file_too_large: "A file is over the 25 MB limit.", // REUSED
  unsupported_type: "A file isn't a type that can be attached (or its content doesn't match its name).", // REUSED
  empty_file: "A file is empty.", // REUSED
  empty_reply: PORTAL_TEXT.emptyReply,
  too_many_files: PORTAL_TEXT.tooManyFiles,
  invalid_file_name: "A file has no extension or a name that can't be saved.", // REUSED
  engagement_archived: PORTAL_TEXT.archived,
  request_withdrawn: PORTAL_TEXT.withdrawn,
  request_not_found: PORTAL_TEXT.requestGone,
  line_not_found: PORTAL_TEXT.documentGone,
};
