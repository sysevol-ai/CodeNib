import type { Task, TaskEvent } from "./model";

/** What went wrong that the person should know before they review a change,
 *  in a few words; null when nothing is known to have. Two things can say so:
 *  the project's tests, run after the agent, and the last command the agent
 *  ran itself. A command that failed is not told once a later one passed.
 *  *command* is what ran, and *ended* how, in words. */
export function whatFailed(task: Pick<Task, "checks">, events: TaskEvent[] = []): { words: string; command: string; ended: string } | null {
  const checks = task.checks;
  if (checks?.status === "failed" || checks?.status === "timeout")
    return {
      words: checks.status === "timeout" ? "the tests did not finish" : "the tests failed",
      command: checks.command ?? "",
      ended: checks.summary ? `: ${checks.summary}` : "",
    };
  // The last command it ran at all: one that failed and was never run again
  // still stands, however much was said after it.
  const out = new Map<string, number>();
  for (const e of events) if (e.kind === "out" && e.call && typeof e.exit === "number") out.set(e.call, e.exit);
  const runs = events.filter((e) => e.kind === "run" && !e.within && e.call && out.has(e.call));
  const last = runs[runs.length - 1];
  const exit = last ? out.get(last.call!) : 0;
  if (!last || !exit) return null;
  return { words: "its last command failed", command: last.command ?? "", ended: ` ended with exit ${exit}` };
}
