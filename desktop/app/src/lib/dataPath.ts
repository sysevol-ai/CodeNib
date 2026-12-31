/** A kernel's data path as it was measured: `codenib/web/datapath.py` reads
 *  the files in the project's `measurements/` folder and says this much about them. */

export interface Place {
  file: string;
  line: number;
  end: number;
  why: string;
}

/** One part of the path the data goes through, and how full it was. */
export interface Part {
  id: string;
  name: string;
  /** From 0 to 1. */
  used: number;
  /** What it is full of: a capacity or a bandwidth, as the tool gave it. */
  of: string;
  at: Place[];
}

export interface Speed {
  value: number;
  unit: string;
  better: "lower" | "higher";
  runs: number | null;
}

/** One version of the kernel on one chip. */
export interface Version {
  name: string;
  commit: string;
  from: string;
  aim: string;
  aims: string;
  speed: Speed | null;
  error: { value: number; limit: number | null; within: boolean | null } | null;
  environment: Record<string, string>;
  measured: string;
  tool: string;
  file: string;
  /** The worktree only which has it, and its branch; "" in the project itself. */
  at: string;
  branch: string;
  path: Part[];
  /** The fullest part. */
  tightest: string;
  /** The version it is set against, and what came of the comparison. */
  against: string;
  faster: number | null;
  moved_from: string;
  changed: string[];
  aimed: { id: string; before: number; after: number } | null;
}

export interface Chip {
  chip: string;
  parts: { id: string; name: string }[];
  versions: Version[];
}

export interface Kernel {
  name: string;
  chips: Chip[];
}

/** A time for one element in nanoseconds, over the runs of one size. */
export interface Times {
  best: number;
  median: number;
  worst: number;
}

export interface SweepPoint {
  /** The data the kernel works on at this size. */
  bytes: number;
  side?: number;
  elements?: number;
  ns: Times;
  /** A kernel that only copies each element, on the same data. */
  copy_ns?: Times;
}

/** What the times of one sweep show (see `codenib/lens/sweep.py`). */
export interface SweepFound {
  floor: { bytes: number; ns: number };
  /** How far the runs of one size lie apart, as a share. */
  spread: number;
  /** Below this the cost of starting the kernel is most of the time. */
  start?: { bytes: number };
  /** Where an element comes to cost more, and how many times as much. */
  step?: { from: number; to: number; times: number; ns: number };
  small?: { over_copy: number; own_work: boolean };
  large?: { over_copy: number; own_work: boolean };
}

export interface SweepSide {
  faster: number;
  /** Closer than the runs lie apart: no difference to tell. */
  same: boolean;
}

export interface Sweep {
  kernel: string;
  chip: string;
  name: string;
  from: string;
  file: string;
  element: string;
  runs: number | null;
  environment: Record<string, string>;
  measured: string;
  tool: string;
  source: string;
  at: string;
  branch: string;
  points: SweepPoint[];
  found: SweepFound;
  against: { against?: string; noise?: number; small?: SweepSide; large?: SweepSide; all?: SweepSide };
}

export interface SweptKernel {
  kernel: string;
  chips: { chip: string; versions: Sweep[] }[];
}

/** 8388608 -> "8 MB". */
export function bytesOf(bytes: number): string {
  const units = ["B", "KB", "MB", "GB"];
  let n = bytes;
  let u = 0;
  while (n >= 1024 && u < units.length - 1) {
    n /= 1024;
    u++;
  }
  return `${n >= 100 || Number.isInteger(n) ? Math.round(n) : n >= 10 ? n.toFixed(0) : n.toFixed(1)} ${units[u]}`;
}

/** A time for one element: "0.088 ns". */
export const nsOf = (ns: number) => `${ns >= 100 ? ns.toFixed(0) : ns >= 10 ? ns.toFixed(1) : ns >= 1 ? ns.toFixed(2) : ns.toFixed(3)} ns`;

/** The same without its unit, for a column whose head says it: "0.088". */
export const nsPlain = (ns: number) => nsOf(ns).slice(0, -3);

export const timesOf = (times: number) => `${times.toFixed(times >= 10 ? 0 : 1)}×`;

/** What a sweep shows, in sentences: only what its times say. */
export function sweepSays(sweep: Sweep): string[] {
  const { found, kernel, element } = sweep;
  const out: string[] = [];
  const copy = (over: number) => (over < 1.05 ? "as long as" : `${timesOf(over)} as long as`);
  if (found.step) {
    out.push(
      `From ${bytesOf(found.step.from)} to ${bytesOf(found.step.to)} of data, a ${element} comes to cost ${timesOf(found.step.times)} as much (${nsOf(found.floor.ns)} to ${nsOf(found.step.ns)}) and stays there.`,
    );
    if (found.small)
      out.push(
        found.small.own_work
          ? `Up to ${bytesOf(found.step.from)}, ${kernel} takes ${copy(found.small.over_copy)} a plain copy: its own work shows there.`
          : `Up to ${bytesOf(found.step.from)}, ${kernel} takes ${copy(found.small.over_copy)} a plain copy.`,
      );
    if (found.large)
      out.push(
        found.large.own_work
          ? `Past ${bytesOf(found.step.to)} it takes ${copy(found.large.over_copy)} a plain copy: its own work still shows.`
          : `Past ${bytesOf(found.step.to)} it takes ${copy(found.large.over_copy)} a plain copy: moving the data sets the speed, and less work in the kernel will not show there.`,
      );
  } else {
    out.push(`A ${element} costs about the same at every size measured: ${nsOf(found.floor.ns)} at its cheapest. No step was found up to ${bytesOf(sweep.points[sweep.points.length - 1].bytes)}.`);
    if (found.small) out.push(`${kernel} takes ${copy(found.small.over_copy)} a plain copy.`);
  }
  if (found.start) out.push(`Under ${bytesOf(found.start.bytes)} a ${element} costs more again: the cost of starting the kernel is shared among few.`);
  return out;
}

/** The few numbers a sweep comes down to, each with what it is a number of. */
export type Reading = { value: number; digits: number; unit: string; what: string; warn?: boolean };

export function sweepReadings(sweep: Sweep): Reading[] {
  const { found, element } = sweep;
  const at = sweep.points.find((p) => p.ns.best === found.floor.ns);
  const out: Reading[] = [{ value: found.floor.ns, digits: 3, unit: "ns", what: `a ${element} at its cheapest${at ? `, at ${bytesOf(at.bytes)}` : ""}` }];
  if (found.step) out.push({ value: found.step.times, digits: 1, unit: "×", what: `as much past ${bytesOf(found.step.to)}`, warn: true });
  const side = found.step ? found.large : found.small;
  if (side) out.push({ value: side.over_copy, digits: 1, unit: "×", what: found.step ? "a plain copy's time, past the step" : "a plain copy's time" });
  // How far to trust the others: the service takes the middle of the sizes, not the widest.
  out.push({ value: found.spread * 100, digits: 0, unit: "%", what: `from the best to the worst${sweep.runs ? ` of ${sweep.runs} runs` : " run"}, the middle of ${sweep.points.length} sizes` });
  return out;
}

const middle = (values: number[]) => {
  const sorted = [...values].sort((a, b) => a - b);
  return sorted.length % 2 ? sorted[(sorted.length - 1) / 2] : (sorted[sorted.length / 2 - 1] + sorted[sorted.length / 2]) / 2;
};

/** The same few numbers for a range of sizes picked on the chart: what an
 *  element costs there, beside a plain copy and beside each other version. */
export function rangeReadings(sweep: Sweep, others: Sweep[], from: number, to: number): Reading[] {
  const points = sweep.points.filter((p) => p.bytes >= from && p.bytes <= to);
  if (!points.length) return [];
  const out: Reading[] = [{ value: middle(points.map((p) => p.ns.best)), digits: 3, unit: "ns", what: `a ${sweep.element}, the middle of ${points.length} sizes` }];
  const copied = points.filter((p) => p.copy_ns);
  if (copied.length) out.push({ value: middle(copied.map((p) => p.ns.best / p.copy_ns!.best)), digits: 1, unit: "×", what: "a plain copy's time here" });
  for (const other of others) {
    const pairs = points.flatMap((p) => {
      const same = other.points.find((q) => q.bytes === p.bytes);
      return same ? [same.ns.best / p.ns.best] : [];
    });
    if (!pairs.length) continue;
    const faster = middle(pairs);
    const noise = Math.max(sweep.found.spread, other.found.spread, 0.03);
    const same = Math.abs(faster - 1) <= noise;
    out.push({ value: faster, digits: 2, unit: "×", what: same ? `the speed of ${other.name} here, within the runs` : `the speed of ${other.name} here`, warn: !same && faster < 1 });
  }
  return out;
}

/** A sweep under way on this machine, as the service tells it. */
export interface Sweeping {
  state: "none" | "running" | "done" | "failed";
  file?: string;
  name?: string;
  /** The data of every size it will measure. */
  sizes?: number[];
  points?: SweepPoint[];
  error?: string;
  kept?: string;
}

/** A version beside the one it came from. */
/** One side of a comparison, as a cell of the versions' table reads it. */
export const sideSays = (side: SweepSide | undefined) =>
  !side ? "" : side.same ? "no faster" : side.faster > 1 ? `${timesOf(side.faster)} faster` : `${timesOf(1 / side.faster)} slower`;

/** The same side as a number and a word: the ratio always, and whether the
 *  runs can tell it from none. */
export function sideParts(side: SweepSide | undefined): { ratio: string; word: string; way: "same" | "faster" | "slower" } | null {
  if (!side) return null;
  const way = side.same ? "same" : side.faster > 1 ? "faster" : "slower";
  // A slower version says how many times slower, never a ratio under one.
  const times = way === "slower" ? 1 / side.faster : side.faster;
  return { ratio: `${times.toFixed(2)}×`, word: way === "same" ? "within the runs" : way, way };
}

export function sweepAgainst(sweep: Sweep): string {
  const { against, small, large, all, noise } = sweep.against;
  if (!against) return "";
  const one = (side: SweepSide) => (side.same ? "no faster" : side.faster > 1 ? `${timesOf(side.faster)} faster` : `${timesOf(1 / side.faster)} slower`);
  const spread = noise ? ` The runs of one size lie about ${percent(noise)} apart.` : "";
  if (all) return `Against ${against}: ${one(all)}.${all.same ? spread : ""}`;
  if (small && large) {
    if (small.same && large.same) return `Against ${against}: no faster at any size, below the step or past it.${spread}`;
    return `Against ${against}: ${one(small)} below the step, ${one(large)} past it.`;
  }
  const side = small ?? large;
  return side ? `Against ${against}: ${one(side)}.` : "";
}

export interface DataPaths {
  folder: string;
  schema: string;
  kernels: Kernel[];
  sweeps: SweptKernel[];
  problems: { file: string; problem: string }[];
}

export const percent = (share: number) => `${Math.round(share * 100)}%`;

const plain = (n: number) => (n >= 100 ? n.toFixed(0) : n >= 10 ? n.toFixed(1) : n.toFixed(2)).replace(/\.?0+$/, "");

export const speedOf = (speed: Speed | null) => (speed ? `${plain(speed.value)}${speed.unit ? ` ${speed.unit}` : ""}` : "");

/** “1.25× as fast” or “0.8× as fast”: the number alone would not say which way. */
export function fasterOf(times: number | null): { words: string; way: "faster" | "slower" | "same" } | null {
  if (times === null) return null;
  if (Math.abs(times - 1) < 0.005) return { words: "as fast", way: "same" };
  return times > 1 ? { words: `${plain(times)}× faster`, way: "faster" } : { words: `${plain(1 / times)}× slower`, way: "slower" };
}

export const partOf = (version: Version, id: string) => version.path.find((p) => p.id === id);

/** What a new thread about one part starts from: what was measured, where the
 *  code is, and where the next measurement goes, so the next version can be
 *  set beside this one. */
export function askAbout(kernel: string, chip: string, version: Version, part: Part, folder: string): string {
  const where = part.at.map((p) => `@${p.file} (line ${p.line}${p.end > p.line ? ` to ${p.end}` : ""}${p.why ? `: ${p.why}` : ""})`);
  const full = `${percent(part.used)}${part.of ? ` of ${part.of}` : ""}`;
  return [
    `On ${chip}, ${kernel} is held up at ${part.name}: it is ${full} in the version “${version.name}” (${version.file}).`,
    where.length ? `The measurement points to ${where.join(", ")}.` : "The measurement names no lines for it.",
    `Make ${part.name} less full${version.error?.limit != null ? ` and keep the error within ${version.error.limit}` : ""}. Say which part of the path the change aims at before you make it.`,
    `When it is measured again, write the result to ${folder}/ as ${version.file.split("/").pop()} is written, with "from": "${version.name}", so the two stand beside each other.`,
  ].join("\n");
}
