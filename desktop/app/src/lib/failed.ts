import type { Task, TaskEvent } from "./model";

/** The files a change touched that the person did not allow; null for none. */
export function beyondLimits(task: Pick<Task, "limits">): { words: string; detail: string } | null {
  const files = task.limits?.outside ?? [];
  if (!files.length) return null;
  return {
    words: files.length === 1 ? "it touches a file outside its limits" : `it touches ${files.length} files outside its limits`,
    detail: files.slice(0, 5).join(", ") + (files.length > 5 ? ` and ${files.length - 5} more` : ""),
  };
}

/** Why nothing says whether a change works: no test or command was run on it.
 *  Null when one was, whichever way it ended. */
export function notVerified(task: Pick<Task, "checks">): string | null {
  const { status, command, summary } = task.checks ?? {};
  if (status && status !== "none" && status !== "error") return null;
  return summary ? [command, summary].filter(Boolean).join(": ") : "CodeNib found no tests to run";
}

/** What went wrong that the person should know before they review a change,
 *  in a few words; null when nothing is known to have. Two things can say so:
 *  the project's tests, run after the agent, and the last command the agent
 *  ran itself. A command that failed is not told once a later one passed.
 *  *command* is what ran, and *ended* how, in words. */
export function whatFailed(task: Pick<Task, "checks" | "limits">, events: TaskEvent[] = []): { words: string; command: string; ended: string; detail: string } | null {
  const checks = task.checks;
  if (checks?.status === "failed" || checks?.status === "timeout")
    return {
      words: `${task.limits?.command ? "its check" : "the tests"} ${checks.status === "timeout" ? "did not finish" : "failed"}`,
      detail: [checks.command, checks.summary].filter(Boolean).join(": "),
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
  const command = last.command ?? "";
  const ended = ` ended with exit ${exit}`;
  return { words: "its last command failed", command, ended, detail: (command + ended).trim() };
}
