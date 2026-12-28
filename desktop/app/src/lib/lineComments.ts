// Comments on the lines of a change. They are kept with the repository's
// notes, so every window and agent finds them, and each has the agent's answer
// as its reply. This Mac keeps only what the service has not taken yet.

import { useSyncExternalStore } from "react";
import type { Annotation } from "./model";

type Call = <T>(repo: string, method: string, path: string, body?: unknown) => Promise<T>;

interface Line {
  path: string;
  /** The line's number on the new side; empty for a removed line. */
  n: string;
  sign: string;
  /** The line itself: it is found again by its words once the code moves. */
  line: string;
}

/** One written here. `saved`: its id among the notes, once it has one. `sent`:
 *  its words went to the agent though the service, an older one, took no note. */
export interface Kept extends Line {
  id: string;
  words: string;
  saved?: string;
  sent?: boolean;
}

export interface LineComment extends Line {
  id: string;
  words: string;
  /** `failed`: the agent had it, and ended before it answered. */
  state: "draft" | "failed" | "sent" | "answered";
  /** What the agent answered; absent where its reply did not set it apart. */
  answer?: string;
  /** Not among the notes yet. */
  local?: boolean;
}

/** Whether it waits for the person to send it. */
export const toSend = (c: LineComment) => c.state === "draft" || c.state === "failed";

const KEY = "codenib.lines:";
/** As much of a line as a note keeps. */
const MOST = 2000;
const NONE: Kept[] = [];
const kept = new Map<string, Kept[]>();
const heard = new Set<() => void>();

function read(task: string): Kept[] {
  const id = task.toUpperCase();
  if (!kept.has(id)) {
    let found = NONE;
    try {
      const saved: unknown = JSON.parse(localStorage.getItem(KEY + id) ?? "[]");
      if (Array.isArray(saved) && saved.length) found = saved as Kept[];
    } catch {
      // None to show, then.
    }
    kept.set(id, found);
  }
  return kept.get(id)!;
}

function write(task: string, next: Kept[]) {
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

export function useKeptComments(task: string): Kept[] {
  return useSyncExternalStore(
    (f) => {
      heard.add(f);
      return () => heard.delete(f);
    },
    () => read(task),
  );
}

export function keepComment(task: string, on: Line, words: string): Kept {
  const { path, n, sign, line } = on;
  const made = { id: crypto.randomUUID(), path, n, sign, line, words };
  write(task, [...read(task), made]);
  return made;
}

/** Forget what was kept here of these, by either of their ids. */
export function dropKept(task: string, ids: string[]) {
  const left = read(task).filter((c) => !ids.includes(c.id) && !(c.saved && ids.includes(c.saved)));
  if (left.length < read(task).length) write(task, left);
}

/** Their words went to the agent, and no note says so. */
export function markSent(task: string, ids: string[]) {
  write(task, read(task).map((c) => (ids.includes(c.id) ? { ...c, sent: true } : c)));
}

const saving = new Map<string, Promise<string>>();

/** Put one with the repository's notes; resolves to its id there. Asking twice
 *  saves it once. `path`: where the service keeps the notes. */
export function saveComment(call: Call, repo: string, path: string, task: string, id: string): Promise<string> {
  const c = read(task).find((x) => x.id === id);
  const had = saving.get(id) ?? (c?.saved ? Promise.resolve(c.saved) : undefined);
  if (had) return had;
  if (!c) return Promise.reject(new Error("The comment is gone"));
  const removed = c.sign === "-";
  const on = { path: c.path, side: removed ? "old" : "new", quote: c.line, ...(removed ? {} : { start_line: Number(c.n) }) };
  const made = call<{ id: string }>(repo, "POST", path, { kind: "comment", text: c.words, task, on }).then(
    (note) => {
      if (read(task).some((x) => x.id === id))
        write(task, read(task).map((x) => (x.id === id ? { ...x, saved: note.id } : x)));
      // Deleted here meanwhile.
      else void call(repo, "DELETE", `${path}/${note.id}`).catch(() => undefined);
      return note.id;
    },
    (e: unknown) => {
      saving.delete(id); // to be tried again
      throw e;
    },
  );
  saving.set(id, made);
  return made;
}

/** Comments an agent has had since the notes were last read. */
const reached = new Set<string>();

export function agentHas(ids: string[]) {
  ids.forEach((id) => reached.add(id));
}

/** A change's comments, oldest first: those among the notes, with the answer
 *  to each, then those only here. `going`: on their way to the agent. */
export function commentsOf(
  task: string,
  annotations: Annotation[],
  here: Kept[],
  going: ReadonlySet<string>,
  working: boolean,
): LineComment[] {
  const notes = annotations.filter((a) => a.kind === "comment" && a.task === task);
  const answers = new Map<string, string>();
  for (const a of annotations)
    if (a.author === "agent" && a.reply_to) answers.set(a.reply_to, [answers.get(a.reply_to), a.text].filter(Boolean).join("\n\n"));
  const saved = notes
    .filter((a) => a.status !== "resolved")
    .map((a): LineComment => {
      const removed = a.on.side === "old";
      const waits = a.status === "draft" || a.status === "failed";
      return {
        id: a.id,
        path: a.on.path ?? "",
        n: removed ? "" : String(a.on.start_line ?? ""),
        sign: removed ? "-" : " ",
        line: a.on.quote ?? "",
        words: a.text,
        state:
          going.has(a.id) || (a.status === "draft" && reached.has(a.id))
            ? "sent"
            : waits
              ? (a.status as "draft" | "failed")
              : a.status === "dispatched"
                ? "sent"
                : "answered",
        answer: answers.get(a.id),
      };
    });
  const known = new Set(notes.map((a) => a.id));
  const only = here
    .filter((c) => !c.saved || !known.has(c.saved))
    .map(
      ({ saved: note, sent, ...c }): LineComment => ({
        ...c,
        id: note ?? c.id,
        local: !note,
        state: sent && !working ? "answered" : sent || going.has(c.id) || (note && (going.has(note) || reached.has(note))) ? "sent" : "draft",
      }),
    );
  return [...saved, ...only];
}

/** Which row of a file's change each comment stands under: the same words,
 *  nearest to where they were. One whose line is gone has none. */
export function placeComments(comments: LineComment[], rows: (Omit<Line, "path"> & { key: string })[]): Map<string, string> {
  const placed = new Map<string, string>();
  for (const c of comments) {
    let best: string | undefined;
    let away = Infinity;
    for (const row of rows) {
      if (row.line.slice(0, MOST) !== c.line.slice(0, MOST) || (row.sign === "-") !== (c.sign === "-")) continue;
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

/** What the agent is told, and the conversation shows: each line, then what was
 *  said of it. The service adds how to answer them one by one. */
export function commentsMessage(comments: Pick<LineComment, "path" | "n" | "line" | "words">[]): string {
  return comments.map((c) => `> ${c.n ? `${c.path}:${c.n}` : `${c.path} (removed)`}  ${c.line.trim()}\n${c.words}`).join("\n\n");
}
