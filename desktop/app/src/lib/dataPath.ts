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

export interface DataPaths {
  folder: string;
  schema: string;
  kernels: Kernel[];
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
