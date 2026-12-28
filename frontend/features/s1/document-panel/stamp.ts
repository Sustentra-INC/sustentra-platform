/** The sign-off stamp's words: "Accepted by CQ · 12/27/26, 2:41 PM" (sheet, Accept). */

/** Initials worked from the name, only for a server that sends none (the stamp shows Setup's). A person with no name is known by an email, which is never shown: its first letter stands. */
export function stampInitials(name: string): string {
  const words = name.split("@")[0].split(/[\s._-]+/).filter(Boolean);
  const first = words[0]?.[0] ?? "";
  const last = words.length > 1 ? words[words.length - 1][0] : "";
  return (first + last).toUpperCase();
}

export function formatStampTime(iso: string): string {
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return "";
  const two = (n: number) => String(n).padStart(2, "0");
  return `${two(at.getMonth() + 1)}/${two(at.getDate())}/${two(at.getFullYear() % 100)}, ${at.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" })}`;
}
