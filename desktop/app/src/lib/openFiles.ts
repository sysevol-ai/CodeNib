// The files open in each checkout: a tab each over the editor, as they were
// opened, and one more that stands beside the file in view. A worktree has its
// own: the same path there is another file.

import { useSyncExternalStore } from "react";

interface Open {
  tabs: string[];
  beside: string | null;
}

const KEY = "codenib.open-files";
const NONE: Open = { tabs: [], beside: null };
/** Worktrees come and go; the ones last used are remembered. */
const KEPT = 40;
let all: Record<string, Open> = {};
try {
  all = JSON.parse(localStorage.getItem(KEY) ?? "{}") ?? {};
} catch {
  // Nothing was open, then.
}
const heard = new Set<() => void>();

/** Where files are open: a repository, or one of its other checkouts. */
export const placeOf = (repo: string, checkout?: string) => (checkout ? `${repo}\n${checkout}` : repo);

function set(place: string, next: Open) {
  const { [place]: _, ...rest } = all;
  all = Object.fromEntries([...Object.entries(rest), [place, next]].slice(-KEPT));
  try {
    localStorage.setItem(KEY, JSON.stringify(all));
  } catch {
    // Forgotten next time only.
  }
  heard.forEach((f) => f());
}

export function useOpenFiles(place: string): Open {
  return useSyncExternalStore(
    (f) => {
      heard.add(f);
      return () => heard.delete(f);
    },
    () => all[place] ?? NONE,
  );
}

/** A file came into view: it has a tab from then on, after the one it was
 *  opened from. */
export function fileOpened(place: string, file: string, from?: string) {
  const now = all[place] ?? NONE;
  if (now.tabs.includes(file)) return;
  const at = from ? now.tabs.indexOf(from) : -1;
  const tabs = [...now.tabs];
  tabs.splice(at < 0 ? tabs.length : at + 1, 0, file);
  set(place, { ...now, tabs });
}

/** Close a tab; the file to show in its place, if there is one. */
export function closeFile(place: string, file: string): string | undefined {
  const now = all[place] ?? NONE;
  const at = now.tabs.indexOf(file);
  const tabs = now.tabs.filter((t) => t !== file);
  set(place, { tabs, beside: now.beside === file ? null : now.beside });
  return tabs[Math.min(Math.max(at, 0), tabs.length - 1)];
}

export function closeOthers(place: string, file: string) {
  set(place, { tabs: [file], beside: null });
}

export function showBeside(place: string, file: string | null) {
  const now = all[place] ?? NONE;
  const tabs = !file || now.tabs.includes(file) ? now.tabs : [...now.tabs, file];
  set(place, { tabs, beside: file });
}
