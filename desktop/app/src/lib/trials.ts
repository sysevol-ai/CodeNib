// The versions an agent tried of one piece of code that has to be fast, and
// what CodeNib measured of each on every chip it ran on. A version is told by
// its answer first: one that is wrong is not timed.

import { numbered } from "./lineComments";

/** Where a line's data goes: how many stops from the unit that computes. */
export interface Move {
  way: "in" | "out";
  to: number;
  /** The stop it is certain to reach; how far past it, up to `to`, only the
   *  chip's counters could tell. `to` when absent, 0 where it may stay in a register. */
  sure?: number;
  /** Not followed: it may go anywhere, or nowhere. */
  lost?: boolean;
  what: string;
  /** All of it in words, where the source alone was read. */
  said?: string;
  /** It goes there for what was there before: the line that had it first, and
   *  whether the change made it so. */
  again?: { at: string; new: boolean };
}

export interface Chip {
  id: string;
  name: string;
  /** What ran there, and on how much, where a size sweep told it. */
  told?: { kernel: string; device: string; size: string };
  /** Where data can stand, nearest first: ["chip", "L2", "memory"]. */
  stops: string[];
  /** How long the code took before, in ms, and on what. Absent until measured. */
  before?: number;
  input?: string;
  /** What no version can beat, and why. */
  limit?: { ms: number; name: string; why: string };
}

export interface Result {
  state: "timed" | "wrong" | "measuring" | "none";
  /** The share of the time it saves; less than 0 when it takes longer. */
  saved?: number;
  /** Where at least 95 of 100 repeats of the measurement would put it. */
  range?: [number, number];
  /** Turns taken against the code before, while it is measured. */
  turns?: [number, number];
  /** What is wrong with its answer, or why it was not run. */
  note?: string;
}

export interface Version {
  id: string;
  title: string;
  why: string;
  on: Record<string, Result>;
  /** Against the code before, as `diff -u` writes it from its first `@@`. */
  diff: string;
  path: string;
  /** By line: "+17" on the new side, "-16" on the old one. */
  moves: Record<string, Move[]>;
}

export interface Trials {
  chips: Chip[];
  versions: Version[];
  /** The one the change holds now. */
  now?: string;
}

/** The versions a task tried, where it tried any. */
export const trialsOf = (task?: { trials?: Trials | Record<string, never> }): Trials | null =>
  task?.trials && "versions" in task.trials && task.trials.versions.length ? (task.trials as Trials) : null;

/** A diff's hunks, from the text of it. */
export function hunksOf(diff: string): { header: string; lines: string[] }[] {
  const hunks: { header: string; lines: string[] }[] = [];
  for (const line of diff.replace(/\n$/, "").split("\n"))
    if (line.startsWith("@@")) hunks.push({ header: line, lines: [] });
    else hunks[hunks.length - 1]?.lines.push(line);
  return hunks;
}

/** What each line of a hunk moves, in the hunk's own order. */
export function movesOf(version: Version, hunk: { header: string; lines: string[] }): Move[][] {
  let old = Number(/-(\d+)/.exec(hunk.header)?.[1] ?? "0");
  return numbered(hunk.header, hunk.lines).map((l) => {
    const key = l.sign === "-" ? `-${old}` : `+${l.n}`;
    if (l.sign !== "+") old += 1;
    return version.moves[key] ?? [];
  });
}

export const percent = (share: number) => `${(Math.abs(share) * 100).toFixed(Math.abs(share) < 0.2 ? 1 : 0)}%`;
export const ms = (n: number) => `${n.toFixed(n < 0.1 ? 3 : n < 1 ? 2 : 1)} ms`;

/** Its runs lie on both sides of the code before: no difference they can tell. */
export const isSame = (r: Result) => r.state === "timed" && !!r.range && r.range[0] <= 0 && r.range[1] >= 0;

const chosen = new Map<string, string>();
/** The version a review opens on: the one picked in the conversation. */
export const choose = (task: string, version?: string) => void (version ? chosen.set(task, version) : chosen.delete(task));
export const chosenOf = (task: string) => chosen.get(task);
