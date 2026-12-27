import type { TaskEvent } from "./model";

/** The lines a review asks about: one part of a change. */
export interface Asked {
  path: string;
  lines: string[];
}

const changed = (lines: string[]) => lines.filter((l) => /^[+-]/.test(l) && l.slice(1).trim());

/** The step that wrote a part of a change: the latest edit of its file that
 *  shares the most changed lines with it. Null when no edit does, as for a
 *  file a command wrote. */
export function stepThatWrote(events: TaskEvent[], asked: Asked): number | null {
  const wanted = new Set(changed(asked.lines));
  const edits = new Map<string, TaskEvent>();
  let best: { seq: number; shared: number } | null = null;
  const weigh = (edit: TaskEvent, diff: string | undefined) => {
    if (!diff || edit.path !== asked.path) return;
    const shared = new Set(changed(diff.split("\n")).filter((l) => wanted.has(l))).size;
    if (shared && shared >= (best?.shared ?? 0)) best = { seq: edit.seq, shared };
  };
  for (const e of events) {
    if (e.kind === "edit") {
      if (e.call) edits.set(e.call, e);
      weigh(e, e.diff);
    } else if (e.kind === "out" && e.call && edits.has(e.call) && !e.exit) {
      weigh(edits.get(e.call)!, e.diff);
    }
  }
  return (best as { seq: number } | null)?.seq ?? null;
}

let sought: { task: string; asked: Asked } | null = null;

/** Have the task's page open at the step that wrote this. */
export function seekStep(task: string, asked: Asked) {
  sought = { task: task.toUpperCase(), asked };
}

/** What its page was opened for. It stays until `soughtDone`. */
export function soughtIn(task: string): Asked | null {
  return sought?.task === task.toUpperCase() ? sought.asked : null;
}

export function soughtDone() {
  sought = null;
}
