// The opt-in usage log. When the person turns it on in Accounts, the app
// counts, per day, which kinds of views and actions they used. The app
// process keeps only the names listed in its own allowlist (usage.rs), so
// nothing else (no repository, path, code or text) can reach the file.

import { backend } from "./backend";
import type { View } from "./store";

export type UsageEvent =
  | "app.open"
  | "app.active"
  | "view.home"
  | "view.inbox"
  | "view.page"
  | "view.page.checkout"
  | "view.files"
  | "view.files.checkout"
  | "view.map"
  | "view.review"
  | "view.revision"
  | "note.add"
  | "task.question"
  | "task.change"
  | "task.request"
  | "task.followup"
  | "task.accept"
  | "task.reject"
  | "history.record"
  | "repo.add";

let enabled = false;

/** Today on this Mac's calendar, as `YYYY-MM-DD`. */
export function today(): string {
  const now = new Date();
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

/** Remember whether the log is on, so nothing is sent to the app when it is off. */
export function usageEnabled(on: boolean): void {
  enabled = on;
}

export function track(event: UsageEvent): void {
  if (!enabled) return;
  // Counting is a convenience; it must never disturb the window.
  backend.usageRecord(today(), event).catch(() => undefined);
}

/** The event for opening a view. */
export function viewEvent(view: View): UsageEvent {
  const other = "checkout" in view && !!view.checkout;
  switch (view.kind) {
    case "page":
      return other ? "view.page.checkout" : "view.page";
    case "files":
      return other ? "view.files.checkout" : "view.files";
    default:
      return `view.${view.kind}` as UsageEvent;
  }
}

/** The event for a request to a repository's service, if it is one we count. */
export function apiEvent(method: string, path: string, body: unknown): UsageEvent | null {
  if (method === "GET") return /\/memory\/record\?/.test(path) ? "history.record" : null;
  if (method !== "POST") return null;
  const rest = path.replace(/^\/api\/repos\/[^/]+/, "");
  if (rest === "/annotations") {
    // A question or a change becomes a task for the agent; a note stays a note.
    const kind = (body as { kind?: string } | null)?.kind;
    if (kind === "note") return "note.add";
    if (kind === "question") return "task.question";
    if (kind === "change") return "task.change";
    if (kind === "request") return "task.request";
    return null;
  }
  if (/^\/tasks\/[^/]+\/messages$/.test(rest)) return "task.followup";
  if (/^\/tasks\/[^/]+\/accept$/.test(rest)) return "task.accept";
  if (/^\/tasks\/[^/]+\/reject$/.test(rest)) return "task.reject";
  return null;
}
