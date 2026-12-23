import { useSyncExternalStore } from "react";

// What a conversation's own list of contents knows: which of the person's
// messages is being read, and which have what followed them folded away. The
// steps tell it as they scroll; the list beside them shows it.

/** A message is known by its step's number; the one a task began with is 0. */
interface Plan {
  at: number;
  folded: ReadonlySet<number>;
}

const EMPTY: Plan = { at: 0, folded: new Set() };
const plans = new Map<string, Plan>();
const heard = new Set<() => void>();
const listen = (tell: () => void) => (heard.add(tell), () => void heard.delete(tell));

function put(task: string, next: Partial<Plan>) {
  plans.set(task, { ...(plans.get(task) ?? EMPTY), ...next });
  heard.forEach((tell) => tell());
}

export function useTalkPlan(task: string): Plan {
  return useSyncExternalStore(listen, () => plans.get(task) ?? EMPTY);
}

export function readingAt(task: string, turn: number) {
  if (task && (plans.get(task) ?? EMPTY).at !== turn) put(task, { at: turn });
}

export function foldTurn(task: string, turn: number, fold: boolean) {
  const folded = new Set((plans.get(task) ?? EMPTY).folded);
  if (fold) folded.add(turn);
  else folded.delete(turn);
  put(task, { folded });
}

export const foldTurns = (task: string, turns: number[]) => put(task, { folded: new Set(turns) });

/** Have the conversation show this message at its top. */
export function goToTurn(task: string, turn: number) {
  window.dispatchEvent(new CustomEvent("codenib:go-turn", { detail: { task, turn } }));
}
