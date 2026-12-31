// A kernel being made faster: where its time goes, and the versions an agent
// tried of it, as CodeNib measured each (codenib/tune) or as a measuring
// service holds them (codenib/tune/record.py). A version is told by its answer
// first: one that is wrong is not timed.

import { numbered } from "./lineComments.ts";

/** A line and the share of the time the kernel was seen on it. */
export interface Held {
  path: string;
  line: number;
  share: number;
  /** The part of its share that waits for memory, where that is known. */
  waiting?: number;
  text: string;
}

/** Where the time goes: computing and waiting for memory, in ms, where the
 *  chip can tell the two apart, and the lines it goes to. */
export interface Seen {
  split?: [number, number];
  lines?: Held[];
}

export interface Chip {
  id: string;
  name: string;
  /** How long the code took before, in ms, and on what. Absent until measured. */
  before?: number;
  input?: string;
  /** What moving its data alone takes, and nothing computed. */
  limit?: { ms: number; name: string; why: string };
  /** The other sizes a faster version is timed at too, as `n 8,192`. */
  also?: { at: string }[];
  /** Where a measuring service has it, and how it times there, in its words. */
  machine?: string;
  how?: string;
  /** What every version is timed beside there, when that is not the code
   *  before: "the reference". */
  baseline?: string;
}

/** A faster version at another size: `slower` than the code before, or `same`,
 *  where no loss was told from chance. */
export interface There {
  at: string;
  verdict: "slower" | "same";
  saved: number;
  /** Absent where a service does not count turns. */
  won?: [number, number];
}

export interface Result extends Seen {
  /** `failed`: a service could not time it, as one that does not build. */
  state: "timed" | "wrong" | "measuring" | "none" | "failed";
  /** How far a failed one got, and what the service calls its measurement. */
  stage?: string;
  evidence?: string;
  verdict?: "faster" | "same" | "slower";
  ms?: number;
  /** The share of the time it saves; less than 0 when it takes longer. */
  saved?: number;
  /** Where at least 95 of 100 repeats of the measurement would put it. */
  range?: [number, number];
  /** Turns taken against the code before, while it is measured. */
  turns?: [number, number];
  /** What each turn took, in ms: the code before, then the version. They ran
   *  one after the other, so what slowed the machine down slowed both. */
  pairs?: [number, number][];
  /** Of the turns taken, those it was quicker in. */
  won?: [number, number];
  /** At how many sets of sizes its answer was right. */
  checked?: number;
  /** What is wrong with its answer, or why it was not run. */
  note?: string;
  /** The same against the best version there was, which ran beside it. */
  over?: Pick<Result, "verdict" | "saved" | "won"> & { id: string };
  /** What was found at the other sizes, and the one it is timed at now. */
  at?: There[];
  timing?: string;
  /** Measured once more as the person kept it. */
  again?: Omit<Result, "again" | "state"> & { state?: Result["state"] };
}

export interface Version {
  id: string;
  title: string;
  why: string;
  on: Record<string, Result>;
  /** Against the code before, as `diff -u` writes it from its first `@@`. */
  diff: string;
  path: string;
  files?: { path: string; diff: string }[];
  /** In a service's search: the version it was made from, and who made it. */
  parent?: string;
  by?: string;
}

export interface Trials {
  kernel?: { function: string; path: string };
  chips: Chip[];
  /** The code before, by chip. */
  before?: Record<string, Seen>;
  versions: Version[];
  /** The one the change holds now: 0 is the code before, and "" is code that
   *  nobody measured. */
  now?: string;
  /** Experiments on a version, whose answer nobody asks for: the kernel with
   *  something left out, and the share of the version's time it still takes. */
  probes?: { title: string; of: string; share?: number; ms?: number }[];
  /** It is being measured as it is, for the first time. */
  looking?: boolean;
  /** A measuring service holds this, and CodeNib read it there: nothing in it
   *  was measured here, and none of it can be kept from here yet. */
  source?: { service: string; search: string; read?: string };
  /** Of a service's search: whether more is to come, and how many versions
   *  it has where not all were sent. */
  state?: "running" | "ended";
  total?: number;
}

/** One version on the way down: what it took, by its turns, and the best there
 *  was once it had been measured. */
export interface Step {
  id: string;
  title: string;
  state: Result["state"];
  verdict?: Result["verdict"];
  ms?: number;
  turns: number[];
  /** The share of its time that it waits for memory, where that is known. */
  waits?: number;
  best: number;
  /** It took the lead: a real gain on the code before and on the best so far. */
  led: boolean;
}

/** What every version on a chip is timed beside, in words. */
export const baselineOf = (chip: Chip) => chip.baseline ?? "the code before";

/** What a version is called in the window: its number where CodeNib measured
 *  it, and its place among those shown where a service did, whose own names
 *  are long. */
export function calledOf(trials: Trials, id: string): string {
  const at = trials.source ? trials.versions.findIndex((v) => v.id === id) : -1;
  return at < 0 ? id : String(at + 1);
}

/** Who measured, where CodeNib did not: the service, its machine, how it times. */
export function measuredBy(trials: Trials, chip: Chip): string[] {
  if (!trials.source) return [];
  const more = trials.total !== undefined && trials.total > trials.versions.length ? ` ${trials.versions.length} of its ${trials.total} versions are shown.` : "";
  return [
    `Measured by ${trials.source.service}${chip.machine ? ` on ${chip.machine}` : ""}, not by CodeNib.${more}`,
    chip.how ? (/[.!?]$/.test(chip.how) ? chip.how : `${chip.how}.`) : "",
  ];
}

/** The versions in the order they were tried, in ms of the code before: a
 *  turn's time is what it took of the code before in that very turn. */
export function descent(trials: Trials, chip: Chip): Step[] {
  const before = chip.before;
  if (before === undefined) return [];
  let best = before;
  const wrong = new Set(trials.versions.filter((v) => v.on[chip.id]?.state === "wrong").map((v) => v.id));
  const waits = (seen?: Seen) => seen?.split && seen.split[1] / (seen.split[0] + seen.split[1] || 1);
  return [
    { id: BEFORE, title: baselineOf(chip).replace(/^./, (c) => c.toUpperCase()), state: "timed", ms: before, turns: [], waits: waits(trials.before?.[chip.id]), best, led: false },
    ...trials.versions.map((v): Step => {
      const r: Result = v.on[chip.id] ?? { state: "none" };
      const ms = r.saved === undefined || r.state === "wrong" ? undefined : before * (1 - r.saved);
      // One held against a version that was found wrong later only has to beat the rest.
      const led = ms !== undefined && r.verdict === "faster" && (!r.over || r.over.verdict === "faster" || (wrong.has(r.over.id) && ms < best));
      if (led) best = ms;
      return { id: v.id, title: v.title, state: r.state, verdict: r.verdict, ms, turns: (r.pairs ?? []).map(([a, b]) => (b / a) * before), waits: waits(r), best, led };
    }),
  ];
}

/** The code before, where a version is asked for. */
export const BEFORE = "0";

/** What was measured of a task's kernel, where it has one. A search of a
 *  measuring service is shown from its first reading, before anything is timed. */
export const trialsOf = (task?: { trials?: Trials | Record<string, never> }): Trials | null =>
  task?.trials && "versions" in task.trials && (task.trials.looking || task.trials.source || task.trials.chips.some((c) => c.before !== undefined))
    ? (task.trials as Trials)
    : null;

/** A version by the name the window gives it, in a sentence. A service sends
 *  the newest of a long search: what a version was made from may not be among them. */
export function versionNamed(trials: Trials, id: string): string {
  return trials.source && !trials.versions.some((v) => v.id === id) ? "a version that is not shown here" : `version ${calledOf(trials, id)}`;
}

/** Whether a time is about what moving the data once takes: as in
 *  codenib/tune/lens.py, which tells the agent so. */
export const atItsLeast = (took: number, least: number) => took <= least * 1.1;

/** Where a version is slower than the code before it, faster as it is here. */
export const slowerAt = (r?: Result) => (r?.at ?? []).filter((t) => t.verdict === "slower");

/** What was found of a faster version at the other sizes, in sentences. */
export function atOtherSizes(chip: Chip, r: Result): string[] {
  if (r.verdict !== "faster" || !chip.also) return [];
  if (!chip.also.length) return ["Only this size was timed."];
  const known = r.at ?? [];
  const fine = known.filter((t) => t.verdict !== "slower").map((t) => t.at);
  const left = chip.also.map((a) => a.at).filter((at) => !known.some((t) => t.at === at));
  return [
    ...slowerAt(r).map((t) => `At ${t.at} it takes ${percent(t.saved)} more time than ${baselineOf(chip)}${t.won ? `, and was quicker in ${t.won[0]} of ${t.won[1]} turns` : ""}.`),
    fine.length ? `No loss could be told from chance at ${fine.join(" or ")}.` : "",
    r.timing ? `It is being timed at ${r.timing} now.` : left.length ? `It was not timed at ${left.join(" or ")}.` : "",
  ];
}

/** A diff's hunks, from the text of it. */
export function hunksOf(diff: string): { header: string; lines: string[] }[] {
  const hunks: { header: string; lines: string[] }[] = [];
  for (const line of diff.replace(/\n$/, "").split("\n"))
    if (line.startsWith("@@")) hunks.push({ header: line, lines: [] });
    else hunks[hunks.length - 1]?.lines.push(line);
  return hunks;
}

/** The share of the time on each line of a hunk, in the hunk's own order: of
 *  the code before on a line it takes out, and of the version on the rest. */
export function sharesOf(before: Held[], after: Held[], hunk: { path: string; header: string; lines: string[] }): (number | undefined)[] {
  const by = (held: Held[]) => new Map(held.filter((h) => h.path === hunk.path).map((h) => [h.line, h.share]));
  const [was, is] = [by(before), by(after)];
  let old = Number(/-(\d+)/.exec(hunk.header)?.[1] ?? "0");
  return numbered(hunk.header, hunk.lines).map((l) => {
    const share = l.sign === "-" ? was.get(old) : is.get(Number(l.n));
    if (l.sign !== "+") old += 1;
    return share;
  });
}

export const percent = (share: number) => `${(Math.abs(share) * 100).toFixed(Math.abs(share) < 0.095 ? 1 : 0)}%`;
export const ms = (n: number) => `${n.toFixed(n < 0.1 ? 3 : n < 1 ? 2 : n < 100 ? 1 : 0)} ms`;

const chosen = new Map<string, string>();
/** The version a review opens on: the one picked in the conversation. */
export const choose = (task: string, version: string) => void chosen.set(task, version);
export const chosenOf = (task: string) => chosen.get(task);
