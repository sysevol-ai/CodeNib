// What a thread's agent did, counted: the few numbers a person reads before
// the words. Only what the log holds is counted; nothing is estimated.
import type { TaskEvent } from "@/lib/model";

export interface Reading {
  value: string;
  /** Said small after the value: a unit, or "of 3". */
  unit?: string;
  what: string;
  tone?: "warn" | "danger" | "add";
}

export interface RunSums {
  files: number;
  added: number;
  removed: number;
  read: number;
  searches: number;
  commands: number;
  failed: number;
}

const plural = (n: number, one: string, many: string) => (n === 1 ? one : many);

export function runSums(events: TaskEvent[]): RunSums {
  const bad = new Set(events.filter((e) => e.kind === "out" && e.exit && e.call).map((e) => e.call));
  const runs = events.filter((e) => e.kind === "run" && !e.within);
  const reads = events.filter((e) => e.kind === "read" && !e.within);
  let added = 0;
  let removed = 0;
  // An edit's lines come with the edit or with what came back from it.
  const diffs = new Map<string, string>();
  for (const e of events) if ((e.kind === "edit" || e.kind === "out") && e.diff) diffs.set(e.call ?? String(e.seq), e.diff);
  for (const diff of diffs.values())
    for (const line of diff.split("\n")) {
      if (line.startsWith("+") && !line.startsWith("+++")) added += 1;
      else if (line.startsWith("-") && !line.startsWith("---")) removed += 1;
    }
  return {
    files: new Set(events.filter((e) => e.kind === "edit" && !e.within).map((e) => e.path)).size,
    added,
    removed,
    read: new Set(reads.filter((e) => !e.text).map((e) => e.path)).size,
    searches: reads.filter((e) => e.text).length,
    commands: runs.length,
    failed: runs.filter((e) => bad.has(e.call)).length,
  };
}

/** The readings of a run, in the order a person asks: what changed, whether
 *  it held, and how much was looked at to get there. */
export function runReadings(sums: RunSums): Reading[] {
  const out: Reading[] = [];
  if (sums.files) out.push({ value: String(sums.files), what: plural(sums.files, "file changed", "files changed") });
  if (sums.added || sums.removed) out.push({ value: `+${sums.added}`, unit: `−${sums.removed}`, what: "lines added, removed", tone: "add" });
  if (sums.commands)
    out.push(
      sums.failed
        ? { value: String(sums.failed), unit: `of ${sums.commands}`, what: plural(sums.commands, "command failed", "commands failed"), tone: "danger" }
        : { value: String(sums.commands), what: `${plural(sums.commands, "command", "commands")} ran, none failed` },
    );
  if (sums.read || sums.searches)
    out.push({ value: String(sums.read), unit: sums.searches ? `+ ${sums.searches} ${plural(sums.searches, "search", "searches")}` : undefined, what: plural(sums.read, "file read", "files read") });
  return out;
}
