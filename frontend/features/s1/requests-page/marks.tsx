import { initials } from "../utils/personAvatar";
import type { ListStatus } from "./api";
import { T } from "./text";

type Status = ListStatus | "done";

const SHAPE: Record<Status, string> = {
  draft: "s1-rq-dash",
  sent: "s1-rq-ring",
  pending: "s1-rq-diamond",
  closed: "s1-rq-circle",
  withdrawn: "s1-rq-dash",
  done: "s1-rq-circle",
};

/** A status as its mark alone (the sheet's Glossary): the word on hover and for screen readers. */
export function StatusMark({ status }: { status: Status }) {
  const word = T.status[status] ?? status;
  return <span role="img" aria-label={word} title={word} className={`s1-rq-mark ${SHAPE[status] ?? "s1-rq-dash"}`} />;
}

/** Initials: the audit team in indigo, the client in blue; the full name on hover and for screen readers. */
export function Badge({ name, kind }: { name: string; kind: "team" | "client" }) {
  return (
    <span
      role="img"
      aria-label={name}
      title={name}
      className={`s1-team-avatar s1-team-avatar--md ${kind === "team" ? "s1-rq-badge-team" : "s1-rq-badge-client"}`}
    >
      {initials(name)}
    </span>
  );
}

export function IconBell() {
  return (
    <svg className="s1-rq-bell" viewBox="0 0 24 24" aria-hidden="true">
      <path d="M6 9a6 6 0 0 1 12 0c0 6 2 7 2 7H4s2-1 2-7M10 20a2 2 0 0 0 4 0" />
    </svg>
  );
}
