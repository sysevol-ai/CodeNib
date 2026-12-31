import type { Need, Subagent, Task, TaskEvent } from "./model";

// A subagent's steps stand in the task's log among the agent's own, each
// marked `within` the call that started it. The conversation shows one line
// for it, and the line opens what it did. A workflow is one too: a script that
// starts subagents in phases, which are `within` it.

const WORKFLOW = "workflow: ";
const MARK = /^(?:subagent|workflow): /;

export const isSubagent = (e: TaskEvent) => e.kind === "run" && MARK.test(e.command ?? "");

export const isWorkflow = (e: TaskEvent) => !!e.command?.startsWith(WORKFLOW);

export const subagentName = (e: TaskEvent) => e.command?.replace(MARK, "").trim() || "Part of the work";

/** The agents of a workflow by its phases, as each phase began. */
export function byPhase(steps: TaskEvent[]): { phase: string; steps: TaskEvent[] }[] {
  const phases = new Map<string, TaskEvent[]>();
  for (const e of steps) phases.set(e.phase ?? "", [...(phases.get(e.phase ?? "") ?? []), e]);
  return [...phases].map(([phase, steps]) => ({ phase, steps }));
}

/** How a workflow stands: what its latest agents are at, and how many of them
 *  are done. It may start more, so there is no whole to count to. */
export function workflowSays(own: TaskEvent[], live: boolean): string {
  const agents = own.filter(isSubagent);
  if (!agents.length) return live ? "Starting" : "Started no agents";
  const over = new Map(own.filter((e) => e.kind === "out").map((e) => [e.call, e]));
  const failed = agents.filter((e) => over.get(e.call)?.exit).length;
  const at = agents.filter((e) => !over.has(e.call));
  const said = live
    ? [at[at.length - 1]?.phase, at.length && `${at.length} at work`, agents.length > at.length && `${agents.length - at.length} done`]
    : [`${agents.length} ${agents.length === 1 ? "agent" : "agents"}`];
  return [...said, failed && `${failed} failed`].filter(Boolean).join(" · ");
}

/** The agent's own steps, without its subagents'. What one of them asks the
 *  person stays: nothing goes on until it is answered. */
export const ownSteps = (events: TaskEvent[]) =>
  events.some((e) => e.within) ? events.filter((e) => !e.within || e.kind === "ask") : events;

/** Where the run under way began in the agent's own steps: at the person's last
 *  message, unless the agent heard it while it worked. A subagent handed its
 *  work before that and without an answer was cut off with its run. */
export const runBegan = (own: TaskEvent[]) =>
  own.reduce((at, e) => (e.kind === "you" && !e.call && e.seq < Number.MAX_SAFE_INTEGER ? e.seq : at), 0);

/** Since when the run under way goes on: the person's last message, or the
 *  task's start. None between two runs, when the next one is about to begin. */
export function runSince(events: TaskEvent[], started?: string): string | undefined {
  const last = events[events.length - 1];
  if (last && (last.kind === "result" || last.kind === "error")) return undefined;
  const began = runBegan(events);
  return (began && events.find((e) => e.seq === began)?.at) || started;
}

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

/** How a subagent stands, by the thread that started it. */
export const subagentNeed = (s: Subagent, task: Task): Need =>
  s.ended ? (s.failed ? "failed" : "done") : task.status === "running" ? "working" : "failed";

/** Subagents listed under a thread; the thread itself shows them all. */
const LISTED = 8;

/** The subagents to list under a thread: all of its last run while it works,
 *  waits for the person or is open, and none once that was read. Those at work
 *  and the one open always; of the finished, the latest. */
export function listedSubagents(task: Task | undefined, need: Need, open: boolean, inside?: string): Subagent[] {
  const all = task?.subagents ?? [];
  if (!task || !all.length || !(open || need === "working" || need === "needs")) return [];
  const must = all.filter((s) => s.call === inside || subagentNeed(s, task) === "working");
  const rest = all.filter((s) => !must.includes(s));
  const kept = new Set([...must, ...rest.slice(Math.min(rest.length, Math.max(0, must.length + rest.length - LISTED)))]);
  return all.filter((s) => kept.has(s));
}

/** The agent's own call that a subagent's step goes back to. */
export function startedBy(events: TaskEvent[], step: TaskEvent): string | null {
  const above = new Map(events.filter((e) => e.call && isSubagent(e)).map((e) => [e.call!, e.within]));
  let call = step.within ?? null;
  for (let n = 0; call && above.get(call) && n < 20; n++) call = above.get(call)!;
  return call && above.has(call) ? call : null;
}
