/**
 * Every word of the new Requests page. Unmarked words are from Claire's sheet (Requests, 29 Dec) or today's Requests
 * screen. "NEEDS OK" marks a short draft that neither has: none may reach staging before the user's yes.
 */
import { REQUEST_TYPES, type RequestType } from "../types/requests";
import type { FromStep, ListStatus, ListTab, Outcome } from "./api";

const plural = (n: number, one: string, many: string) => (n === 1 ? one : many);

export const T = {
  title: "Requests",
  search: "Search requests",
  newRequest: "New request",
  tabs: { review: "Review", awaiting: "Awaiting", closed: "Closed" } satisfies Record<ListTab, string>,
  tabsLabel: "Requests",
  typeFilter: "Request type",
  everything: "Everything",
  columns: { number: "#", type: "Type", category: "Category", reminder: "Reminder", status: "Status" },
  today: "Today",
  statusLine: (status: string) => `Status: ${status}`,
  newReply: "New reply",
  newReplyWithFile: "New reply with file",
  activity: (replies: number, files: number, at: string | null, who: string | null) =>
    [`Replies ${replies}`, files ? `${files} ${files === 1 ? "file" : "files"}` : null, at ? `Last activity ${at}` : null, who].filter(Boolean).join(" · "),
  client: "Client",
  verifier: "Verifier",
  followUpTooSoon: (minutes: number) =>
    `A follow-up already went out on this request in the last hour. Try again in ${minutes} ${minutes === 1 ? "minute" : "minutes"}.`, // NEEDS OK
  unsavedTitle: "Your changes aren't saved",
  unsentLost: "What you haven't sent will be lost.", // NEEDS OK (the client portal's sentence)
  signOut: "Sign out",
  result: (result: string) => `Result: ${result}`,
  results: {
    no_issue: "No issue",
    corrected_misstatement: "Corrected misstatement",
    immaterial_misstatement: "Immaterial misstatement",
    material_misstatement: "Material misstatement",
    corrected_nonconformity: "Corrected nonconformity",
    open_nonconformity: "Open nonconformity",
    no_evidence: "No evidence",
  },
  noMatch: "No requests match.",
  noRequests: "No requests.", // NEEDS OK
  loading: "Loading requests.", // NEEDS OK
  loadFailed: "Couldn’t load Requests",
  tryAgain: "Try again", // NEEDS OK
  status: {
    draft: "Draft",
    sent: "Sent",
    pending: "Pending",
    closed: "Closed",
    withdrawn: "Withdrawn",
    done: "Done",
  } satisfies Record<ListStatus | "done", string>,

  request: (number: number | null) => (number === null ? "Request" : `Request ${number}`),
  requestLabel: (title: string) => `Request: ${title}`, // NEEDS OK (screen readers only)
  actions: (title: string) => `Actions for ${title}`,
  facility: "Facility",
  facilityUnknown: "Not yet known",
  period: "Period",
  periodUnknown: "Not stated",
  type: "Type",
  typeName: (type: string) => REQUEST_TYPES.find((t) => t.value === (type as RequestType))?.label ?? type,
  from: "From",
  fromSteps: {
    inquiry: "Inquiry",
    supporting_documents: "Supporting documents",
    methodology_review: "Methodology review",
    verification: "Verification",
    requests: "Requests",
  } satisfies Record<FromStep, string>,
  history: "History",
  hideHistory: "Hide history",
  record: "Record",
  followUp: "follow-up to a resolved ask",
  withdraw: "Withdraw",
  withdrawReason: "Reason (required)",
  cancel: "Cancel",

  conversation: "Conversation", // NEEDS OK (screen readers only)
  conversationLoading: "Loading the conversation.", // NEEDS OK
  conversationFailed: "Couldn’t load the conversation", // NEEDS OK
  replyDeleted: "Reply deleted.",
  deleteReply: "Delete",
  deleteReplyAsk: "Delete this reply?",
  keep: "Keep",

  notSent: "Not sent yet.",
  noReplyReminder: (date: string) => `No reply yet. Reminder on ${date}.`,
  noReply: "No reply yet.",
  followUpDue: "No reply. Follow-up due today.",
  turnOff: "Turn off",
  remindMe: "Remind me",

  improve: "Improve draft",
  aiDrafted: "Drafted by Sustentra's AI. Check it, then send.",
  aiImproved: "Improved by Sustentra's AI. Check it, then send.",
  // The app's own words for a refusal by Sustentra's AI (Ask Sustentra).
  aiFailed: "Sustentra's AI couldn't answer just now. Try again.",
  aiLimit: "The monthly limit on Sustentra's AI is reached.",
  aiOff: "Sustentra's AI is switched off.",
  whatIsNeeded: "What is needed",
  replyToClient: "Reply to the client",
  chaseClient: "Chase the client",
  reminder: "Reminder",
  reminders: [
    { value: "1", label: "1 day" },
    { value: "3", label: "3 days" },
    { value: "7", label: "1 week" },
    { value: "off", label: "Off" },
  ],
  send: "Send",
  sending: "Sending…",
  save: "Save",
  attach: "Attach file",
  filesToSend: "Files to send",
  remove: (name: string) => `Remove ${name}`,
  /** A send or a save that failed after the person moved to another request. */
  failedElsewhere: (title: string, why: string) => `${title}: ${why}`,
  changeNotSaved: "That change wasn't saved",

  conclusionTitle: "Conclusion · Not sent to the client",
  howEnded: "How did it end?",
  outcomes: [
    { value: "no_issue", label: "No issue" },
    { value: "misstatement", label: "Misstatement" },
    { value: "nonconformity", label: "Nonconformity" },
    { value: "no_evidence", label: "No evidence" },
  ] satisfies { value: Outcome; label: string }[],
  corrected: "Did the client correct it?",
  material: "Is it above materiality?",
  yes: "Yes",
  no: "No",
  why: "Why?",
  closeRequest: "Close request",

  conclusion: (result: string) => `Conclusion: ${result}`,
  reason: (reason: string) => `Reason: ${reason}`,
  draftedByAi: "drafted by Sustentra's AI",
  closedBy: (name: string, date: string) => `Closed by ${name} · ${date}`,
  closed: "Closed",
  answeredBy: (link: string) => `answered by ${link}`,
  withdrawnBecause: (reason: string | null) => (reason ? `Withdrawn · ${reason}` : "Withdrawn"),
  reopen: "Reopen",
  reopenTitle: "Reopens the request and notifies the client.",

  statusChanged: "Status changed.",
  withdrawn: "Withdrawn",
  added: "Added to requests, not sent yet",
  copied: "Message copied",
  savedTo: (folder: string) => `Saved to ${folder}`,
  replaced: (name: string) => `Replaced ${name}`,

  inquiry: {
    list: "Inquiry",
    listsLabel: "Lists", // NEEDS OK (screen readers only)
    search: "Search documents", // NEEDS OK
    loading: "Loading documents.", // NEEDS OK
    loadFailed: "Couldn’t load Inquiry", // NEEDS OK
    stepsLabel: "Inquiry steps", // NEEDS OK (screen readers only)
    steps: { build: "Build", track: "Track" },
    notSent: "Not sent yet. Edit a document, then send it.",
    allSent: "Everything is sent.",
    noneListed: "No documents on the list.", // NEEDS OK
    noneSent: "Nothing sent yet.", // NEEDS OK
    noMatch: "No documents match.",
    suggest: "Suggest documents", // NEEDS OK
    suggestedNone: "No new documents to suggest.", // NEEDS OK
    add: "Add",
    documents: (n: number) => plural(n, "document", "documents"),
    contacts: (n: number) => plural(n, "contact", "contacts"),
    toCome: "to come",
    inRequests: "in requests",
    toCheck: "to check",
    listSent: (first: string, more: { count: number; date: string }[]) =>
      `List sent ${first}${more.map((m) => `, ${m.count} more sent ${m.date}`).join("")}. Sustentra’s AI sorts documents here as they come in.`,
    sentGroup: (date: string, n: number) => `Sent ${date} · ${n} ${plural(n, "document", "documents")}`,
    columns: { document: "Document", category: "Category", facility: "Facility", to: "To", missing: "Missing", due: "Due", status: "Status" },
    unnamed: "New document", // NEEDS OK
    noDates: "No dates read",
    checkFacilities: "Not confirmed", // NEEDS OK (Company-wide: every site that sent is complete)
    lineLabel: (document: string) => `Document: ${document}`, // NEEDS OK (screen readers only)
    suggestedBy: "Suggested by Sustentra’s AI",
    addedBy: "Added by",
    period: "Period",
    periodExample: "e.g. Jan to Dec 2025, Q1 to Q4 2025, FY 2025",
    noContact: "Choose…",
    ask: (contact: string | null) => `Ask ${contact ?? "the client"}`,
    tabHint: "Press Tab to use the grey text.", // NEEDS OK (screen readers only)
    remove: "Remove",
    send: "Send",
    sending: "Sending…",
    sentOn: "Sent",
    due: "Due",
    received: "Received",
    supporting: "Supporting documents",
    covers: (period: string) => `Covers ${period}.`,
    missing: (period: string) => `Missing: ${period}.`,
    missingAt: (facility: string, period: string) => `${facility} · Missing: ${period}.`,
    sendersComplete: "Nothing missing from the facilities that have sent files. Mark complete when every facility is in.", // NEEDS OK
    receivedNotDone: "Received. Mark complete to finish it.", // NEEDS OK
    nothingYet: "Nothing yet.",
    markComplete: "Mark complete",
    markedBy: "Marked complete by",
    unmark: "Unmark complete",
    willDraft: (date: string) => `What is still missing on ${date} becomes a draft request.`,
    drafted: (missing: string, date: string) => `${missing} was still missing on ${date}. Sustentra’s AI drafted a request for it.`,
    noEmail: "No email was sent.",
    emailFailed: "The email could not be delivered.", // NEEDS OK
    sent: "Status changed.",
    typed: "Not saved:", // NEEDS OK
    changedByOther: "Someone else was saving on this document at the same moment.",
    refusals: {
      already_sent: "This document was already sent.", // NEEDS OK
      line_not_found: "This document is no longer on the list.", // NEEDS OK
      line_done: "This document is already Done.", // NEEDS OK
      not_sent: "This document has not been sent.", // NEEDS OK
      not_completed: "This document is not marked complete.", // NEEDS OK
      nothing_received: "Nothing has arrived yet.", // NEEDS OK
      engagement_archived: "This engagement is archived, so its list can’t change.", // NEEDS OK
      document_required: "Give the document a name.", // NEEDS OK
      message_required: "Write the message to send.", // NEEDS OK
      contact_required: "Choose who to send the message to.",
      contact_not_found: "A recipient isn’t one of this engagement’s client contacts.",
      contact_email_required: "This contact has no email address. Add one in Setup.", // NEEDS OK
      invalid_due: "That due date isn’t valid.", // NEEDS OK
      too_many_lines: "The list has the most documents it can have (500).", // NEEDS OK
      too_long: "That text is too long to save.", // NEEDS OK
    } as Record<string, string>,
  },

  sendPanel: {
    label: "Send requests",
    sendNotSent: (n: number) => `Send ${n} not yet sent`,
    heading: (n: number, who: string) => `Send ${n} ${plural(n, "request", "requests")} to ${who}`,
    theClient: "the client",
    to: "To",
    subject: "Subject",
    message: "Message",
    copy: "Copy message",
    openInMail: "Open in mail",
    record: "Record as sent",
  },

  newDialog: {
    context: "Adds a request to the category you pick. Nothing is emailed from here.",
    area: "Area",
    category: "Category",
    placeholder: "e.g. Kent Cannery, Sep 2025: service period end date not found",
    attachment: "Attachment",
    optional: "(optional)",
    add: "Add request",
  },

  files: {
    preview: "Preview",
    download: "Download",
    saveTo: "Save to…",
    replace: "Replace…",
    gone: "No longer available in this browser",
    previewOf: (name: string) => `Preview ${name}`,
    downloadOf: (name: string) => `Download ${name}`,
    saveOf: (name: string) => `Save ${name} to Supporting documents`,
    replaceWith: (name: string) => `Replace a document with ${name}`,
    replacedLine: (old: string, aside: number) =>
      `Replaced ${old}${aside ? ` · ${aside} accepted ${plural(aside, "value", "values")} set aside` : ""}`,
    aDocument: "a document",
    theDocument: "the document",
    supporting: "Supporting documents",
    loadingWhat: (what: string) => `Loading ${what}.`,
    stillReading: "Sustentra’s AI is still reading this file. The suggestion will appear in a moment.",
    couldNotLoad: (what: string) => `The ${what} couldn’t be loaded. Close this and try again.`,
    folders: "folders",
    documents: "documents",
    suggestedByAi: "Suggested by Sustentra’s AI",
    saveTitle: "Save to Supporting documents",
    saveSub: (name: string) => `${name} will be added as a new document.`,
    folder: "Folder",
    suggestedFolder: "Suggested folder",
    otherFolder: "Choose another folder",
    searchFolders: "Search folders",
    noFolders: "No folders match.",
    newFolderHere: "New folder here",
    newFolderName: "New folder name",
    saveNote: "Values in this file wait for acceptance on Supporting documents.",
    replaceTitle: "Replace an existing document",
    replaceSub: (name: string) => `${name} takes the place of the document you pick.`,
    document: "Document",
    suggestedDocument: "Suggested document",
    accepted: (n: number) => `${n} ${plural(n, "value", "values")} accepted`,
    otherDocument: "Choose another document",
    noDocumentsMatch: "No documents match.",
    searchDocuments: "Search all documents",
    nothingToReplace: "There are no documents to replace yet.",
    superseded: (name: string) => `${name} stays on record as a superseded version.`,
    stopUnknown: "Any values accepted from it stop counting in the recalculation until you accept values from the new file.",
    stop: (n: number) =>
      `Its ${n} accepted ${plural(n, "value stops", "values stop")} counting in the recalculation until you accept values from the new file.`,
    stopNone: "It has no accepted values, so nothing in the recalculation changes until you accept values from the new file.",
    replaceButton: "Replace",
    from: (name: string, at: string) => `From ${name} · ${at}`,
    notSaved: "Not saved to Supporting documents yet",
    closePreview: "Close preview",
    noPreview: "Preview isn’t available for this file type. Download it to open it.",
    previewFailed: "The preview couldn’t be loaded. Download the file to open it.",
    loadingFile: "Loading the file.",
    pages: (n: number) => `${n} ${plural(n, "page", "pages")}`,
  },
};
