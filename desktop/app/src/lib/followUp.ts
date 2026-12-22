// Carrying on a task: a message to its agent now, or once the agent is done.
// What waits is kept here, outside any screen, so reading another task or a
// file meanwhile neither loses the words nor holds them back.

import { useEffect, useRef, useSyncExternalStore } from "react";
import { toast } from "sonner";
import { message } from "./backend";
import { STOPPED, takesMessages, taskInput, taskTitle, threadRoot, type NotesState, type Task } from "./model";
import { repoPath, useStore, type RepoData } from "./store";

type Call = <T>(repo: string, method: string, path: string, body?: unknown) => Promise<T>;

/** Send *text* to the agent of *task*. A change goes on in its own session and
 *  worktree; where those are gone (it was merged, or was only a question) the
 *  words are asked again on its thread, by a task that gets to read it.
 *  Resolves to the task that carries on. */
export async function followUp(call: Call, d: RepoData | undefined, repo: string, task: Task, text: string): Promise<string> {
  const annotations = d?.notes?.annotations ?? [];
  const messages = repoPath(d, `/tasks/${task.id}/messages`);
  if (!messages) throw new Error("This repository is not open yet");
  if (takesMessages(task, annotations)) {
    await call(repo, "POST", messages, { text });
    return task.id;
  }
  const first = taskInput(task, annotations);
  if (!first) throw new Error("This task's request is not loaded yet");
  const asked = await call<{ id: string }>(repo, "POST", repoPath(d, "/annotations")!, {
    kind: "request",
    text,
    on: first.on,
    reply_to: threadRoot(first, annotations).id,
  });
  const next = await call<Task>(repo, "POST", repoPath(d, "/tasks")!, {
    annotations: [asked.id],
    agent: task.agent,
    model: task.model ?? "",
    effort: task.effort ?? "",
  });
  return next.id;
}

/** A message not sent yet: its words, and what it quotes. */
export interface Draft {
  text: string;
  quote: string;
}

/** Drafts by task: the box in a task's own screen and the one beside a file
 *  are the same box, and leaving a task keeps what was typed. */
const drafts = new Map<string, Draft>();

export function draftOf(task: string | null | undefined): Draft {
  return (task ? drafts.get(task) : undefined) ?? { text: "", quote: "" };
}

export function keepDraft(task: string, draft: Partial<Draft>) {
  const next = { ...draftOf(task), ...draft };
  if (next.text || next.quote) drafts.set(task, next);
  else drafts.delete(task);
}

/** Words written while the agent worked. `now`: the agent is being stopped to
 *  hear them. `failed`: they could not be sent, and wait for the person. */
export interface Waiting {
  repo: string;
  task: string;
  text: string;
  now?: boolean;
  failed?: boolean;
}

let waiting: Waiting[] = [];
const heard = new Set<() => void>();

function set(next: Waiting[]) {
  waiting = next;
  heard.forEach((f) => f());
}

function useAllWaiting(): Waiting[] {
  return useSyncExternalStore(
    (f) => {
      heard.add(f);
      return () => heard.delete(f);
    },
    () => waiting,
  );
}

const is = (w: Waiting, repo: string, task: string) => w.repo === repo && w.task === task;

/** What waits for a task's agent, if anything. */
export function useWaiting(repo: string, task: string | undefined): Waiting | undefined {
  return useAllWaiting().find((w) => !!task && is(w, repo, task));
}

/** Send this once the agent is done, after what already waits. */
export function sendLater(repo: string, task: string, text: string) {
  const was = waiting.find((w) => is(w, repo, task));
  set([...waiting.filter((w) => w !== was), { repo, task, text: was ? `${was.text}\n\n${text}` : text }]);
}

/** Don't wait for the agent to finish: stop it, and what waits goes next. A
 *  task that has not started yet has nothing to stop, and hears it first. */
export async function sendNow(call: Call, d: RepoData | undefined, repo: string, task: string) {
  set(waiting.map((w) => (is(w, repo, task) ? { ...w, now: true } : w)));
  const path = repoPath(d, `/tasks/${task}/stop`);
  if (path) await call(repo, "POST", path);
}

/** Take back what waits, to edit it. */
export function takeBack(repo: string, task: string): string {
  const was = waiting.find((w) => is(w, repo, task));
  if (was) set(waiting.filter((w) => w !== was));
  return was?.text ?? "";
}

const busy = (t: Task) => t.status === "queued" || t.status === "running";

/** The task a waiting message can go to now: its agent is at rest. */
function rested(w: Waiting, notes: NotesState | undefined): Task | undefined {
  const task = notes?.tasks.find((t) => t.id === w.task);
  return !task || w.failed || busy(task) ? undefined : task;
}

/** The turn it waited for did not end well: the person stopped it, not to
 *  hear this, or it failed. What was to follow may no longer make sense, so
 *  it is theirs again instead of starting the agent once more. */
const isMoot = (w: Waiting, task: Task) => (task.error === STOPPED ? !w.now : task.status === "failed");

/** Sends what waits, whatever the window shows. Rendered once. */
export function WaitingMessages() {
  const { data, call, view, go, refreshNotes, refreshCheckouts } = useStore();
  const all = useAllWaiting();
  const now = useRef({ data, view });
  now.current = { data, view };
  useEffect(() => {
    for (const w of all) {
      const d = data[w.repo];
      const task = rested(w, d?.notes);
      if (!task) continue;
      if (isMoot(w, task)) {
        set(waiting.map((x) => (x === w ? { ...w, now: false, failed: true } : x)));
        continue;
      }
      set(waiting.filter((x) => x !== w));
      void followUp(call, d, w.repo, task, w.text)
        .then(async (next) => {
          await Promise.all([refreshNotes(w.repo), refreshCheckouts(w.repo)]);
          const { view } = now.current;
          if (next !== task.id && view.kind === "task" && view.repo === w.repo && view.task === task.id)
            go({ kind: "task", repo: w.repo, task: next });
        })
        .catch((e) => {
          set([...waiting, { ...w, now: false, failed: true }]);
          toast.error(`Not sent to “${taskTitle(task, d?.notes?.annotations ?? [])}”: ${message(e)}`);
        });
    }
  }, [all, data, call, go, refreshNotes, refreshCheckouts]);
  return null;
}
