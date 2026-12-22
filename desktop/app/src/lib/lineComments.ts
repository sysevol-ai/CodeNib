// Comments written on the lines of a change, on this Mac. Each stays on its
// line until it is deleted: first to be sent, then as what was asked there.

import { useSyncExternalStore } from "react";

export interface LineComment {
  id: string;
  path: string;
  /** The line's number on the new side; empty for a removed line. */
  n: string;
  sign: string;
  /** The line itself: it is found again by its words once the code moves. */
  line: string;
  words: string;
  sent?: boolean;
}

type Line = Pick<LineComment, "path" | "n" | "sign" | "line">;

const KEY = "codenib.lines:";
const NONE: LineComment[] = [];
const kept = new Map<string, LineComment[]>();
const heard = new Set<() => void>();

function read(task: string): LineComment[] {
  const id = task.toUpperCase();
  if (!kept.has(id)) {
    let found = NONE;
    try {
      const saved: unknown = JSON.parse(localStorage.getItem(KEY + id) ?? "[]");
      if (Array.isArray(saved) && saved.length) found = saved as LineComment[];
    } catch {
      // None to show, then.
    }
    kept.set(id, found);
  }
  return kept.get(id)!;
}

function write(task: string, next: LineComment[]) {
  const id = task.toUpperCase();
  kept.set(id, next.length ? next : NONE);
  try {
    if (next.length) localStorage.setItem(KEY + id, JSON.stringify(next));
    else localStorage.removeItem(KEY + id);
  } catch {
    // They hold until the window closes.
  }
  heard.forEach((f) => f());
}

export function useLineComments(task: string): LineComment[] {
  return useSyncExternalStore(
    (f) => {
      heard.add(f);
      return () => heard.delete(f);
    },
    () => read(task),
  );
}

export function addComment(task: string, on: Line, words: string): LineComment {
  const { path, n, sign, line } = on;
  const made = { id: crypto.randomUUID(), path, n, sign, line, words };
  write(task, [...read(task), made]);
  return made;
}

export function dropComment(task: string, id: string) {
  write(task, read(task).filter((c) => c.id !== id));
}

export function markSent(task: string, ids: string[], sent = true) {
  write(task, read(task).map((c) => (ids.includes(c.id) ? { ...c, sent } : c)));
}

/** Which row of a file's change each comment stands under: the same words,
 *  nearest to where they were. One whose line is gone has none. */
export function placeComments(comments: LineComment[], rows: (Omit<Line, "path"> & { key: string })[]): Map<string, string> {
  const placed = new Map<string, string>();
  for (const c of comments) {
    let best: string | undefined;
    let away = Infinity;
    for (const row of rows) {
      if (row.line !== c.line || (row.sign === "-") !== (c.sign === "-")) continue;
      const distance = Math.abs(Number(row.n || 0) - Number(c.n || 0));
      if (distance < away) [best, away] = [row.key, distance];
    }
    if (best !== undefined) placed.set(c.id, best);
  }
  return placed;
}

/** What the agent is told: each line, then what was said of it. */
export function commentsMessage(comments: LineComment[]): string {
  return comments
    .map((c) => `> ${c.n ? `${c.path}:${c.n}` : `${c.path} (removed)`}  ${c.line.trim()}\n${c.words}`)
    .join("\n\n");
}
