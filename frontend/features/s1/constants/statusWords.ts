/**
 * The one source for the words, colours, shapes and marks of the product (Glossary sheet, rule 14). The Glossary page
 * reads it; other pages can take theirs from here. Every string is the sheet's own, with "Sustentra's AI" for its "SAI".
 * A mark is drawn by components/StatusMark.tsx; its shape and colour come from the tone alone.
 */

/** Five colours, in the sheet's column order. Each means the same thing on every page. */
export const TONES = [
  { tone: "blocked", word: "Blocked", shape: "red square", means: "Work cannot go on" },
  { tone: "pending", word: "Pending", shape: "amber diamond", means: "A person must decide" },
  { tone: "active", word: "Active", shape: "indigo ring", means: "With the client or the system" },
  { tone: "done", word: "Done", shape: "green circle", means: "Finished" },
  { tone: "idle", word: "Idle", shape: "grey dash", means: "Not in play" },
] as const;

export type Tone = (typeof TONES)[number]["tone"];

export interface StatusWord {
  word: string;
  tone: Tone;
  means: string;
}

/** One row per thing that has a status: its words (in the word list's order) and where they show. A thing never has two
 *  words of one colour; a colour it has no word for is empty. */
export const STATUS_THINGS: ReadonlyArray<{ thing: string; showsOn: string; words: readonly StatusWord[] }> = [
  {
    thing: "Document",
    showsOn: "Upload, Supporting documents",
    words: [
      { word: "Reading", tone: "active", means: "In line or being read now." },
      { word: "Done", tone: "done", means: "Read in full." },
      { word: "Pending", tone: "pending", means: "A person must look. Hover shows why, such as pages not read." },
      { word: "Blocked", tone: "blocked", means: "Could not be read. Fix or replace it." },
      { word: "Withdrawn", tone: "idle", means: "Taken out of the file." },
    ],
  },
  {
    thing: "Value",
    showsOn: "Supporting documents, Methodology review, Verification",
    words: [
      { word: "Missing", tone: "blocked", means: "Looked for and not found." },
      { word: "Pending", tone: "pending", means: "Prepared. A person has not decided." },
      { word: "Requested", tone: "active", means: "Asked from the client." },
      { word: "Accepted", tone: "done", means: "A person confirmed it. Hover shows any edit." },
      { word: "Rejected", tone: "idle", means: "A person set it aside." },
    ],
  },
  {
    thing: "Comparison",
    showsOn: "Verification, Findings",
    words: [
      { word: "Agrees", tone: "done", means: "Our figure matches the client’s." },
      { word: "Differs", tone: "pending", means: "Different, below materiality." },
      { word: "Material", tone: "blocked", means: "Different, above materiality." },
      { word: "Incomplete", tone: "active", means: "Evidence is still open. No comparison yet." },
      { word: "Excluded", tone: "idle", means: "Not in scope." },
    ],
  },
  {
    thing: "Inquiry",
    showsOn: "Requests",
    words: [
      { word: "Draft", tone: "idle", means: "On the list, not sent yet. Suggested by Sustentra's AI or added by you." },
      { word: "Sent", tone: "active", means: "Asked once. What is still missing at the due date becomes a draft request." },
      { word: "Pending", tone: "pending", means: "Your turn. Sustentra's AI could not read the dates on a file." },
      { word: "Done", tone: "done", means: "Every document asked for is in." },
    ],
  },
  {
    thing: "Request",
    showsOn: "Requests",
    words: [
      { word: "Draft", tone: "idle", means: "Written, not sent yet." },
      { word: "Sent", tone: "active", means: "With the client." },
      { word: "Pending", tone: "pending", means: "Your turn. The client replied, or a follow-up is due." },
      { word: "Closed", tone: "done", means: "Ended with a conclusion and a note." },
    ],
  },
  {
    thing: "Sign-off",
    showsOn: "Supporting documents, Methodology review, Verification",
    words: [
      { word: "Unsigned", tone: "idle", means: "Not signed yet." },
      { word: "Signed", tone: "done", means: "A named person confirmed the work." },
      { word: "Pending", tone: "pending", means: "Changed after sign-off. Sign again." },
    ],
  },
];

/** The four lines under the grid. */
export const MARK_RULES = [
  { lead: "One colour, one status.", means: "The mark shows alone. The word appears on hover." },
  { lead: "Shape too.", means: "Each colour has its own shape, so it reads without colour." },
  { lead: "Edits.", means: "An edit is an action. Hover shows who, the old value and the new one." },
  { lead: "No mark.", means: "Nothing has happened yet." },
] as const;

export interface Word {
  word: string;
  means: string;
  /** The export wording. */
  printsAs?: string;
}

export const REQUEST_ENDINGS: readonly Word[] = [
  { word: "No issue", means: "Nothing is wrong.", printsAs: "Clarification resolved" },
  { word: "Corrected misstatement", means: "A figure was wrong. The client fixed it.", printsAs: "Misstatement, corrected" },
  { word: "Immaterial misstatement", means: "A figure is wrong and stays. Too small to matter.", printsAs: "Misstatement, not corrected, not material" },
  { word: "Material misstatement", means: "A figure is wrong and stays. Goes to Findings.", printsAs: "Material misstatement, not corrected" },
  { word: "Corrected nonconformity", means: "A rule was not met. The client fixed it.", printsAs: "Nonconformity, corrected" },
  { word: "Open nonconformity", means: "A rule is still not met. Goes to Findings.", printsAs: "Nonconformity, not corrected" },
  { word: "No evidence", means: "The client did not provide it. Goes to Findings.", printsAs: "Evidence not obtained" },
  { word: "Withdrawn", means: "The request was dropped." },
];

/** How an actor is drawn: initials on indigo (team) or blue (client), or the Sustentra mark. An edit is an action and
 *  has no mark and no colour. */
export type WhoBadge = { kind: "team" | "client"; initials: string } | { kind: "sustentra" };

export const WHO_WORDS: ReadonlyArray<Word & { badge?: WhoBadge }> = [
  { word: "Initials", means: "A named person on your team, such as JD.", badge: { kind: "team", initials: "JD" } },
  {
    word: "Client",
    means: "The company being audited. Shows as the person’s initials in blue.",
    printsAs: "Responsible party",
    badge: { kind: "client", initials: "RM" },
  },
  {
    word: "Sustentra's AI",
    means: "Everything Sustentra does by itself: AI reading and drafting, plus fixed checks and calculations. A person decides.",
    printsAs: "AI, or Automated check",
    badge: { kind: "sustentra" },
  },
  { word: "Edited", means: "A person changed the value. An action, so it has no colour." },
  { word: "After sign-off", means: "Edited once the work was signed off. Needs a reason." },
];

export const AUDIT_WORDS: readonly Word[] = [
  { word: "Request", means: "A question or document you ask the client for.", printsAs: "Request for clarification" },
  { word: "Evidence", means: "A document or record that backs a figure." },
  { word: "Materiality", means: "The size at which an error would change a reader’s decision." },
  { word: "Sign-off", means: "A named person confirms the work, with a date." },
  { word: "Engagement lead", means: "The person who runs the audit and approves the plan.", printsAs: "Team leader" },
  { word: "Independent reviewer", means: "Checks the work before the opinion. Not on the team.", printsAs: "Independent reviewer" },
];
