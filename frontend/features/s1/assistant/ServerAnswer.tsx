"use client";

import { FileText, Hash, Scale, Send, ShieldCheck } from "lucide-react";
import { Fragment, type ReactNode } from "react";

import type { Citation } from "../api/assistantAsk";

/**
 * Ask Sustentra's answer, as plain text. The server says only its refs and numbers are verified, so the words are never
 * HTML, Markdown or links: line breaks are kept, nothing else is read into the text. Each `[ref]` becomes a chip from the
 * citations; a ref with no citation is dropped, never shown as a raw token.
 */
const REF = /\[([a-z]+:[^\]\s]+)\]/g;
const TRAILING_MARK = /^[.,;:!?)]+/;

const ICON: Record<Citation["kind"], ReactNode> = {
  document: <FileText aria-hidden />,
  line: <Hash aria-hidden />,
  request: <Send aria-hidden />,
  calculation: <ShieldCheck aria-hidden />,
  methodology: <Scale aria-hidden />,
  engagement: <Scale aria-hidden />,
  category: <Hash aria-hidden />,
};

export function ServerAnswer({ text, citations, onOpen }: { text: string; citations: Citation[]; onOpen: (citation: Citation) => void }) {
  const byRef = new Map(citations.map((c) => [c.ref, c]));
  const out: ReactNode[] = [];
  const shown = new Set<string>();
  let last = 0;
  let key = 0;
  let afterChip = false;
  // Sentence punctuation left alone on its own line after a chip ("[doc:1]" then "." at the end of the line) is dropped.
  const plain = (segment: string) => (afterChip ? segment.replace(/^([ \t]*\n)[ \t]*[.,;:]+[ \t]*(?=\n|$)/, "$1") : segment);
  for (const match of text.matchAll(REF)) {
    out.push(<Fragment key={key++}>{plain(text.slice(last, match.index))}</Fragment>);
    afterChip = false;
    last = (match.index ?? 0) + match[0].length;
    const citation = byRef.get(match[1]);
    if (!citation || shown.has(citation.ref)) continue;
    shown.add(citation.ref);
    afterChip = true;
    // The mark that follows a chip is kept with it, so a ":" or "." is never left alone on a line.
    const mark = TRAILING_MARK.exec(text.slice(last))?.[0] ?? "";
    last += mark.length;
    out.push(
      <span key={key++} className="s1-ai__cite">
        <button type="button" className={`s1-ai__ref s1-ai__ref--${citation.kind}`} title={citation.label} onClick={() => onOpen(citation)}>
          {ICON[citation.kind]}
          <span>{citation.label}</span>
        </button>
        {mark}
      </span>
    );
  }
  out.push(<Fragment key={key++}>{plain(text.slice(last))}</Fragment>);
  return <div className="s1-ai__answer s1-ai__plain">{out}</div>;
}
