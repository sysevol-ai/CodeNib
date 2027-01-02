import { useSyncExternalStore } from "react";

/** Threads pinned to the top of a repository's list, threads archived out of
 *  it and off the board (*Archived* there lists them), those whose finished subthreads are folded away, and
 *  the tags the person put on threads. Kept on
 *  this Mac, per repository; the sidebar and the board read the same marks. */
export type ThreadMarks = { pinned: string[]; archived: string[]; folded: string[]; tags: Record<string, string[]> };

const KEY = "codenib.thread-marks:";
const EMPTY: ThreadMarks = { pinned: [], archived: [], folded: [], tags: {} };
const cache = new Map<string, ThreadMarks>();
const listeners = new Set<() => void>();
let version = 0;

function subscribe(l: () => void) {
  listeners.add(l);
  return () => listeners.delete(l);
}

export function readMarks(repo: string): ThreadMarks {
  let m = cache.get(repo);
  if (!m) {
    try {
      m = { ...EMPTY, ...JSON.parse(localStorage.getItem(KEY + repo) || "{}") };
    } catch {
      m = EMPTY;
    }
    cache.set(repo, m!);
  }
  return m!;
}

export function changeMarks(repo: string, edit: (m: ThreadMarks) => ThreadMarks) {
  const next = edit(readMarks(repo));
  cache.set(repo, next);
  try {
    localStorage.setItem(KEY + repo, JSON.stringify(next));
  } catch {
    // A full store only forgets the marks.
  }
  version += 1;
  for (const l of listeners) l();
}

/** Re-render when any repository's marks change (the board lists them all). */
export function useMarksVersion(): number {
  return useSyncExternalStore(subscribe, () => version);
}

/** Put a thread out of the lists, or back; of a card with several versions,
 *  all of them. */
export function archiveThread(repo: string, threads: string[], on = true) {
  changeMarks(repo, (m) => {
    const without = (ids: string[]) => ids.filter((x) => !threads.includes(x));
    return { ...m, pinned: on ? without(m.pinned) : m.pinned, archived: on ? [...without(m.archived), ...threads] : without(m.archived) };
  });
}

/** Whether a thread, or the card these are versions of, is out of the lists. */
export function isArchived(repo: string, threads: string[]): boolean {
  const { archived } = readMarks(repo);
  return threads.some((t) => archived.includes(t));
}

export function useThreadMarks(repo: string) {
  const marks = useSyncExternalStore(subscribe, () => readMarks(repo));
  return [marks, (edit: (m: ThreadMarks) => ThreadMarks) => changeMarks(repo, edit)] as const;
}

/** A tag as typed: trimmed, lower case, spaces as dashes, at most 24 long. */
export function cleanTag(text: string): string {
  return text.trim().replace(/^#/, "").toLowerCase().replace(/\s+/g, "-").slice(0, 24);
}

/** Put a tag on a thread or take it off. */
export function toggleTag(repo: string, thread: string, tag: string) {
  changeMarks(repo, (m) => {
    const now = m.tags[thread] ?? [];
    const next = now.includes(tag) ? now.filter((t) => t !== tag) : [...now, tag];
    const tags = { ...m.tags };
    if (next.length) tags[thread] = next;
    else delete tags[thread];
    return { ...m, tags };
  });
}

/** Every tag used in a project, most used first, by its copies' marks. */
export function tagsIn(marks: ThreadMarks[]): string[] {
  const n = new Map<string, number>();
  for (const list of marks.flatMap((m) => Object.values(m.tags))) for (const t of list) n.set(t, (n.get(t) ?? 0) + 1);
  return [...n.keys()].sort((a, b) => n.get(b)! - n.get(a)! || a.localeCompare(b));
}
