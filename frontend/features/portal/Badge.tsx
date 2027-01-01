import { initials } from "../s1/utils/personAvatar";
import styles from "./portal.module.css";

/** The initials badge: the audit team in indigo, the client in blue. */
export function Badge({ kind, name, small = false }: { kind: "team" | "client"; name: string | null; small?: boolean }) {
  return (
    <span
      className={`s1-team-avatar s1-team-avatar--${small ? "sm" : "md"} ${kind === "team" ? styles.badgeTeam : styles.badgeClient}`}
      title={name ?? undefined}
      aria-hidden="true"
    >
      {name ? initials(name) : ""}
    </span>
  );
}
