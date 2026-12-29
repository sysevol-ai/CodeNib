/** The desktop and exported view both read the server's judgments. Durations are µs. */
export type Verdict = "gain" | "no gain" | "regression" | "rejected" | "incomplete";
export type Series = "base" | "candidate" | "copy_us";
export type Metric = "Cost" | "Latency" | "Bandwidth";

export interface Point {
  side: number;
  repeats: number;
  base: number[];
  candidate: number[];
  copy_us: number[];
  ratio: number;
  verdict: "faster" | "slower" | "overlap";
}

interface Image {
  sass: string;
  registers: number;
  shared: number;
  counters: { sm: number; l2: number; dram: number; occupancy: number; conflicts: number } | null;
}

export interface Entry {
  name: string;
  links: { symbol: string; side: "base" | "candidate"; line: number; code: string; call: number }[];
  base: Image;
  candidate: Image;
  points: Point[];
  failed: string;
  wins: number;
  losses: number;
  verdict: Verdict;
  step: { from: number; to: number; times: number } | null;
}

interface Source {
  file: string;
  sha256: string;
}

export interface Pair {
  source: string;
  branch: string;
  at: string;
  current: boolean;
  chip: string;
  environment: Record<string, string>;
  measured: string;
  base: Source;
  candidate: Source;
  runs: number;
  sides: number[];
  skipped: string[];
  kernels: Entry[];
  complete: boolean;
  profile_error: string;
  verdict: Verdict;
}

export const label = (file: string) => file.split("/").pop()!;
export const mib = (side: number) => (8 * side ** 2) / 2 ** 20;
export const unit = { Cost: "ps / element", Latency: "µs / launch", Bandwidth: "GB/s effective" };

export function median(samples: number[]) {
  const sorted = [...samples].sort((a, b) => a - b);
  return (sorted[Math.floor((sorted.length - 1) / 2)] + sorted[Math.floor(sorted.length / 2)]) / 2;
}

export function value(metric: Metric, p: Point, key: Series) {
  const us = median(p[key]);
  if (metric === "Latency") return us;
  if (metric === "Bandwidth") return (8 * p.side ** 2) / (us * 1000);
  return (us * 1e6) / p.side ** 2;
}

export function iteration(pair: Pair, kernel: Entry, p?: Point) {
  const before = pair.base.file;
  const after = pair.candidate.file;
  const link = kernel.links[0];
  const a = kernel.base.counters;
  const b = kernel.candidate.counters;
  return [
    `Investigate ${kernel.name} on ${pair.chip}. The comparison of ${before} and ${after} recorded ${pair.verdict} across the affected entries (${pair.source}${pair.branch ? " on " + pair.branch : ""}).`,
    `Check source identity first. Base SHA-256 ${pair.base.sha256}, candidate SHA-256 ${pair.candidate.sha256}.`,
    link &&
      `The edit touches ${link.symbol} at @${pair[link.side].file} line ${link.line}. Also check ${pair.kernels.map((k) => k.name).join(", ")}.`,
    kernel.failed ||
      (p &&
        `At ${p.side}², median launch time went from ${median(p.base).toFixed(3)} to ${median(p.candidate).toFixed(3)} µs over ${pair.runs} runs (${p.verdict}). Across the measured sizes, ${kernel.wins} gains and ${kernel.losses} regressions.`),
    a &&
      b &&
      `At ${pair.sides[pair.sides.length - 1]}², shared load bank conflicts went from ${a.conflicts} to ${b.conflicts}. Check the relationship to throughput.`,
    "State a hypothesis, change one mechanism in a new .cu file, and keep the comparison inputs intact.",
    `Run python -m codenib.lens.cuda with ${kernel.failed ? before : after} and the new file, --runs ${pair.runs} --largest ${pair.sides[pair.sides.length - 1]} --profile. Preserve the JSON. Reject mismatched outputs and report regressions and inconclusive sizes separately.`,
  ]
    .filter(Boolean)
    .join("\n");
}

export type Scope = "selected" | "small" | "large" | "all";
export interface Workload {
  scope: Scope;
  calls: Record<string, number>;
  other: number;
}

/** Serial what-if. Stay in time units until the last division. The extremes
 * are a sensitivity range, not a confidence interval or an end-to-end trace. */
export function estimate(pair: Pair, entry: Entry, at: Point, work: Workload) {
  if (!pair.complete || pair.verdict === "rejected") return null;
  const sizes = pair.sides.filter((side) => {
    if (work.scope === "all") return true;
    if (!entry.step || work.scope === "selected") return side === at.side;
    return work.scope === "small" ? side ** 2 * 8 <= entry.step.from : side ** 2 * 8 >= entry.step.to;
  });
  const total = (k: "base" | "candidate", sample: (xs: number[]) => number) =>
    work.other +
    pair.kernels.reduce(
      (sum, kernel) => sum + (work.calls[kernel.name] ?? 1) * kernel.points.reduce((us, p) => us + (sizes.includes(p.side) ? sample(p[k]) : 0), 0),
      0,
    );
  const base = total("base", median);
  const edit = total("candidate", median);
  if (!base || !edit) return null;
  const low = (xs: number[]) => Math.min(...xs);
  const high = (xs: number[]) => Math.max(...xs);
  const lower = total("base", low) / total("candidate", high);
  const upper = total("base", high) / total("candidate", low);
  const mix = pair.kernels.map((k) => `${work.calls[k.name] ?? 1} × ${k.name}`).join(", ");
  const description = `Serial scenario only. At each side [${sizes.join(", ")}], assume ${mix}, plus ${work.other} µs of fixed work once per batch. Estimated ${base.toFixed(2)} → ${edit.toFixed(2)} µs. Verify in the application before claiming a system gain.`;
  return { base, edit, lower, upper, sizes, description };
}
