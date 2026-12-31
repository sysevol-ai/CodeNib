// Which memory each line of a kernel goes to, as its source says it. Never how
// long that takes or which cache answers: only a measurement can tell.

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

/** One read or write of a line. */
export interface Traffic {
  way: "in" | "out";
  /** What the line reads or writes, as it writes it. */
  what: string;
  /** Nearest first. More than one: it is one or the other, by the caller. */
  memory: string[];
  /** The kernels of each, where they differ. */
  in?: Record<string, string[]>;
}

export interface LineTraffic {
  line: number;
  moves: Traffic[];
  /** Of a line the change took out: it was not followed to the end. */
  unread?: boolean;
}

/** A read of far memory that goes to what was read or written there before. */
export interface Again {
  line: number;
  what: string;
  memory: string;
  first: { path: string; line: number; way: "in" | "out"; what: string };
  kernels: string[];
  /** It was not so before the change. */
  new?: boolean;
}

export interface MovedIn {
  name: string;
  path: string;
  line: number;
  end: number;
  kernels: string[];
  /** Kernels that run it by a way that was not followed. */
  missed: string[];
  /** Whether every line that goes to memory is told: no silence in it is one
   *  that nobody looked into. */
  followed: boolean;
  /** The words its language has for memory, nearest first. */
  memories: string[];
  lines: LineTraffic[];
  again: Again[];
  /** Lines not followed to the end. */
  unread: number[];
}

export interface DataPaths {
  functions: MovedIn[];
  /** By path, the lines the change took out, numbered as they were. */
  before: Record<string, LineTraffic[]>;
  /** Repeated reads that went with the change. */
  gone: { name: string; path: string; line: number; what: string; memory: string; way: "in" | "out" }[];
  /** Files edited after the change was made: their lines are those of now. */
  edited_since: string[];
  whole: boolean;
}

/** Every word for memory, nearest first. */
const NEAREST = ["threadgroup", "shared", "constant", "device", "global"];

/** Files that can hold a kernel, or a function on the way to one. */
export const isKernelCode = (path: string) => /\.(cu|cuh|metal|c|cc|cpp|cxx|h|hh|hpp|hxx)$/.test(path);

/** Where it was read or written first. */
const placeOf = ({ first }: Again, path: string) => (first.path === path ? `line ${first.line}` : `${first.path.split("/").pop()}:${first.line}`);

/** The same in words: "also read on line 45". */
export const firstAt = (again: Again, path: string) =>
  `${again.first.way === "out" ? "written" : "also read"} ${again.first.path === path ? "on" : "in"} ${placeOf(again, path)}`;

function said(move: Traffic, again?: string) {
  const [verb, to] = move.way === "out" ? ["Writes", "to"] : ["Reads", "from"];
  const where = move.in
    ? move.memory.map((m) => `${m} memory in ${move.in![m]!.join(", ")}`).join("; ")
    : `${move.memory.join(" or ")} memory${move.memory.length > 1 ? ", by which code calls it" : ""}`;
  return `${verb} ${move.what} ${to} ${where}${again ? `, ${again}` : ""}`;
}

/** ``4, 7-9``: lines in order, those next to each other as one. */
const runs = (lines: number[]) =>
  lines.reduce((said, n, i) => {
    if (lines[i - 1] !== n - 1) return said ? `${said}, ${n}` : `${n}`;
    return lines[i + 1] === n + 1 ? said : `${said}-${n}`;
  }, "");

/** What is not known of a function that was not followed to the end: why, all
 *  of it in words, and the line to look at. Null where nothing is missing. */
export function notFollowed(f: MovedIn) {
  if (f.followed || !(f.missed.length || f.unread.length)) return null;
  const { missed, unread, kernels } = f;
  const from = missed.length ? `Not followed from ${missed.join(", ")}` : "";
  if (!kernels.length) return from ? { why: "not followed", said: from, line: f.line } : { why: "no kernel was seen to run it", said: "", line: f.line };
  if (unread.length) {
    const why = unread.length === 1 ? "1 line not followed" : `${unread.length} lines not followed`;
    return { why, said: [`Line${unread.length === 1 ? "" : "s"} ${runs(unread)}`, from].filter(Boolean).join("\n"), line: unread[0]! };
  }
  return { why: `not followed from ${missed.length} of its ${new Set([...kernels, ...missed]).size} kernels`, said: from, line: f.line };
}

/** Beside the lines of a file's hunks: how far each goes, one mark for what it
 *  reads and one for what it writes. Null where the file has none to show. */
export function besideOf(found: DataPaths | null, path: string, hunks: { header: string; lines: string[] }[]) {
  if (found?.edited_since.includes(path)) return null; // they would stand beside other lines
  const here = found?.functions.filter((f) => f.path === path) ?? [];
  const now = new Map(here.flatMap((f) => f.lines.map((l) => [l.line, l.moves] as const)));
  const was = new Map((found?.before[path] ?? []).map((l) => [l.line, l] as const));
  const unread = new Set(here.flatMap((f) => f.unread));
  const again = new Map(here.flatMap((f) => f.again.map((a) => [`${a.line} ${a.what}`, a] as const)));
  const rows = hunks.map((hunk) => {
    let old = Number(/-(\d+)/.exec(hunk.header)?.[1] ?? "0");
    return numbered(hunk.header, hunk.lines).map((l) => {
      const out = l.sign === "-" ? was.get(old) : undefined;
      const moves = l.sign === "-" ? out?.moves : now.get(Number(l.n));
      if (l.sign !== "+") old += 1;
      return { sign: l.sign, n: Number(l.n), moves: moves ?? [], lost: l.sign === "-" ? !!out?.unread : unread.has(Number(l.n)) };
    });
  });
  const used = new Set(rows.flat().flatMap((r) => r.moves.flatMap((m) => m.memory)));
  if (!used.size && !rows.flat().some((r) => r.lost)) return null;
  // The two ends of the way always stand, so that a far line looks far.
  const words = here[0]?.memories ?? NEAREST.filter((m) => used.has(m));
  const stops = words.filter((m, i) => used.has(m) || i === 0 || i === words.length - 1);
  const marks = rows.map((row) =>
    row.map(({ sign, n, moves, lost }): Move[] => {
      if (lost && !moves.length) return [{ way: "in", sure: 0, to: stops.length, lost: true, what: "", said: "May go to memory: it was not followed" }];
      return (["in", "out"] as const).flatMap((way) => {
        const own = moves.filter((m) => m.way === way);
        if (!own.length) return [];
        const far = (m: Traffic, pick: (...n: number[]) => number) => pick(...m.memory.map((one) => stops.indexOf(one) + 1));
        const twice = way === "in" && sign !== "-" ? own.map((m) => again.get(`${n} ${m.what}`)) : [];
        const first = twice.find((a) => a?.new) ?? twice.find(Boolean);
        return [
          {
            way,
            to: Math.max(...own.map((m) => far(m, Math.max))),
            sure: Math.max(...own.map((m) => far(m, Math.min))),
            what: own.map((m) => m.what).join(", "),
            said: own.map((m, i) => said(m, twice[i] && firstAt(twice[i]!, path))).join("\n") + (lost ? "\nNot all of the line was followed" : ""),
            again: first && { at: placeOf(first, path), new: !!first.new },
          },
        ];
      });
    }),
  );
  // One width for the whole file, so that its marks stand in line.
  return { stops, marks, again: Math.max(0, ...marks.flat(2).map((m) => m.again?.at.length ?? 0)) };
}
