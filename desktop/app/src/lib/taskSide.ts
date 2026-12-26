import { useCallback, useSyncExternalStore, type ReactNode, type UIEvent } from "react";
import type { Annotation, Task, TaskEvent } from "./model";

// What stands beside a task, for the pane beside a file opened from it: the
// same parts in the same places, so the list under the pointer stays put.

export interface TaskSide {
  /** The run these parts tell of; a later one says other things. */
  run: string;
  first?: Annotation;
  events: TaskEvent[];
  goal?: ReactNode;
  /** What it changed and what that reaches. */
  parts: (pick: (path: string) => void, shown: string | null) => ReactNode;
}

const sides = new Map<string, TaskSide>();
const heard = new Set<() => void>();

export function keepSide(task: string, side: TaskSide) {
  sides.delete(task);
  sides.set(task, side);
  if (sides.size > 20) sides.delete(sides.keys().next().value!);
  heard.forEach((tell) => tell());
}

export function useSide(task: string | undefined, run: string): TaskSide | undefined {
  return useSyncExternalStore(
    (tell) => (heard.add(tell), () => void heard.delete(tell)),
    () => {
      const side = task ? sides.get(task) : undefined;
      return side?.run === run ? side : undefined;
    },
  );
}

export const runOf = (task: Task) => `${task.status} ${task.finished}`;

/** A task and the files opened from it show one list: how far down each
 *  project's is scrolled, and the folders open in it. */
const tops = new Map<string, number>();
export function useSideScroll(repo: string) {
  const ref = useCallback(
    (pane: HTMLElement | null) => {
      if (pane) pane.scrollTop = tops.get(repo) ?? 0;
    },
    [repo],
  );
  return { ref, onScroll: (e: UIEvent<HTMLElement>) => e.target === e.currentTarget && void tops.set(repo, e.currentTarget.scrollTop) };
}

const folders = new Map<string, Set<string>>();
export const openFolders = (repo: string) => folders.get(repo) ?? new Set<string>();
export const keepFolders = (repo: string, open: Set<string>) => void folders.set(repo, open);
