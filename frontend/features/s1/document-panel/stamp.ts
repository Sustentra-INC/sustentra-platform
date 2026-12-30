import { reviewerName } from "../components/ProvenanceLabel";

/** The sign-off stamp's words: "Accepted by CQ · 12/27/26, 2:41 PM" (sheet, Accept). */

/** Initials worked from the name, only for a server that sends none (the stamp shows Setup's). A person with no name is known by an email, which is never shown: its first letter stands. */
export function stampInitials(name: string): string {
  const words = name.split("@")[0].split(/[\s._-]+/).filter(Boolean);
  const first = words[0]?.[0] ?? "";
  const last = words.length > 1 ? words[words.length - 1][0] : "";
  return (first + last).toUpperCase();
}

/** As the server works them from an email (``team_initials_for``), so a label reads the same before and after a reload. */
function emailInitials(email: string): string {
  const words = email.split("@")[0].split(/[._\-+\s]+/).filter((w) => /\p{L}/u.test(w));
  const picked = words.length > 1 ? [words[0], words[words.length - 1]] : words;
  return picked.map((w) => (w.match(/\p{L}/u)?.[0] ?? "").toUpperCase()).join("");
}

/**
 * Who a record entry is signed by, as initials: the server's, else the Setup team member's (by email, login or name),
 * else worked from the name. An entry with no person ("Reviewer") is left as it is.
 */
export function signerInitials(actor: string, given?: string, team: { name: string; login: string; email?: string; initials?: string }[] = []): string {
  if (given) return given;
  if (!actor || actor === "Reviewer") return actor;
  if (reviewerName(actor) === "a reviewer") return "a reviewer"; // an id names nobody
  const key = actor.trim().toLowerCase();
  const member = team.find((m) => [m.email, m.login].some((v) => v?.toLowerCase() === key)) ?? team.find((m) => m.name === actor.trim());
  // An email with no letter before the @ gives no initials, and is never shown in their place.
  const unnamed = actor.includes("@") ? "a reviewer" : actor;
  if (member) return member.initials || stampInitials(member.name) || unnamed;
  return (actor.includes("@") ? emailInitials(actor) : stampInitials(actor)) || unnamed;
}

export function formatStampTime(iso: string): string {
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return "";
  const two = (n: number) => String(n).padStart(2, "0");
  return `${two(at.getMonth() + 1)}/${two(at.getDate())}/${two(at.getFullYear() % 100)}, ${at.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" })}`;
}
