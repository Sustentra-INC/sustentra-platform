import { reviewerName } from "./ProvenanceLabel";

type Member = { name: string; login: string; email?: string };

/** The person's full name for an actor given as a name, email or login; undefined where none is known (an email is
 *  never shown in a name's place). */
export function fullName(actor: string | null | undefined, team: Member[] = []): string | undefined {
  if (!actor || actor === "Reviewer") return undefined;
  const key = actor.trim().toLowerCase();
  const member = team.find((m) => [m.email, m.login].some((v) => v?.toLowerCase() === key));
  const name = (member?.name || actor).trim();
  return name.includes("@") || reviewerName(name) === "a reviewer" ? undefined : name;
}

/** Initials, with the person's full name on hover and to screen readers. */
export function Initials({ name, children }: { name?: string | null; children: string }) {
  const full = fullName(name);
  if (!full || full === children) return <>{children}</>;
  return (
    <span role="img" aria-label={full} title={full}>
      {children}
    </span>
  );
}
