import type { TaskEvent } from "./model";

// A subagent's steps stand in the task's log among the agent's own, each
// marked `within` the call that started it. The conversation shows one line
// for it, and the line opens what it did.

const MARK = "subagent: ";

export const isSubagent = (e: TaskEvent) => e.kind === "run" && !!e.command?.startsWith(MARK);

export const subagentName = (e: TaskEvent) => e.command?.slice(MARK.length).trim() || "Part of the work";

/** The agent's own steps, without its subagents'. */
export const ownSteps = (events: TaskEvent[]) => (events.some((e) => e.within) ? events.filter((e) => !e.within) : events);

/** Where the run under way began in the agent's own steps: at the person's last
 *  message, unless the agent heard it while it worked. A subagent handed its
 *  work before that and without an answer was cut off with its run. */
export const runBegan = (own: TaskEvent[]) =>
  own.reduce((at, e) => (e.kind === "you" && !e.call && e.seq < Number.MAX_SAFE_INTEGER ? e.seq : at), 0);

/** What one subagent did, as a log of its own; those it started keep their mark. */
export function stepsWithin(events: TaskEvent[], call: string | undefined): TaskEvent[] {
  if (!call) return [];
  const calls = new Set([call]);
  const steps: TaskEvent[] = [];
  for (const e of events) {
    if (!e.within || !calls.has(e.within)) continue;
    if (e.call && isSubagent(e)) calls.add(e.call);
    steps.push(e.within === call ? { ...e, within: undefined } : e);
  }
  return steps;
}

/** The agent's own call that a subagent's step goes back to. */
export function startedBy(events: TaskEvent[], step: TaskEvent): string | null {
  const above = new Map(events.filter((e) => e.call && isSubagent(e)).map((e) => [e.call!, e.within]));
  let call = step.within ?? null;
  for (let n = 0; call && above.get(call) && n < 20; n++) call = above.get(call)!;
  return call && above.has(call) ? call : null;
}
