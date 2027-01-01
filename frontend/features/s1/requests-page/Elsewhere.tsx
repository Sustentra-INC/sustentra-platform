import type { Ask } from "../types/requests";
import { withRequestOpen, type PageState, type UpdatePage } from "./pageState";
import { T } from "./text";

/** A change that failed, said wherever the person is; a click opens what it failed on. */
export function Elsewhere({
  page,
  update,
  asks,
  openId,
  lines,
  onOpen,
}: {
  page: PageState;
  update: UpdatePage;
  asks: Ask[];
  /** The request on screen, which says its own failure. */
  openId?: string;
  /** Also say the Inquiry list's failures: for screens other than Requests, where its own banner is not drawn. */
  lines?: boolean;
  onOpen?: () => void;
}) {
  const failed = Object.entries(page.drafts).flatMap(([id, d]) => {
    const why = d.problem ?? d.closeProblem;
    if (!why || id === openId) return [];
    const open = () => update((p) => withRequestOpen(p, id));
    return [{ id, text: T.failedElsewhere(asks.find((a) => a.id === id)?.source.itemLabel ?? "", why), open }];
  });
  if (lines)
    for (const [id, why] of Object.entries(page.inquiry.problems)) {
      if (!why) continue;
      const open = () => update((p) => ({ ...p, list: "inquiry" as const, inquiry: { ...p.inquiry, selected: id, follow: true } }));
      failed.push({ id: `line-${id}`, text: T.failedElsewhere(T.inquiry.list, why), open });
    }
  return failed.map((f) => (
    <div key={f.id} className="s1-system-banner" role="alert">
      <strong>{T.changeNotSaved}</strong>
      <button
        type="button"
        className="s1-linklike"
        onClick={() => {
          f.open();
          onOpen?.();
        }}
      >
        {f.text}
      </button>
    </div>
  ));
}
