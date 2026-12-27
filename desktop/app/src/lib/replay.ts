// The story the time machine plays: the commits, and the conversations the
// person had with their agents while those were made (see replay.py).

import type { FieldFile, FieldStep } from "./lineField";

export interface Step extends FieldStep {
  sha: string;
  date: string;
  author: string;
  subject: string;
  body: string;
  agent?: string;
  task?: string;
  /** What the person had asked for, when a thread made it. */
  said?: string;
  wrote: number;
  gone: number;
  files: number;
}

export interface Story {
  files: FieldFile[];
  left_out: number;
  steps: Step[];
}

export interface Ask {
  at: string;
  text: string;
  answer: string;
}

/** One session with an agent, in this app or outside it. */
export interface Talk {
  key: string;
  agent: string;
  title: string;
  /** The thread, when it was one of this app's. */
  task: string;
  place: string;
  asks: Ask[];
}

export interface Talks {
  talks: Talk[];
  /** By commit: `[talk, ask, lines]`, oldest first. */
  steps: Record<string, { asks: [number, number, number][]; lines: number; matched: number }>;
}

/** Words that led to a commit, with how many of its lines came of them. */
export interface Asked {
  talk: Talk;
  ask: Ask;
  lines: number;
}

export function askedFor(talks: Talks | null, sha: string): Asked[] {
  return (talks?.steps[sha]?.asks ?? []).map(([t, a, lines]) => ({ talk: talks!.talks[t], ask: talks!.talks[t].asks[a], lines }));
}

/** The words that most of a commit came of. */
export const mainAsk = (asks: Asked[]): Asked | undefined => asks.reduce<Asked | undefined>((best, a) => (!best || a.lines > best.lines ? a : best), undefined);

/** "feat(desktop): draw…" as its kind and its words. */
export function titled(subject: string): { kind: string; words: string } {
  const found = /^([a-z]+)(?:\(([^)]*)\))?!?:\s+(.*)$/.exec(subject);
  if (!found) return { kind: "", words: subject };
  return { kind: found[2] ? `${found[1]} · ${found[2]}` : found[1], words: found[3][0].toUpperCase() + found[3].slice(1) };
}

/** Where a moment stands among the commits, which are evenly spaced: 0 is the
 *  first, and a moment between two stands between them. */
export function among(times: number[], at: number): number {
  let low = 0;
  let high = times.length;
  while (low < high) {
    const middle = (low + high) >> 1;
    if (times[middle] < at) low = middle + 1;
    else high = middle;
  }
  if (!low) return 0;
  if (low === times.length) return times.length - 1;
  const span = times[low] - times[low - 1];
  return low - 1 + (span > 0 ? (at - times[low - 1]) / span : 1);
}

export interface Mark {
  talk: Talk;
  ask: Ask;
  /** Its place among the commits. */
  x: number;
  /** The first commit that came of it. */
  led?: number;
}

/** The person's words along the commits, a row for each session at work at
 *  the same time; past *most* rows sessions share one. */
export function rowsOf(talks: Talks | null, steps: Step[], most = 4): { from: number; to: number; marks: Mark[]; talk: Talk }[][] {
  if (!talks || !steps.length) return [];
  const times = steps.map((s) => new Date(s.date).getTime());
  // A rebase can put a commit before the one under it.
  for (let i = 1; i < times.length; i++) times[i] = Math.max(times[i], times[i - 1]);
  const led = new Map<string, number>();
  steps.forEach((s, n) => talks.steps[s.sha]?.asks.forEach(([t, a]) => led.has(`${t} ${a}`) || led.set(`${t} ${a}`, n)));
  const rows: { from: number; to: number; marks: Mark[]; talk: Talk }[][] = [];
  talks.talks.forEach((talk, t) => {
    const marks = talk.asks.map((ask, a) => ({ talk, ask, x: among(times, new Date(ask.at).getTime()), led: led.get(`${t} ${a}`) }));
    const line = { from: marks[0].x, to: Math.max(marks[marks.length - 1].x, ...marks.map((m) => m.led ?? 0)), marks, talk };
    const free = rows.find((row) => row[row.length - 1].to < line.from);
    if (free) free.push(line);
    else if (rows.length < most) rows.push([line]);
    else rows[most - 1].push(line);
  });
  return rows;
}
