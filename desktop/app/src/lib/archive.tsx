// Archiving a thread. What still works in it is stopped first, so that nothing
// goes on out of sight; what it changed stays in its worktree, and a message
// carries it on.

import { useCallback, useEffect } from "react";
import { toast } from "sonner";
import { message } from "./backend";
import { hasEnded, lanesOf, tasksIn, type NotesState, type Task } from "./model";
import { repoPath, useStore } from "./store";
import { archiveThread, isArchived } from "./threadMarks";

/** The tasks of the row that *ids* are in: of a card with several versions,
 *  all of them and what compares them. */
const rowWith = (notes: NotesState | undefined, ids: string[]): Task[] =>
  lanesOf(notes?.tasks ?? []).map(tasksIn).find((tasks) => tasks.some((t) => ids.includes(t.id))) ?? [];

/** Only an agent that may change files can be stopped; a short question about
 *  a page ends by itself. */
export const canStop = (task: Task) => !hasEnded(task) && task.kind === "change";

/** Whether archiving these stops an agent. */
export const stopsAny = (notes: NotesState | undefined, ids: string[]): boolean => rowWith(notes, ids).some(canStop);

/** Those archived while they worked, until they are seen to have ended; true
 *  once their agent was stopped, or is being asked to. */
const ending = new Map<string, boolean>();
const keyOf = (repo: string, task: string) => `${repo} ${task}`;

function useStop() {
  const { data, call } = useStore();
  return useCallback(
    async (repo: string, task: Task) => {
      const path = repoPath(data[repo], `/tasks/${task.id}/stop`);
      if (!path || !canStop(task)) return;
      const key = keyOf(repo, task.id);
      ending.set(key, true);
      // While its checks run there is no agent to stop, but one may follow.
      const { stopped } = await call<{ stopped: boolean }>(repo, "POST", path);
      if (!stopped && ending.has(key)) ending.set(key, false);
    },
    [data, call],
  );
}

/** Put a thread out of the lists, all versions of a card at once. */
export function useArchive() {
  const { data, refreshNotes } = useStore();
  const stop = useStop();
  return async (repo: string, ids: string[]) => {
    const tasks = rowWith(data[repo]?.notes, ids);
    const all = [...new Set([...ids, ...tasks.map((t) => t.id)])];
    const busy = tasks.filter((t) => !hasEnded(t));
    for (const t of busy) ending.set(keyOf(repo, t.id), false);
    try {
      await Promise.all(busy.map((t) => stop(repo, t)));
    } catch (e) {
      // Still at work, so it stays where the person sees it.
      for (const t of busy) ending.delete(keyOf(repo, t.id));
      toast.error(`Not archived: ${message(e)}`);
      return;
    }
    archiveThread(repo, all);
    toast(busy.some(canStop) ? "Stopped and archived" : "Archived", {
      action: { label: "Undo", onClick: () => archiveThread(repo, all, false) },
    });
    if (busy.length) void refreshNotes(repo);
  };
}

/** Puts a thread back in the lists when it is carried on, whoever did that: it
 *  works again, and may come to need the person. Rendered once. */
export function ArchivedThreads() {
  const { data } = useStore();
  const stop = useStop();
  useEffect(() => {
    for (const [repo, { notes }] of Object.entries(data)) {
      for (const tasks of lanesOf(notes?.tasks ?? []).map(tasksIn)) {
        const ids = tasks.map((t) => t.id);
        if (!isArchived(repo, ids)) continue;
        for (const t of tasks) if (hasEnded(t)) ending.delete(keyOf(repo, t.id));
        const busy = tasks.filter((t) => !hasEnded(t));
        if (busy.some((t) => !ending.has(keyOf(repo, t.id)))) archiveThread(repo, ids, false);
        else for (const t of busy) if (!ending.get(keyOf(repo, t.id))) void stop(repo, t).catch(() => ending.set(keyOf(repo, t.id), false));
      }
    }
  }, [data, stop]);
  return null;
}
