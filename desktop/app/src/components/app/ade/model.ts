/** The renderer knows only the experiment contract. Arrays share a sweep index. */
export type Gpu = { foreign: number; observed: string; source: string };
export type Sample = [number, number, number];
export type Chip = {
  name: string;
  source?: string;
  sms?: number;
  l2?: number;
  dram?: number;
  warps?: number;
  threads?: number;
  blocks?: number;
  regs?: number;
  smem?: number;
  warp?: number;
  reg_unit?: number;
  reserved?: number;
};
export type Launch = {
  kernel: string;
  regs: number;
  smem: number;
  threads: number;
  grid: number[];
  cooperative: boolean;
  stages: { name: string; work: number[]; unit: string }[];
};
export type Variant = {
  label: string;
  sass?: string;
  bytes: number[];
  footprint: number[];
  barrier?: string;
  launches: Launch[];
};
export type Mode = { label: string; samples: Record<string, Sample[]>; reference?: Sample[] };
export type Reading = number | [number, number];
export type Target = {
  name?: string;
  variants: Record<string, Variant>;
  modes: Record<string, Mode>;
  counters?: { at: number; values: Record<string, Record<string, Reading>> };
  failed?: string;
  recorded?: boolean;
  links?: { symbol: string; side: string; line: number; code: string; call: number }[];
};
export type SystemData = {
  source: string;
  chip: string;
  program: { sha256: string };
  compiler: string;
  arch: string;
  lines: string[];
  sass: Record<string, string[]>;
  sass_lines: Record<string, number[]>;
  work: Record<string, number[]>;
  spec?: { fp32_tflops: number };
};
export type Experiment = {
  source: string;
  file: string;
  files?: Record<string, string>;
  digest?: string;
  arch?: string;
  current: boolean;
  at: string;
  runs: number;
  measured: string;
  sweep: number[];
  base: string;
  candidate: string;
  chain: string[];
  targets?: Target[];
  reference_label?: string;
  reference_bytes?: number[];
  chip: Chip;
  notes?: string[];
  margin: number;
  error?: number;
  complete: boolean;
  evidence?: SystemData;
} & Partial<Target>;

export const targetsOf = (e: Experiment): Target[] => e.targets ?? [e as Target];
export const fmt = (v: number) => Number(v.toPrecision(3)).toString();
export const kb = (v: number) => (v / 1024).toFixed(1);
export const mb = (v: number) => fmt(v / 1e6) + " MB";
export const us = (v: number) => v.toFixed(v >= 100 ? 1 : 2);
export const delta = (v: number) => (v < 0 ? "−" : "+") + us(Math.abs(v));
export const short = (v: string, len = 28) => (v.length > len ? v.slice(0, len - 10) + "…" + v.slice(-9) : v);
const sizes = (n: number) => n + (n === 1 ? " size" : " sizes");
export const time = (e: Experiment) => (isNaN(Date.parse(e.measured)) ? e.measured : new Date(e.measured).toISOString().slice(11, 16) + " UTC");

export function occupancy(chip: Chip, l: Launch) {
  const { warp = 32, reg_unit = 256, reserved = 1024, regs, threads, smem, warps, blocks, sms } = chip;
  if (!regs || !threads || !smem || !warps || !blocks || !sms) return;
  const w = Math.ceil(l.threads / warp);
  const perWarp = Math.ceil((l.regs * warp) / reg_unit) * reg_unit;
  const limits = {
    threads: Math.min(Math.floor(threads / l.threads), Math.floor(warps / w)),
    regs: perWarp ? Math.floor(regs / (perWarp * w)) : Infinity,
    smem: Math.floor(smem / (l.smem + reserved)),
    blocks,
  };
  const per = Math.min(...Object.values(limits));
  const limit = Object.entries(limits).find(([, v]) => v === per)![0];
  return { per, slots: per * sms, warps: w * per, limit, limits };
}

export function workLabel(grid: number, work: number, slots?: number) {
  if (work < grid) return grid - work + " blocks idle";
  if (work > grid) return (work % grid || grid) + " blocks do " + Math.ceil(work / grid);
  if (!slots) return grid + " blocks";
  return grid > slots ? fmt(grid / slots) + " waves" : Math.round((grid / slots) * 100) + "% of " + slots + " slots";
}

export function diff(a: Variant, b: Variant, i: number) {
  const barriers = (v: Variant) => v.launches.reduce((s, l) => s + l.stages.length - 1, 0);
  const capped = (v: Variant) => v.launches.find((l) => l.stages.some((s) => s.work[i] > l.grid[i]))?.grid[i];
  const peak = (v: Variant, k: "smem" | "regs") => Math.max(...v.launches.map((l) => l[k]));
  const changes: string[] = [];
  if (a.launches.length !== b.launches.length) changes.push(a.launches.length + " → " + b.launches.length + " launches");
  const d = barriers(b) - barriers(a);
  if (d) changes.push((d > 0 ? "+" : "−") + Math.abs(d) + " " + (b.barrier || a.barrier || "barriers"));
  if (capped(a) !== capped(b)) changes.push(capped(b) ? "Grid capped at " + capped(b) : "Grid cap removed");
  else if (a.launches.length === b.launches.length && a.launches.some((l, j) => l.grid[i] !== b.launches[j].grid[i])) changes.push("Grid changed");
  const regs = peak(a, "regs"),
    other = peak(b, "regs");
  if (regs !== other) changes.push("regs " + regs + " → " + other);
  const sm = peak(a, "smem"),
    next = peak(b, "smem");
  if (sm !== next) changes.push("smem " + (kb(sm) === kb(next) ? sm + " → " + next + " B" : kb(sm) + " → " + kb(next) + " KiB"));
  if (!changes.length) changes.push(a.sass && b.sass ? (a.sass === b.sass ? "Same SASS" : "SASS changed") : "No change at this size");
  return changes.join(" · ");
}

export function compare(e: Experiment, targetIndex: number, base: string, timing: string, cand = e.candidate) {
  const target = targetsOf(e)[targetIndex],
    { variants, modes } = target,
    mode = modes[timing];
  const b = variants[base],
    c = variants[cand];
  const chain = e.chain.slice(e.chain.indexOf(base), e.chain.indexOf(cand) + 1);
  const samples = mode.samples;
  const count = Math.min(...chain.map((k) => samples[k].length));
  const points = e.sweep.slice(0, count).map((n, i) => {
    const a = samples[base][i],
      z = samples[cand][i],
      ratio = a[0] / z[0];
    const verdict = z[2] < a[1] && ratio > 1 + e.margin ? "faster" : a[2] < z[1] && ratio < 1 / (1 + e.margin) ? "slower" : "inconclusive";
    return { i, n, ratio, verdict, score: Math.abs(Math.log(ratio)) };
  });
  const decisive = points.filter((p) => p.verdict !== "inconclusive");
  const best = decisive.reduce((max, p) => (p.score > max.score ? p : max), decisive[0])?.i ?? Math.floor(count / 2);
  const wins = points.filter((p) => p.verdict === "faster").length,
    losses = decisive.length - wins;
  const suffix = Object.keys(modes).length > 1 ? " in " + mode.label + " mode" : "";
  const same = !!b.sass && b.sass === c.sass;
  const label = short(c.label);
  const answer = target.failed
    ? "Output check failed."
    : !count
      ? "Waiting for samples."
      : !e.complete
        ? "Incomplete sweep. Verdict pending."
        : same
          ? "Same SASS. This run is an A/A check."
          : wins === count
            ? "Yes. " + label + (count === 1 ? " wins at the one size" : " wins at all " + count + " sizes") + suffix + "."
            : wins && !losses
              ? "Yes at " + wins + " of " + sizes(count) + suffix + "."
              : !wins && losses
                ? "No. " + label + " never wins" + suffix + "."
                : !wins
                  ? "Inconclusive at " + (count === 1 ? "the one size" : "all " + count + " sizes") + suffix + "."
                  : "Mixed" + suffix + ". Faster at " + sizes(wins) + ", slower at " + sizes(losses) + ".";
  const prefix = e.targets ? "targets[" + targetIndex + "]." : "";
  const ref = (path: string, formula = "") => [formula, e.source + " → experiment.json · $." + path].filter(Boolean).join("\n");
  const field = (path: string, formula = "") => ref(prefix + path, formula);
  const timingRef = (i?: number, formula = "Base median ÷ candidate median. Disjoint ranges and the relative margin decide each size.") =>
    field("modes." + timing + ".samples" + (i == null ? ".*" : ".*[" + i + "]"), formula);
  return { e, target, base, cand, b, c, variants, mode, chain, samples, points, count, best, wins, losses, answer, same, ref, field, timingRef };
}
export type Comparison = ReturnType<typeof compare>;
export function selected(s: Comparison, i: number) {
  const { chain, variants, points, samples, base, cand, same, target, count, wins, losses } = s;
  const value = (k: string) => samples[k][i][0];
  const steps = chain.slice(1).map((k, j) => {
    const prev = chain[j],
      a = samples[prev][i],
      b = samples[k][i];
    return {
      label: diff(variants[prev], variants[k], i),
      start: value(prev) - value(base),
      end: value(k) - value(base),
      change: value(k) - value(prev),
      overlap: a[1] <= b[2] && b[1] <= a[2],
    };
  });
  const largest = steps.reduce((a, b) => (Math.abs(a.change) >= Math.abs(b.change) ? a : b));
  const context = !wins && losses ? "Slower at " + losses + ", " + (count - losses) + " inconclusive. " : "";
  const reason =
    target.failed ||
    (!s.e.complete
      ? "Only completed points are shown."
      : same
        ? wins + losses + " of " + count + " sizes separate on identical code."
        : context +
          (steps.length > 1
            ? "At " +
              points[i].n +
              "², the largest step is " +
              largest.label +
              " (" +
              delta(largest.change) +
              " µs" +
              (largest.overlap ? ", ranges overlap" : "") +
              ")."
            : "Changed: " + largest.label + "."));
  return { ...s, i, value, point: points[i], steps, reason, total: value(cand) - value(base) };
}
export type Selection = ReturnType<typeof selected>;
