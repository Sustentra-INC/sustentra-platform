import { formatPeriod } from "../utils/formatPeriod";

/** "16 Jan" for a plain date (the server's follow-up day, UTC), "9 Jan, 09:49" for a time; the year only when it is not
 *  this one. */
const dayOnly = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });

const thisYear = (date: Date) => date.getFullYear() === new Date().getFullYear();

export function shortDay(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso : dayOnly.format(date);
}

export function dayOf(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", ...(thisYear(date) ? {} : { year: "numeric" }) }).format(date);
}

export function messageTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return new Intl.DateTimeFormat("en-GB", {
    day: "numeric",
    month: "short",
    ...(thisYear(date) ? {} : { year: "numeric" }),
    hour: "2-digit",
    minute: "2-digit",
  }).format(date);
}

/** Received dates in the words the missing ones use ("Jan to Aug 2025"); part months keep their days. */
export function monthsSpan(start: string | null, end: string | null): string {
  const from = new Date(`${start}T00:00:00Z`);
  const to = new Date(`${end}T00:00:00Z`);
  const whole = from.getUTCDate() === 1 && new Date(to.getTime() + 86_400_000).getUTCDate() === 1;
  if (!start || !end || !whole || from > to) return formatPeriod(start, end);
  const month = (date: Date) => date.toLocaleDateString("en-US", { month: "short", timeZone: "UTC" });
  const [a, b] = [from.getUTCFullYear(), to.getUTCFullYear()];
  if (a !== b) return `${month(from)} ${a} to ${month(to)} ${b}`;
  return from.getUTCMonth() === to.getUTCMonth() ? `${month(from)} ${a}` : `${month(from)} to ${month(to)} ${b}`;
}
