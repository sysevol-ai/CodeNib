// Comments written on the lines of a change, on this Mac. Each stays on its
// line until it is deleted: first to be sent, then as what was asked there.

import { useSyncExternalStore } from "react";
import type { TaskEvent } from "./model";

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

/** Line numbers on the new side, from the hunk header's +start. */
export function numbered(header: string, lines: string[]) {
  let n = Number(/\+(\d+)/.exec(header)?.[1] ?? "0");
  return lines.map((line) => {
    const sign = line[0] === "+" || line[0] === "-" ? line[0] : " ";
    const shown = sign === "-" ? "" : String(n);
    if (sign !== "-") n += 1;
    return { sign, text: line.slice(1), n: shown };
  });
}

/** What the agent is told: each line, then what was said of it. */
export function commentsMessage(comments: LineComment[]): string {
  const all = comments.map(asked).join("\n\n");
  return comments.length > 1 ? `${all}\n\nAnswer each one, under its file and line on a line of its own.` : all;
}

const asked = (c: LineComment) => `> ${c.n ? `${c.path}:${c.n}` : `${c.path} (removed)`}  ${c.line.trim()}\n${c.words}`;

/** What the agent answered to one comment: its own part of the reply, or
 *  "" where the reply does not tell the comments apart. */
export interface Answer {
  text: string;
}

const escaped = (words: string) => words.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** The answers to the comments sent, by comment. One the agent has not
 *  finished with has none yet. */
export function answersOf(events: TaskEvent[], comments: LineComment[], running: boolean): Map<string, Answer> {
  const answers = new Map<string, Answer>();
  const sent = comments.filter((c) => c.sent);
  const asks = events.flatMap((e, i) => (e.kind === "you" ? [i] : []));
  asks.forEach((at, k) => {
    const told = events[at].text ?? "";
    const here = sent.filter((c) => told.includes(asked(c)));
    if (!here.length || (running && k === asks.length - 1)) return;
    const said = events.slice(at + 1, asks[k + 1]).filter((e) => (e.kind === "text" || e.kind === "result") && e.text?.trim());
    const reply = said[said.length - 1]?.text?.trim();
    if (!reply) return;
    // Other words went with it, or other comments: only a part is its answer.
    const alone = here.length === 1 && told.trim() === asked(here[0]);
    if (alone) return void answers.set(here[0].id, { text: reply });
    const lines = reply.split("\n");
    const starts: { line: number; of: string; rest: string }[] = [];
    const places = new Set([...told.matchAll(/^> (\S+:\d+) {2}/gm)].map((m) => m[1]));
    lines.forEach((line, i) => {
      for (const of of places) {
        const found = line.match(new RegExp(`^[\\s#>*\\-\\d.\`\\[]*${escaped(of)}(?!\\d)[\\s\`*:)\\]\u2014\u2013-]*(.*)$`));
        if (found) return void starts.push({ line: i, of, rest: found[1] });
      }
    });
    for (const c of here) {
      const mine = starts.flatMap((s, i) =>
        s.of === `${c.path}:${c.n}` ? [[s.rest, ...lines.slice(s.line + 1, starts[i + 1]?.line)].join("\n").trim()] : [],
      );
      answers.set(c.id, { text: mine.filter(Boolean).join("\n\n") });
    }
  });
  return answers;
}
