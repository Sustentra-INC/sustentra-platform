"use client";

import { useEffect, useRef, useState } from "react";

import { askErrorMessage, askSustentra, type AskTurn, type Citation, type DraftRequest } from "../api/assistantAsk";
import { AnswerText, type ResolvedRef } from "../assistant/AnswerText";
import { ServerAnswer } from "../assistant/ServerAnswer";
import { AssistantUnavailable, askAssistant } from "../assistant/client";
import type { Message } from "../assistant/sanitize";
import { TOOL_ACTIVITY } from "../assistant/spec";
import { COVERAGE_HIDDEN_ANSWER, SHOW_COVERAGE } from "../constants/features";
import type { AssistantData } from "../assistant/tools";
import type { NavKey } from "./S1Chrome";
import { IconArrowRight, IconClose, IconCompose, IconSend, IconSparkle, IconWarning } from "./icons";

/**
 * Sustentra assistant — a small, integrated agent (bottom-right on every screen).
 * On open it briefs the current page; the input answers questions from a curated
 * knowledge base (no backend call). The demo (fixture data) has briefs with the demo
 * engagement's figures; on live data (``live``) it explains how the product works
 * and never quotes a figure, because the figures are the engagement's own.
 */

type Msg = { role: "assistant" | "user"; text: string };

/** Questions the coverage answer takes. While coverage is hidden, "still missing" asks about it too. */
const COVERAGE_KEYS = ["coverage", "inputs present", "inputs missing", "checks", ...(SHOW_COVERAGE ? [] : ["still missing"])];

const PAGE_BRIEF: Partial<Record<NavKey, { title: string; points: string[] }>> = {
  dashboard: {
    title: "This dashboard summarises the Cascade Provisions engagement.",
    points: [
      "Documents held 148 across 3 facilities; Values reviewed 34 / 46 (74% accepted).",
      SHOW_COVERAGE ? "Open requests 3; Coverage ready 58% (34 of 59 checks)." : "Open requests 3.",
      "Verified emissions by category compares Scope 1 (stationary + mobile) and Scope 2 (location + market).",
      ...(SHOW_COVERAGE ? ["The coverage donut and the phase tracker show how far the engagement has progressed."] : []),
    ],
  },
  setup: {
    title: "Engagement setup defines what the engagement covers.",
    points: [
      "Client, reporting period, regulation (California SB 253) and methodology (GHG Protocol).",
      "Three facilities: Tualatin Plant, Kent Cannery, Modesto Bottling.",
      "The in-scope field list is what makes the rest of the product finite.",
    ],
  },
  upload: {
    title: "Upload brings the client's documents in.",
    points: [
      "Each file becomes a row in Supporting documents as it is read.",
      "The prepared electricity invoice is the one already staged for the demo.",
    ],
  },
  evidence: {
    title: "Supporting documents holds every document.",
    points: [
      "Grouped by document type per facility; the group headers are collapsible.",
      "Each row shows facility, type, processing state (Extracted / Blocked / Extracting) and any issue.",
      "You can add a document to requests or open it in Extraction review.",
    ],
  },
  requests: {
    title: "Requests are the open asks to the client.",
    points: [
      "3 open — 1 sent, 2 raised. They assemble into a single client email.",
      "Nothing is sent automatically; you copy the message or open it in your mail.",
    ],
  },
  coverage: {
    title: "Check coverage shows what can and cannot be checked.",
    points: [
      "34 inputs present, 12 missing, 8 not applicable, 5 out of scope.",
      "This is input readiness, not a pass/fail — rule evaluation is not wired yet.",
    ],
  },
  results: {
    title: "Verification is the workpaper: reported vs recomputed.",
    points: [
      "Total emissions 13,540 tCO₂e; materiality threshold 677 tCO₂e (5%).",
      "Identified misstatement 179 tCO₂e; uncorrected exceptions 165 tCO₂e (below threshold).",
      "Open any row's ‘Show working’ to see the formula, emission factor with reference, extracted data and sources.",
      "Outcomes: Held (within tolerance), Exception (exceeds), Could not check (no recompute path).",
    ],
  },
  output: {
    title: "Findings and conclusions is the assurance deliverable.",
    points: [
      "An independent limited-assurance statement with verified emissions by scope.",
      "Plus the corrections register, evidence basis and sign-off.",
    ],
  },
};

/** Live data: what each page does, without figures (the page itself shows them). */
export const LIVE_BRIEF: Partial<Record<NavKey, { title: string; points: string[] }>> = {
  dashboard: {
    title: "The dashboard shows this engagement as it stands.",
    points: [
      "Evidence intake, Review and Assessment show how far this engagement has got, from its own records; Opinion says Not issued.",
      "Below them is what needs you and the requests waiting on the client, each with a link to its page.",
    ],
  },
  setup: {
    title: "Engagement setup defines what the engagement covers.",
    points: [
      "Records count with their full stated quantity, including a bill that crosses the reporting period or falls outside it.",
      "Facilities, each with its address and eGRID subregion, are on Methodology review; bills are matched to them by name or address.",
      "The materiality threshold is the tolerance used on Verification.",
    ],
  },
  upload: {
    title: "Upload brings the client's documents in.",
    points: [
      "PDFs, scans and photos, Word (.docx), Excel and CSV files, and emails (.eml), up to 25 MB each.",
      "Each file is read and classified (fuel bill, vehicle fuel, electricity bill, refrigerant service record), " +
        "then its values are extracted for review.",
      "A file that needs you (unreadable, or not a supported kind of evidence) says so in the list.",
    ],
  },
  evidence: {
    title: "Supporting documents holds every document.",
    points: [
      "Shown by scope, category, fuel and calculation line, with what was read from each document.",
      "Set a document's facility or type, withdraw it, mark it as a duplicate or superseded: these decisions change what is counted.",
      "Open a document from Supporting documents to accept, correct or enter its values.",
    ],
  },
  requests: {
    title: "Requests are the asks to the client.",
    points: [
      "Each request records what is asked, who raised it and when.",
      "Tick the contacts and press Send, and Sustentra emails them your message; or copy the message or open it in your mail.",
    ],
  },
  coverage: {
    title: "Coverage checks show what the recalculation could and could not check.",
    points: [
      "Each row says whether its inputs are present, missing (and which), not applicable, or out of scope.",
      "It restates the recalculation's own result; nothing on it is assumed.",
    ],
  },
  results: {
    title: "Verification compares each reported data point with its recalculated value.",
    points: [
      "Recalculation uses reviewed values only, following the equations in the GHG Required Data workbook.",
      "Each scope total that can be compared says above materiality, below materiality or agrees. Not entered: the client's reported figure has not been entered. Incomplete: evidence is still open, or a category is not in scope, so the total is not compared. Not in scope: left out in Engagement setup. Not calculated yet: Sustentra does not calculate it yet.",
      "Open a row to see its calculation: the formula, each input with its source document, and each factor with its EPA table and row.",
      "Grid regions are set on each facility and the GWP set on Methodology review; vehicle groups are in Engagement setup.",
      "A fuel choice, refrigerant GWP, steam heat content, renewable energy certificates or a missing reported total is entered beside the Verification row that needs it.",
    ],
  },
  output: {
    title: "Findings and conclusions is the draft working paper from the live results.",
    points: [
      "Download the whole workpaper as an Excel file: summary, data points, working, evidence, reviewed values, requests, findings and what was left out.",
      "It is not an assurance opinion; the conclusion is the verifier's.",
    ],
  },
};

export const LIVE_KB: { keys: string[]; answer: string }[] = [
  {
    keys: ["materiality", "misstatement", "threshold", "tolerance"],
    answer:
      "The materiality threshold comes from Engagement setup. On Verification each recalculated value is compared with the reported one, and each scope total is marked above materiality or below materiality.",
  },
  {
    keys: ["emission factor", "factor", "egrid", "epa", "gwp"],
    answer:
      "Factors come from the emission factor source accepted on Methodology review for each scope, and GWPs from the GWP set accepted there. A row's calculation on Verification names the table and row of every factor used.",
  },
  {
    keys: ["scope 2", "location", "market", "location-based", "market-based", "electricity", "certificate"],
    answer:
      "Scope 2 is purchased electricity, reported two ways. Location-based multiplies each facility's MWh by its eGRID subregion factor. Market-based first applies the renewable energy certificates entered beside the market-based electricity row on Verification, then the same factors to the electricity they do not cover.",
  },
  {
    keys: ["scope 1", "combustion", "gas", "diesel", "fuel", "vehicle"],
    answer:
      "Scope 1 is direct emissions. Fuel burned on site and vehicle fuel are recalculated from reviewed bills and fuel records; refrigerants and fire-suppression gases from reviewed service records. Vehicle CH₄ and N₂O are added once you enter vehicle groups in Engagement setup: on-road vehicles by distance and model year, non-road equipment by the fuel it used. Process emissions are not recalculated yet.",
  },
  {
    keys: ["refrigerant", "fugitive", "hfc", "r-22", "r-410a", "fire suppression"],
    answer:
      "Refrigerant emissions use the simplified material balance once per refrigerant: (P_N − C_N) + P_S + (C_D − R_D), where P_S is refrigerant added when servicing, P_N and C_N are refrigerant charged into new equipment and its full charge, and C_D and R_D are the full charge of retired equipment and what was recovered. CFCs and HCFCs such as R-22 are listed but not counted in Scope 1. A refrigerant not listed in GWP (Global-Warming-Potential) Values (August 2024) asks for its GWP.",
  },
  {
    keys: COVERAGE_KEYS,
    answer: !SHOW_COVERAGE
      ? COVERAGE_HIDDEN_ANSWER
      : "Coverage checks show, for each part of the recalculation, whether its inputs are present, missing (and which ones), not applicable, or out of scope. It restates the recalculation's own result.",
  },
  {
    keys: ["held", "exception", "could not check", "outcome", "out of scope"],
    answer:
      "Each scope total that can be compared says above materiality, below materiality or agrees. Not entered: the client's reported figure has not been entered. Incomplete: evidence is still open, or a category is not in scope, so the total is not compared. Not in scope: left out in Engagement setup. Not calculated yet: Sustentra does not calculate it yet.",
  },
  {
    keys: ["highlight", "extraction", "document", "cross-check", "cross check", "source", "review", "accept"],
    answer:
      "On a document opened from Supporting documents, each value shows where it was read on the page. Accept it, correct it, or enter it when the extractor did not find it. Only accepted or corrected values reach the numbers.",
  },
  {
    keys: ["period", "prorate", "prorated", "outside"],
    answer:
      "A record counts with its full stated quantity, including a bill that crosses the reporting period or falls outside it.",
  },
  {
    keys: ["withdraw", "duplicate", "supersede", "left out"],
    answer:
      "In Supporting documents you can withdraw a document, mark it as a duplicate, or say a newer one supersedes it. Those documents are left out of the numbers and listed with the reason under Excluded documents in Supporting documents.",
  },
  {
    keys: ["requests", "request", "email", "client ask"],
    answer:
      "Requests are the asks to the client, each with who raised it and when. Tick the contacts and press Send, and Sustentra emails them your message; or copy the message or open it in your mail.",
  },
  {
    keys: ["excel", "export", "download", "workpaper"],
    answer:
      "Findings and conclusions has the whole workpaper as an Excel download: summary, data points, working, evidence register, reviewed values, requests, findings, and what was left out.",
  },
  {
    keys: ["sb 253", "sb253", "regulation", "law", "california"],
    answer:
      "California SB 253 (the Climate Corporate Data Accountability Act) requires large companies doing business in California to report Scope 1 and Scope 2 greenhouse-gas emissions with third-party assurance. That assurance engagement is what this workpaper supports.",
  },
];

const KB: { keys: string[]; answer: string }[] = [
  {
    keys: ["materiality", "misstatement", "threshold", "tolerance"],
    answer:
      "Materiality is the 5% threshold — 677 tCO₂e of the 13,540 tCO₂e total. Misstatements below it don't change the opinion. Right now identified misstatement is 179 tCO₂e (1.3%) and uncorrected exceptions are 165 tCO₂e (1.2%) — below the threshold. But 5 data points couldn't be checked yet, so the register isn't complete and the conclusion stays provisional.",
  },
  {
    keys: ["emission factor", "factor", "egrid", "epa", "kgco2e"],
    answer:
      "Location-based electricity uses 0.223 kgCO₂e/kWh (eGRID2023, NWPP subregion). Natural gas uses 5.30 kgCO₂e/therm (2025 GHG Emission Factors Hub). Each factor and its source is shown under a row's ‘Show working’ on Verification, next to the formula and the extracted data.",
  },
  {
    keys: ["scope 2", "location", "market", "location-based", "market-based"],
    answer:
      "Scope 2 is purchased electricity, always reported two ways: location-based uses the grid-average factor for the region (eGRID), while market-based uses supplier-specific or contractual factors. Here location-based is 3,910 tCO₂e and market-based 4,205 tCO₂e.",
  },
  {
    keys: ["scope 1", "combustion", "gas", "diesel", "refrigerant", "fugitive"],
    answer:
      "Scope 1 is direct emissions: stationary combustion (natural gas), mobile combustion (fleet diesel) and fugitive emissions (refrigerant). Only the stationary-gas path is recomputed today; the others read ‘could not check’ because the recompute path isn't built yet.",
  },
  {
    keys: COVERAGE_KEYS,
    answer: !SHOW_COVERAGE
      ? COVERAGE_HIDDEN_ANSWER
      : "Coverage shows what the evidence lets us check: 34 inputs present, 12 missing, 8 not applicable, 5 out of scope — 59 checks in total. It's input readiness, not a pass/fail; the rule engine isn't evaluating assertions yet, so a check with inputs present hasn't been ‘run’.",
  },
  {
    keys: ["held", "exception", "could not check", "outcome"],
    answer:
      "Held means the recompute landed within the 5% tolerance. Exception means it exceeded it — e.g. Kent Cannery natural gas recomputed 1,705 vs 1,540 reported, +10.7%. Could not check means there's no recompute path or the documentation is missing.",
  },
  {
    keys: ["highlight", "extraction", "document", "cross-check", "cross check", "source"],
    answer:
      "In Extraction review the document sits in the middle with the extracted figures highlighted. Clicking a highlight selects its value card on the right; each value can be Accepted, Corrected, or Added to requests. The highlighted 182,400 kWh, for example, ties straight to the electricity line on the invoice.",
  },
  {
    keys: ["cascade", "client", "who", "facilities", "facility"],
    answer:
      "Cascade Provisions Co. is the client under verification — a food producer with three facilities (Tualatin Plant, Kent Cannery, Modesto Bottling), reporting Scope 1 and Scope 2 under California SB 253 at limited assurance.",
  },
  {
    keys: ["sb 253", "sb253", "regulation", "law", "california"],
    answer:
      "California SB 253 (the Climate Corporate Data Accountability Act) requires large companies doing business in California to report Scope 1 and Scope 2 greenhouse-gas emissions with third-party assurance. That assurance engagement is what this workpaper supports.",
  },
  {
    keys: ["requests", "request", "email", "client ask"],
    answer:
      "3 requests are open — 1 sent, 2 raised. Requests are assembled into a single client email; nothing sends from the product. A problem that comes back becomes a new ask linked to the old one.",
  },
  {
    keys: ["assurance", "limited", "opinion", "conclusion", "statement"],
    answer:
      "This is a limited-assurance engagement: the opinion is negative-form — ‘nothing has come to our attention’ that the emissions are materially misstated. The draft statement, verified emissions by scope, and the corrections register are on the Findings and conclusions screen.",
  },
  {
    keys: ["reset", "start over", "restart"],
    answer: "Reset (top-right of the context bar, or the sidebar’s Collapse area) returns the demo to the very start.",
  },
];

export function respond(question: string, page?: NavKey, live = false): string {
  const q = question.toLowerCase();
  let best: { score: number; answer: string } | null = null;
  for (const entry of live ? LIVE_KB : KB) {
    const score = entry.keys.reduce((s, k) => (q.includes(k) ? s + k.length : s), 0);
    if (score > 0 && (!best || score > best.score)) best = { score, answer: entry.answer };
  }
  if (best) return best.answer;
  const brief = page ? (live ? LIVE_BRIEF : PAGE_BRIEF)[page] : undefined;
  if (live) {
    return `I can explain how the figures on this screen are worked out. Try asking about materiality, emission factors, Scope 1 or Scope 2, refrigerants, ${SHOW_COVERAGE ? "coverage, " : ""}or what an outcome means.${
      brief ? ` On this page: ${brief.points[0]}` : ""
    }`;
  }
  return `I can explain the figures and methodology on this screen. Try asking about ${SHOW_COVERAGE ? "coverage, " : ""}materiality, emission factors, Scope 1 vs Scope 2, or a specific outcome.${
    brief ? ` On this page: ${brief.points[0]}` : ""
  }`;
}

const SUGGESTIONS = ["Explain materiality", "What emission factor is used?", ...(SHOW_COVERAGE ? ["What does coverage mean?"] : [])];

/** Starter questions for the connected assistant, per screen. */
const CONNECTED_SUGGESTIONS: Partial<Record<NavKey, string[]>> = {
  dashboard: ["What needs my attention first?", "Where does this engagement stand?"],
  setup: ["What does limited assurance mean here?", "Which facilities are in scope?"],
  evidence: ["Which documents are blocked, and why?", "Which documents still need a facility?"],
  requests: [...(SHOW_COVERAGE ? ["What is still missing?"] : []), "What should I ask the client for next?"],
  coverage: ["What is still missing?", "Which checks are ready?"],
  results: ["Which totals are still counted as 0?", "Which results are not examined yet?"],
  output: ["What is left before the statement can be issued?"],
};

/** The live assistant: the engagement data it may look things up in, and where its links lead. */
export interface AssistantConnection {
  data: AssistantData;
  onOpenDocument: (documentId: string, valueId?: string) => void;
  onNavigate: (key: NavKey) => void;
}

/** Ask Sustentra on the real engagement (B-8): the server answers; the panel opens what it cites and a draft it makes. */
export interface ServerAssistant {
  engagementId: string;
  onOpenCitation: (citation: Citation) => void;
  /** A draft request, to open as a prefilled new-request form. */
  onDraft: (draft: DraftRequest) => void;
}

type ChatItem =
  | { role: "user"; text: string }
  | {
      role: "assistant";
      text: string;
      status?: string;
      streaming?: boolean;
      error?: string;
      canned?: boolean;
      /** Set for a server answer: its citations (the text is plain, with `[ref]` tokens). */
      citations?: Citation[];
      draft?: DraftRequest | null;
    };

/** ``live``: the app is on the engagement's real data, so canned answers explain methods, not demo figures.
 *  ``assistant``: connect to the live assistant (it looks things up in ``data``); without it,
 *  or when the assistant is not connected on this site, the built-in help answers. */
export function AssistantWidget({
  page,
  live = false,
  assistant,
  server,
  open: openProp,
  onOpenChange,
  panelId,
}: {
  page?: NavKey;
  live?: boolean;
  assistant?: AssistantConnection;
  /** The real engagement's Ask Sustentra; takes the place of `assistant` when given. */
  server?: ServerAssistant;
  /** Controlled open state; without it the widget keeps its own. */
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  /** Id of the panel, for the button that opens it (aria-controls). */
  panelId?: string;
}) {
  const [ownOpen, setOwnOpen] = useState(false);
  const open = openProp ?? ownOpen;
  const setOpen = (next: boolean | ((was: boolean) => boolean)) => {
    const value = typeof next === "function" ? next(open) : next;
    if (openProp === undefined) setOwnOpen(value);
    onOpenChange?.(value);
  };
  const [messages, setMessages] = useState<Msg[]>([]);
  const [chat, setChat] = useState<ChatItem[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [offline, setOffline] = useState(false);
  const history = useRef<Message[]>([]);
  const abort = useRef<AbortController | null>(null);
  const bodyRef = useRef<HTMLDivElement>(null);
  const chatMode = Boolean(assistant) || Boolean(server);
  const connected = chatMode && !offline;
  const turns = useRef<AskTurn[]>([]);

  // Brief the current page whenever the panel opens (or the page changes while
  // open). Adjusting state during render on a key change, instead of in an
  // effect, avoids a cascading re-render (react-hooks/set-state-in-effect).
  const briefKey = open ? `open|${page ?? ""}` : "closed";
  const [shownBriefKey, setShownBriefKey] = useState(briefKey);
  if (briefKey !== shownBriefKey) {
    setShownBriefKey(briefKey);
    if (open && !chatMode) {
      const brief = page ? (live ? LIVE_BRIEF : PAGE_BRIEF)[page] : undefined;
      const intro: Msg = {
        role: "assistant",
        text: brief
          ? `${brief.title}\n\n${brief.points.map((p) => `• ${p}`).join("\n")}\n\nAsk me anything about ${live ? "how this works" : "these numbers"}.`
          : "Hi — I'm the Sustentra assistant. Ask me about the numbers, the methodology, or the workflow on any screen.",
      };
      setMessages([intro]);
    }
  }

  useEffect(() => {
    bodyRef.current?.scrollTo({ top: bodyRef.current.scrollHeight });
  }, [messages, chat]);

  useEffect(() => () => abort.current?.abort(), []);

  // Escape closes the open panel.
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  // A cited ref, resolved to what the user recognizes (a few per answer, so a plain lookup).
  const resolve = (kind: ResolvedRef["kind"], id: string): ResolvedRef | null => {
    if (!assistant) return null;
    const { data } = assistant;
    if (kind === "doc") {
      const label = data.evidence.find((d) => d.documentId === id)?.filename ?? data.values.find((v) => v.documentId === id)?.filename;
      return label ? { kind, id, label, onOpen: () => assistant.onOpenDocument(id) } : null;
    }
    if (kind === "val") {
      const v = data.values.find((x) => x.id === id);
      return v
        ? { kind, id, label: `${v.value}${v.unit ? ` ${v.unit}` : ""} · ${v.filename}`, onOpen: () => assistant.onOpenDocument(v.documentId, v.id) }
        : null;
    }
    if (kind === "req") {
      const a = data.asks.find((x) => x.id === id);
      return a ? { kind, id, label: `Request: ${a.source.itemLabel}`, onOpen: () => assistant.onNavigate("requests") } : null;
    }
    if (kind === "chk") {
      const r = (data.coverage ?? []).find((x) => x.ruleId === id);
      return r ? { kind, id, label: r.assertion, onOpen: () => assistant.onNavigate("requests") } : null;
    }
    return { kind, id, label: REFERENCE_LABEL[id] ?? id.replace(/_/g, " ") };
  };

  function sendCanned(t: string) {
    // Built-in help next to live data explains methods only: its fixed figures would be stale.
    if (chatMode) setChat((c) => [...c, { role: "user", text: t }, { role: "assistant", text: respond(t, page, true), canned: true }]);
    else setMessages((m) => [...m, { role: "user", text: t }, { role: "assistant", text: respond(t, page, live) }]);
  }

  async function sendConnected(t: string) {
    if (!assistant) return;
    const controller = new AbortController();
    abort.current = controller;
    setBusy(true);
    setChat((c) => [...c, { role: "user", text: t }, { role: "assistant", text: "", status: "Thinking", streaming: true }]);
    const patch = (next: Partial<Extract<ChatItem, { role: "assistant" }>>) =>
      setChat((c) => {
        const copy = [...c];
        const last = copy[copy.length - 1];
        if (last?.role === "assistant") copy[copy.length - 1] = { ...last, ...next };
        return copy;
      });
    try {
      const { history: next, answer } = await askAssistant(
        t,
        history.current,
        assistant.data,
        page,
        {
          onStepStart: () => patch({ text: "" }),
          onTool: (name) => patch({ status: TOOL_ACTIVITY[name] ?? "Looking things up" }),
          onText: (d) => setChat((c) => {
            const copy = [...c];
            const last = copy[copy.length - 1];
            if (last?.role === "assistant") copy[copy.length - 1] = { ...last, text: last.text + d, status: undefined };
            return copy;
          }),
        },
        controller.signal
      );
      history.current = next;
      patch({ text: answer || "I couldn't finish looking that up. Try asking it a narrower way.", streaming: false, status: undefined });
    } catch (error) {
      if (controller.signal.aborted) return;
      if (error instanceof AssistantUnavailable && (error.status === 503 || error.status === 404)) {
        // Not connected on this site: the built-in help answers instead.
        setOffline(true);
        patch({ text: respond(t, page, true), canned: true, streaming: false, status: undefined });
      } else {
        patch({ text: "", error: error instanceof Error ? error.message : "The assistant could not answer.", streaming: false, status: undefined });
      }
    } finally {
      setBusy(false);
    }
  }

  /** One question to the server: plain text with chips for its citations, and a draft request when it made one. */
  async function sendServer(t: string) {
    if (!server) return;
    const controller = new AbortController();
    abort.current = controller;
    setBusy(true);
    setChat((c) => [...c, { role: "user", text: t }, { role: "assistant", text: "", status: "Thinking", streaming: true }]);
    const patch = (next: Partial<Extract<ChatItem, { role: "assistant" }>>) =>
      setChat((c) => {
        const copy = [...c];
        const last = copy[copy.length - 1];
        if (last?.role === "assistant") copy[copy.length - 1] = { ...last, ...next };
        return copy;
      });
    try {
      const answer = await askSustentra(server.engagementId, t, turns.current, controller.signal);
      turns.current = [...turns.current, { role: "user", text: t }, { role: "assistant", text: answer.answer }];
      patch({ text: answer.answer, citations: answer.citations, draft: answer.draft_request, streaming: false, status: undefined });
    } catch (error) {
      if (controller.signal.aborted) return;
      patch({ text: "", error: askErrorMessage(error), streaming: false, status: undefined });
    } finally {
      setBusy(false);
    }
  }

  function send(text: string) {
    const t = text.trim();
    if (!t || busy) return;
    setInput("");
    if (connected && server) void sendServer(t);
    else if (connected) void sendConnected(t);
    else sendCanned(t);
  }

  const suggestions = chatMode ? (page && CONNECTED_SUGGESTIONS[page]) || ["What needs my attention first?"] : SUGGESTIONS;

  return (
    <>
      {open ? (
        <section className="s1-ai" id={panelId} role="dialog" aria-label="Sustentra assistant">
          <header className="s1-ai__head">
            <span className="s1-ai__brand-tile" aria-hidden>
              <IconSparkle />
            </span>
            <span className="s1-ai__brand-info">
              <span className="s1-ai__brand-name">Ask Sustentra</span>
              {chatMode ? <span className={`s1-ai__badge${connected ? "" : " is-off"}`}>{connected ? "AI" : "Built-in help"}</span> : null}
            </span>
            <span className="s1-ai__headactions">
              {chatMode && chat.length ? (
                <button
                  className="s1-button s1-button--icon s1-ai__new"
                  type="button"
                  aria-label="New chat"
                  onClick={() => {
                    abort.current?.abort();
                    history.current = [];
                    turns.current = [];
                    setChat([]);
                    setBusy(false);
                  }}
                >
                  <IconCompose aria-hidden />
                </button>
              ) : null}
              <button className="s1-button s1-button--icon s1-ai__close" type="button" aria-label="Close" onClick={() => setOpen(false)}>
                <IconClose aria-hidden />
              </button>
            </span>
          </header>
          <div className="s1-ai__body" ref={bodyRef}>
            {chatMode ? (
              <>
                {chat.length === 0 ? (
                  <div className="s1-ai__start">
                    <p className="s1-ai__start-prompt">What do you want to know?</p>
                  </div>
                ) : null}
                {chat.map((m, i) =>
                  m.role === "user" ? (
                    <div key={i} className="s1-ai__msg s1-ai__msg--user">
                      {m.text}
                    </div>
                  ) : (
                    <div key={i} className={`s1-ai__msg s1-ai__msg--assistant${m.error ? " is-error" : ""}`} aria-live="polite" role={m.error ? "alert" : undefined}>
                      {m.status ? (
                        <span className="s1-ai__status">
                          <span className="s1-ai__dots" aria-hidden />
                          {m.status}…
                        </span>
                      ) : null}
                      {m.error ? (
                        <span className="s1-ai__error-body">
                          <IconWarning aria-hidden />
                          {m.error}
                        </span>
                      ) : m.text ? (
                        <>
                          {!m.canned ? (
                            <span className="s1-ai__asst-head" aria-hidden>
                              <span className="s1-ai__asst-tile"><IconSparkle /></span>
                              Sustentra
                            </span>
                          ) : null}
                          {m.canned ? (
                            m.text
                          ) : m.citations && server ? (
                            <ServerAnswer text={m.text} citations={m.citations} onOpen={server.onOpenCitation} />
                          ) : (
                            <AnswerText text={m.text} resolve={resolve} />
                          )}
                          {m.draft && server ? (
                            <button className="s1-button s1-button--compact" type="button" onClick={() => server.onDraft(m.draft!)}>
                              New request
                            </button>
                          ) : null}
                        </>
                      ) : null}
                      {!m.streaming && !m.error && !m.canned && m.text ? <span className="s1-ai__disclaimer">AI answer · check the linked sources</span> : null}
                    </div>
                  )
                )}
              </>
            ) : (
              messages.map((m, i) => (
                <div key={i} className={`s1-ai__msg s1-ai__msg--${m.role}`}>
                  {m.text}
                </div>
              ))
            )}
          </div>
          <div className="s1-ai__sugs">
            {suggestions.map((s) => (
              <button key={s} className="s1-ai__sug" type="button" disabled={busy} onClick={() => send(s)}>
                <span>{s}</span>
                <IconArrowRight aria-hidden />
              </button>
            ))}
          </div>
          <form
            className="s1-ai__input"
            onSubmit={(e) => {
              e.preventDefault();
              send(input);
            }}
          >
            <input
              className="s1-input s1-input--bare"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder={chatMode ? "Ask about this engagement…" : "Ask about this page…"}
              aria-label="Ask the assistant"
              maxLength={2000}
            />
            <button className="s1-button s1-button--icon-pri" type="submit" aria-label="Send" disabled={busy}>
              <IconSend aria-hidden />
            </button>
          </form>
        </section>
      ) : null}
    </>
  );
}

const REFERENCE_LABEL: Record<string, string> = {
  sb253: "California SB 253",
  ghg_protocol_scopes: "GHG Protocol scopes",
  scope2_methods: "Scope 2 methods",
  materiality: "Materiality",
  limited_assurance: "Limited assurance",
  emission_factors: "Emission factors",
  refrigerants: "Refrigerant method",
  coverage: "Coverage",
  review_states: "Review states",
  requests: "Requests",
  sustentra_workflow: "Sustentra workflow",
};
