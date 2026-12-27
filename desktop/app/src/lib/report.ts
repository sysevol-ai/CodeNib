import { useSyncExternalStore } from "react";
import { invoke } from "./backend";

// Reports of a problem. Nothing leaves the Mac by itself: a report is shown in
// full first. Going on opens a form on GitHub with it filled in, so GitHub gets
// the text then; it is public once the person submits the form.

const FORM = "https://github.com/sysevol-ai/CodeNib/issues/new";
/** GitHub refuses a longer address than some 8,000 characters. */
const LONGEST = 3000;

export interface About {
  version: string;
  system: string;
  /** What the app process wrote down when it last ran into an error. */
  last_error: string | null;
}

let about: Promise<About> | null = null;
export const aboutApp = () => (about ??= invoke<About>("about_app"));

/** An error in few lines, without the name of the person's home folder. */
export function errorText(error: unknown): string {
  const said = error instanceof Error ? `${error.name}: ${error.message}` : String(error);
  // WebKit's stack leaves the message out; Chromium's repeats it.
  const stack = error instanceof Error ? (error.stack ?? "").split("\n").filter((line) => line.trim() && !said.includes(line.trim())) : [];
  return withoutHome([said, ...stack.slice(0, 12)].join("\n"));
}

export const withoutHome = (text: string) => text.replace(/\/(?:Users|home)\/[^/\s"']+/g, "~").slice(0, LONGEST);

export function reportAddress(app: About | null, error: string): string {
  const url = new URL(FORM);
  url.searchParams.set("template", "bug_report.yml");
  url.searchParams.set("title", "[Mac app] ");
  url.searchParams.set("environment", environment(app));
  if (error) url.searchParams.set("error", error);
  return url.toString();
}

export const environment = (app: About | null) => (app ? `CodeNib for macOS ${app.version}, macOS ${app.system}` : "CodeNib for macOS");

/** The report that is open: the error it is about, or "" for none. */
let open: string | null = null;
const listeners = new Set<() => void>();
export function openReport(error: string | null) {
  open = error;
  listeners.forEach((tell) => tell());
}

export function useReport(): string | null {
  return useSyncExternalStore(
    (tell) => {
      listeners.add(tell);
      return () => listeners.delete(tell);
    },
    () => open,
  );
}
