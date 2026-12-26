import type { TaskEvent } from "./model";

// A subagent's steps stand in the task's log among the agent's own, each
// marked `within` the call that started it. The conversation shows one line
// for it, and the line opens what it did.

const MARK = "subagent: ";

export const isSubagent = (e: TaskEvent) => e.kind === "run" && !!e.command?.startsWith(MARK);

export const subagentName = (e: TaskEvent) => e.command?.slice(MARK.length).trim() || "Part of the work";

/** The agent's own steps, without its subagents'. What one of them asks the
 *  person stays: nothing goes on until it is answered. */
export const ownSteps = (events: TaskEvent[]) =>
  events.some((e) => e.within) ? events.filter((e) => !e.within || e.kind === "ask") : events;

/** Where the run under way began in the agent's own steps: at the person's last
 *  message, unless the agent heard it while it worked. A subagent handed its
 *  work before that and without an answer was cut off with its run. */
export const runBegan = (own: TaskEvent[]) =>
  own.reduce((at, e) => (e.kind === "you" && !e.call && e.seq < Number.MAX_SAFE_INTEGER ? e.seq : at), 0);

/** What the run under way waits for the person's word on. */
export function openAsks(events: TaskEvent[]): string[] {
  const began = runBegan(events);
  const heard = new Set(events.filter((e) => e.kind === "asked").map((e) => e.call));
  return events.filter((e) => e.kind === "ask" && e.call && e.seq > began && !heard.has(e.call)).map((e) => e.call!);
}

/** What one subagent did, as a log of its own; those it started keep their mark. */
export function stepsWithin(events: TaskEvent[], call: string | undefined): TaskEvent[] {
  if (!call) return [];
  const calls = new Set([call]);
  const asks = new Set<string>();
  const steps: TaskEvent[] = [];
  for (const e of events) {
    if (e.kind === "asked" && e.call && asks.has(e.call)) steps.push(e);
    if (!e.within || !calls.has(e.within)) continue;
    if (e.call && isSubagent(e)) calls.add(e.call);
    if (e.call && e.kind === "ask") asks.add(e.call);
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
