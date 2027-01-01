/** Matches the innermost element whose whole text matches, where initials are their own element inside a sentence. */
export const said = (words: RegExp) => (_: string, el: Element | null) =>
  Boolean(el) && words.test(el!.textContent ?? "") && !Array.from(el!.children).some((c) => words.test(c.textContent ?? ""));
