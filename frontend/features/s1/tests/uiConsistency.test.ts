import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";

import { describe, expect, it } from "vitest";

/**
 * The design system's guard (S-12b): every control is one of the shared parts, and every class a screen uses has a
 * rule. A new raw control or a class with no CSS fails here, so the screens cannot drift apart again.
 */

const FEATURES = join(process.cwd(), "features");
const FOLDERS = ["s1", "auth", "admin", "tasks"];
const STYLES = ["sustentra-tokens.css", "s1-workpaper.css", "s1-document-panel.css", "s1-demo-documents.css"].map((name) => join(FEATURES, "s1", "styles", name));

function tsxFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return ["tests", "__tests__", "fixtures"].includes(name) ? [] : tsxFiles(path);
    return name.endsWith(".tsx") ? [path] : [];
  });
}

const FILES = FOLDERS.flatMap((folder) => tsxFiles(join(FEATURES, folder))).map((path) => ({
  rel: relative(FEATURES, path),
  source: readFileSync(path, "utf8"),
}));

/** The text of a JSX attribute's value starting at `from` (just after `name=`): a quoted string or a balanced {…}. */
function attributeValue(source: string, from: number): string {
  if (source[from] === '"') return source.slice(from, source.indexOf('"', from + 1) + 1);
  if (source[from] !== "{") return "";
  let depth = 0;
  for (let i = from; i < source.length; i += 1) {
    if (source[i] === "{") depth += 1;
    if (source[i] === "}") depth -= 1;
    if (depth === 0) return source.slice(from, i + 1);
  }
  return "";
}

/** Every className value in a file, with the line it is on. */
function classNames(source: string): { line: number; value: string }[] {
  const found: { line: number; value: string }[] = [];
  for (const match of source.matchAll(/\bclassName=/g)) {
    const at = match.index + match[0].length;
    found.push({ line: source.slice(0, at).split("\n").length, value: attributeValue(source, at) });
  }
  return found;
}

/** The whole `s1-…` class names written out in a className value. A prefix a template finishes (`s1-state--${x}`) is
 *  not a whole name and is left out. */
function wholeClasses(value: string): string[] {
  return [...value.matchAll(/s1-[a-z0-9]+(?:[_-]+[a-z0-9]+)*/g)]
    .filter((m) => {
      const next = value.slice(m.index + m[0].length, m.index + m[0].length + 3);
      return !/^(?:--?|__)?\$\{/.test(next) && !/^[_-]/.test(next);
    })
    .map((m) => m[0]);
}

describe("every class a screen uses has a CSS rule", () => {
  /** Classes that are hooks, not looks: a test or a script finds the element by them. */
  const HOOKS: Record<string, string> = {
    "s1-cp-co": "the calculation trace test finds the company-figure rows by it",
    "s1-sch-history": "the evidence tree test finds the schedule's history by it",
    "s1-upq__row": "the upload tests count the queue's rows by it",
    "s1-vw-gasrow": "the live results test finds the gas rows by it",
    "s1-modal__close": "the Dialog skips its own close button when it moves focus into the window",
    "s1-signoff__cancel": "Sign-off returns focus to this button after a confirm closes",
    "s1-signoff__review": "Sign-off returns focus to this button after a confirm closes",
    "s1-signoff__again": "Sign-off returns focus to this button after a confirm closes",
  };

  it("in the shared stylesheets, for s1-… classes", () => {
    const css = STYLES.map((path) => readFileSync(path, "utf8")).join("\n");
    const ruled = new Set([...css.matchAll(/\.(s1-[A-Za-z0-9_-]+)/g)].map((m) => m[1]));
    const missing = new Set<string>();
    for (const file of FILES)
      for (const { line, value } of classNames(file.source))
        for (const name of wholeClasses(value)) if (!ruled.has(name) && !HOOKS[name]) missing.add(`${name} (${file.rel}:${line})`);
    expect([...missing].sort()).toEqual([]);
  });

  it("in the folder's CSS module, for styles.… classes", () => {
    const modules: Record<string, string> = {
      auth: readFileSync(join(FEATURES, "auth", "auth.module.css"), "utf8"),
      admin: readFileSync(join(FEATURES, "admin", "admin.module.css"), "utf8"),
    };
    const missing = new Set<string>();
    for (const file of FILES) {
      const from = file.source.match(/import styles from "([^"]+)\.module\.css"/)?.[1];
      if (!from) continue;
      const css = modules[from.includes("auth") ? "auth" : "admin"];
      for (const m of file.source.matchAll(/\bstyles\.([A-Za-z][A-Za-z0-9]*)/g))
        if (!new RegExp(`\\.${m[1]}\\b`).test(css)) missing.add(`styles.${m[1]} (${file.rel})`);
    }
    expect([...missing].sort()).toEqual([]);
  });
});

describe("every control is a shared part", () => {
  /** The shared parts themselves: their own buttons and fields are the standard. */
  const SHARED_PARTS = new Set([
    "s1/components/Dropdown.tsx",
    "s1/components/DateRangePicker.tsx",
    "s1/components/ActionMenu.tsx",
    "s1/components/InfoTip.tsx",
    "s1/components/Dialog.tsx",
    "s1/components/calc-trace/ChoicePills.tsx",
    "s1/components/Toast.tsx",
  ]);


  const SHARED_BUTTON = ["s1-button", "s1-linklike", "s1-doc-link", "s1-tab", "s1-ws-factab", "s1-chip__remove"];
  const SHARED_INPUT = ["s1-input", "s1-checkbox", "s1-file-input"];

  /** Buttons that are a designed part of one surface, not a general button, with the reason. */
  const DESIGNED_BUTTONS: Record<string, string> = {
    // The app shell.
    "s1-side__switcher": "the engagement switcher at the top of the side bar",
    "s1-side__item": "a destination in the side bar",
    "s1-side__account": "the signed-in person at the foot of the side bar",
    "s1-side__toggle": "collapses the side bar",
    "s1-toprow__search": "the search bar in the top row: it looks like a field and opens the search panel",
    "s1-toprow__ask": "the Ask Sustentra pill in the top row",
    "s1-ctx__summary": "the engagement line that opens its details",
    "s1-searchpanel__esc": "the Esc key hint that also closes search",
    "s1-bell__item": "a notification row in the bell's list",
    // A header that folds its own section.
    "s1-vp-foldbtn": "a Verification box, category or Level 2 name that folds what is under it",
    "s1-vp-headbtn": "a Verification column header that opens the column's window",
    "s1-vp-radio": "one of the two choices (Net, Absolute) in the Difference column's window",
    "s1-mr-group__head": "a Methodology group header that folds the group",
    "s1-mb-expand": "the chevron that opens a Methodology row",
    "s1-mb-boxtoggle": "a Methodology box title that folds the box",
    "s1-rc__head": "a recalculation section header that folds the section",
    "s1-rc__awaithead": "the values-awaiting-review line on Verification that folds its list of documents",
    "s1-vw-box__head": "a Verification box header that folds the box",
    "s1-et-fold-btn": "expand all and collapse all at the top of the evidence tree",
    "s1-et-toggle": "the chevron that folds an evidence tree node",
    "s1-ws-gr__toggle": "a document-type group header that folds the group",
    "s1-reqtree-toggle": "the chevron that folds a request category",
    "s1-reqtree-title": "a request category name that folds the category",
    // A whole row or card that opens something.
    "s1-dash__card": "a dashboard section: the whole card opens the page its figures come from",
    "s1-vw-rowbtn": "a Verification table row: the whole row opens its working",
    "s1-filepop__opt": "a row in the reply-file placement list",
    "s1-filepop__suggest": "the suggested placement card in the reply-file list",
    "s1-ai__sug": "a suggested question in the assistant: the whole row asks it",
    // A figure or a mark that opens its source.
    "s1-cp-src": "a dotted source figure that opens the document it came from",
    "s1-vw-input": "an input figure that opens its source pane",
    "s1-ai__ref": "a reference in an assistant answer that opens what it cites",
    "s1-explain__btn": "the words that open Sustentra's AI explanation, inline in a sentence",
    "s1-pv__box": "a highlight on a document page",
    "markClass(": "a highlight in a document's text or sheet",
    "s1-cv__tab": "a sheet tab under a spreadsheet",
    "s1-dd-hl": "a highlight on a demo document",
    "s1-dd-fig": "a figure on a demo document that opens its value",
    "s1-dd-pick": "the pick-on-the-document toggle",
    "s1-sch-values__btn": "the file icon in the accepted values table that opens the row's document",
    // The document panel (Claire's document review design).
    "s1-dp-add": "the dashed row that adds a description or reference information",
    "s1-dp-del": "the × that deletes a value or a pair",
    "s1-dp-seg__opt": "Period or Date on the period field",
    "s1-dp-sel__item": "an item in the menus over selected text",
    // A chip that filters or jumps.
    "s1-ws-count": "a status count that filters the By document type list",
    "s1-xr-filter": "a state filter chip in document review",
    "s1-ws-marker": "a note or request marker on a document row that opens it",
    "s1-mb-summary__chip": "an item chip in the Methodology summary that jumps to its row",
  };

  /** Fields that are a designed part of one surface, with the reason. */
  const DESIGNED_INPUTS: Record<string, string> = {
    "styles.otpBox": "one digit of the sign-in code: six large boxes, as designed",
  };

  interface Control {
    tag: string;
    where: string;
    className: string;
    type: string;
    /** The class of the label the control sits in, if any (a search field and a switch wrap their input). */
    label: string;
  }

  function controls(rel: string, source: string): Control[] {
    const found: Control[] = [];
    for (const match of source.matchAll(/<(button|input|select|textarea)\b/g)) {
      // The tag runs to the first ">" outside braces and quotes.
      let depth = 0;
      let end = match.index;
      for (; end < source.length; end += 1) {
        const ch = source[end];
        if (ch === "{") depth += 1;
        else if (ch === "}") depth -= 1;
        else if (ch === ">" && depth === 0 && source[end - 1] !== "=") break;
      }
      const tag = source.slice(match.index, end + 1);
      const classAt = tag.search(/\bclassName=/);
      const before = source.slice(0, match.index);
      const openLabel = before.lastIndexOf("<label");
      const inLabel = openLabel > before.lastIndexOf("</label>");
      found.push({
        tag: match[1],
        where: `${rel}:${before.split("\n").length}`,
        className: classAt < 0 ? "" : attributeValue(tag, classAt + "className=".length),
        type: tag.match(/\btype="([a-z]+)"/)?.[1] ?? "",
        label: inLabel ? (source.slice(openLabel, match.index).match(/className="([^"]*)"/)?.[1] ?? "") : "",
      });
    }
    return found;
  }

  const ALL = FILES.filter((f) => !SHARED_PARTS.has(f.rel)).flatMap((f) => controls(f.rel, f.source));
  const has = (className: string, names: string[]) => names.some((name) => className.includes(name));

  it("no native select: a choice from a list is the shared Dropdown", () => {
    expect(ALL.filter((c) => c.tag === "select").map((c) => c.where)).toEqual([]);
  });

  it("every button is a shared button, link or tab", () => {
    const odd = ALL.filter((c) => c.tag === "button" && !has(c.className, SHARED_BUTTON) && !has(c.className, Object.keys(DESIGNED_BUTTONS)));
    expect(odd.map((c) => `${c.where} ${c.className || "(no class)"}`)).toEqual([]);
  });

  it("every toast is the shared Toast (useToast): no screen keeps its own line, timer or class", () => {
    const own = FILES.filter((f) => !SHARED_PARTS.has(f.rel)).flatMap((f) =>
      f.source
        .split("\n")
        .map((line, i) => ({ line, where: `${f.rel}:${i + 1}` }))
        .filter(({ line }) => /\bsetToast\b|className=["{`][^>]*toast/i.test(line))
        .map(({ where, line }) => `${where} ${line.trim()}`)
    );
    expect(own).toEqual([]);
  });

  it("every input and textarea is a shared field", () => {
    const odd = ALL.filter((c) => {
      if (c.tag === "textarea") return !c.className.includes("s1-textarea");
      if (c.tag !== "input") return false;
      if (c.type === "hidden" || has(c.className, SHARED_INPUT) || has(c.className, Object.keys(DESIGNED_INPUTS))) return false;
      // The search field and the switch are shared parts that wrap a bare input in their label.
      return !/\bs1-(search|switch)\b/.test(c.label);
    });
    expect(odd.map((c) => `${c.where} ${c.className || "(no class)"}`)).toEqual([]);
  });

  it("the primary button is declared once: one .s1-button--pri rule on its own", () => {
    const css = readFileSync(STYLES[1], "utf8");
    const bare = css.match(/^\.s1-button--pri\s*\{/gm) ?? [];
    expect(bare).toHaveLength(1);
  });
});
