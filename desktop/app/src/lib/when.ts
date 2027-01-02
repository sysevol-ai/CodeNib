// When something was, in words. The short form of a list ("3 min", "Yesterday")
// is `ago` in model.ts.

import { ago } from "./model";

/** "12 min ago", "just now", "yesterday": the same age in a sentence. */
export function agoSaid(iso: string | undefined): string {
  const short = ago(iso ?? "");
  return short === "now" ? "just now" : short === "Yesterday" ? "yesterday" : short && `${short} ago`;
}

/** "Dec 1", and "Dec 1, 2025" once it could be taken for a later one: in
 *  January last month's day needs no year. */
export function day(iso: string): string {
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return "";
  const year = Math.abs(Date.now() - at.getTime()) < 300 * 86_400_000 ? undefined : "numeric";
  return at.toLocaleDateString(undefined, { month: "short", day: "numeric", year });
}

/** "today", "3 days ago", "1 month ago": how old something is, in a sentence. */
export function longAgo(iso: string | null): string {
  const then = Date.parse(iso ?? "");
  if (!Number.isFinite(then)) return "";
  const days = Math.floor((Date.now() - then) / 86_400_000);
  const say = (n: number, unit: string) => `${n} ${unit}${n === 1 ? "" : "s"} ago`;
  if (days < 1) return "today";
  if (days < 30) return say(days, "day");
  if (days < 365) return say(Math.floor(days / 30), "month");
  return say(Math.floor(days / 365), "year");
}
