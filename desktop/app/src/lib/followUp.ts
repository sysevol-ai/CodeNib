// Carrying on a task: a message to its agent now, or once the agent is done.
// What waits is kept here, outside any screen, so reading another task or a
// file meanwhile neither loses the words nor holds them back.

import { useEffect, useRef, useSyncExternalStore } from "react";
import { toast } from "sonner";
import { message } from "./backend";
import { agentHas } from "./lineComments";
import { STOPPED, takesMessages, taskInput, taskTitle, threadRoot, type NotesState, type Task } from "./model";
import { repoPath, useStore, type RepoData } from "./store";

type Call = <T>(repo: string, method: string, path: string, body?: unknown) => Promise<T>;

/** Send *text* to the agent of *task*. A change goes on in its own session and
 *  worktree, which is made again for one that was merged or was only a
 *  question; where it cannot go on (it was discarded, or applied hunk by
 *  hunk) the words are asked again on its thread, by a task that gets to
 *  read it.
 *  Resolves to the task that carries on. `comments`: those on lines of the
 *  change that the text is made of, by id. */
export async function followUp(
  call: Call,
  d: RepoData | undefined,
  repo: string,
  task: Task,
  text: string,
  comments: string[] = [],
): Promise<string> {
  const annotations = d?.notes?.annotations ?? [];
  const messages = repoPath(d, `/tasks/${task.id}/messages`);
  if (!messages) throw new Error("This project is not open yet");
  if (takesMessages(task, annotations)) {
    await call(repo, "POST", messages, { text, ...(comments.length ? { comments } : {}) });
    agentHas(comments);
    return task.id;
  }
  const first = taskInput(task, annotations);
  if (!first) throw new Error("This task's request is not loaded yet");
  const root = threadRoot(first, annotations);
  const asked = await call<{ id: string }>(repo, "POST", repoPath(d, "/annotations")!, {
    kind: "request",
    text,
    on: first.on,
    reply_to: root.id,
  });
  // Asked again, it is not done with any more: the new answer waits for them.
  if (root.status === "resolved") await call(repo, "PATCH", repoPath(d, `/annotations/${root.id}`)!, { status: "open" });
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
const UNSENT = "codenib.unsent";
/** What waited for an agent when the app was closed: it goes back to the box. */
const UNHEARD = "codenib.unheard";
/** As many as are kept for the next time the app opens. */
const KEPT = 50;
const drafts = new Map<string, Draft>(savedDrafts());

function savedDrafts(): [string, Draft][] {
  const read = (key: string) => {
    try {
      const saved = JSON.parse(localStorage.getItem(key) ?? "[]");
      return Array.isArray(saved) ? saved : [];
    } catch {
      return [];
    }
  };
  const saved = new Map<string, Draft>(read(UNSENT));
  const unheard: [string, string][] = read(UNHEARD);
  if (!unheard.length) return [...saved];
  for (const [task, text] of unheard) {
    const had = saved.get(task);
    saved.set(task, { text: [text, had?.text].filter(Boolean).join("\n\n"), quote: had?.quote ?? "" });
  }
  try {
    localStorage.setItem(UNSENT, JSON.stringify([...saved].slice(-KEPT)));
    localStorage.removeItem(UNHEARD);
  } catch {
    // They are in the box at least until the window closes.
  }
  return [...saved];
}

export function draftOf(task: string | null | undefined): Draft {
  return (task ? drafts.get(task) : undefined) ?? { text: "", quote: "" };
}

export function keepDraft(task: string, draft: Partial<Draft>) {
  const next = { ...draftOf(task), ...draft };
  const had = drafts.delete(task);
  if (next.text || next.quote) drafts.set(task, next);
  else if (!had) return;
  try {
    localStorage.setItem(UNSENT, JSON.stringify([...drafts].slice(-KEPT)));
  } catch {
    // They stay for as long as the window is open.
  }
}

/** One message written while the agent worked. The service tells when the agent
 *  heard it by its id. `sent`: it is with the agent, which hears it at its next
 *  step; `sending`: on its way there; `later`: it goes once the agent is done. */
interface Part {
  id: string;
  text: string;
  state: "new" | "sending" | "sent" | "later";
  /** The comments on lines of the change it is made of. They are among the
   *  notes: when it does not go after all, they are to be sent there again. */
  comments?: string[];
}

/** Words written while the agent worked, not heard yet. `now`: the agent is
 *  being stopped to hear them. `failed`: they could not be sent, and wait for
 *  the person. `sent`: the agent has them, and hears them at its next step. */
export interface Waiting {
  repo: string;
  task: string;
  parts: Part[];
  text: string;
  sent: boolean;
  now?: boolean;
  failed?: boolean;
}

let waiting: Waiting[] = [];
const heard = new Set<() => void>();

function set(next: Waiting[]) {
  waiting = next;
  try {
    const words = waiting.map((w) => [w.task, wordsOf(typed(w.parts))]);
    localStorage.setItem(UNHEARD, JSON.stringify(words.filter(([, text]) => text)));
  } catch {
    // They wait for as long as the window is open.
  }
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
const waitingFor = (repo: string, task: string) => waiting.find((w) => is(w, repo, task));

const wordsOf = (parts: Part[]) => parts.map((p) => p.text).join("\n\n");
/** What was written in the box, which has to be given back there. */
const typed = (parts: Part[]) => parts.filter((p) => !p.comments);
const commentsIn = (parts: Part[]) => parts.flatMap((p) => p.comments ?? []);

/** Change what waits for a task; with no part left, nothing does. */
function change(repo: string, task: string, to: (w: Waiting) => Partial<Waiting>) {
  set(
    waiting.flatMap((w) => {
      if (!is(w, repo, task)) return [w];
      const next = { ...w, ...to(w) };
      if (!next.parts.length) return [];
      return [{ ...next, text: wordsOf(next.parts), sent: next.parts.every((p) => p.state === "sent") }];
    }),
  );
}

const setPart = (repo: string, task: string, id: string, state: Part["state"]) =>
  change(repo, task, (w) => ({ parts: w.parts.map((p) => (p.id === id ? { ...p, state } : p)) }));

/** What waits for a task's agent, if anything. */
export function useWaiting(repo: string, task: string | undefined): Waiting | undefined {
  return useAllWaiting().find((w) => !!task && is(w, repo, task));
}

/** Say this to a working agent: at its next step where it can listen, else
 *  once it is done; after what already waits. */
export function sendLater(repo: string, task: string, text: string, comments?: string[]) {
  const part: Part = { id: crypto.randomUUID(), text, state: "new", comments };
  if (!waitingFor(repo, task)) set([...waiting, { repo, task, parts: [], text: "", sent: false }]);
  change(repo, task, (w) => ({ parts: [...w.parts, part] }));
}

/** The agent heard these: they are part of the conversation now. */
export function wereHeard(repo: string, task: string, ids: string[]) {
  const parts = waitingFor(repo, task)?.parts.filter((p) => ids.includes(p.id)) ?? [];
  agentHas(commentsIn(parts));
  if (parts.length)
    change(repo, task, (w) => ({ parts: w.parts.filter((p) => !ids.includes(p.id)) }));
}

/** Don't wait for the agent to finish: stop it, and what waits goes next. A
 *  task that has not started yet has nothing to stop, and hears it first. */
export async function sendNow(call: Call, d: RepoData | undefined, repo: string, task: string) {
  change(repo, task, () => ({ now: true }));
  const path = repoPath(d, `/tasks/${task}/stop`);
  if (path) await call(repo, "POST", path);
}

/** Take back what waits, to edit it: the words the agent will not hear.
 *  Comments go back to their lines instead. */
export async function takeBack(call: Call, d: RepoData | undefined, repo: string, task: string): Promise<string> {
  const was = waitingFor(repo, task);
  if (!was) return "";
  set(waiting.filter((w) => w !== was));
  const kept = await Promise.all(
    was.parts.map(async (p) => {
      if (p.state === "new" || p.state === "later") return p;
      const path = repoPath(d, `/tasks/${task}/steer/${p.id}`);
      try {
        const { taken } = await call<{ taken: boolean }>(repo, "DELETE", path!);
        return taken ? p : undefined;
      } catch {
        return p; // Better said twice than lost.
      }
    }),
  );
  const left = kept.filter((p) => p !== undefined);
  if (left.length < kept.length) toast.info("The agent has already read it");
  else if (typed(left).length < left.length) toast.info("The comments are on their lines again, not sent");
  return wordsOf(typed(left));
}

/** Whether a task's agent hears messages while it works. */
export const hearsAtOnce = (task: Task | undefined): boolean =>
  task?.kind === "change" && !(task.mode === "plan" && !task.approved);

/** What the box says while a task's agent works, and the same in fewer words. */
export const workingHint = (task: Task | undefined, agent: string): string[] =>
  hearsAtOnce(task)
    ? [`${agent} is working; it reads what you send at its next step`, "It reads what you send at its next step", "Heard at its next step"]
    : [`${agent} is working; what you send now goes when it is done`, "What you send now goes when it is done", "Sent when it is done"];

const busy = (t: Task) => t.status === "queued" || t.status === "running";

/** The task a waiting message can go to now: its agent is at rest. */
function rested(w: Waiting, notes: NotesState | undefined): Task | undefined {
  const task = notes?.tasks.find((t) => t.id === w.task);
  const unsure = w.parts.some((p) => p.state === "sending");
  return !task || w.failed || unsure || busy(task) ? undefined : task;
}

/** The turn it waited for did not end well: the person stopped it, not to
 *  hear this, or it failed. What was to follow may no longer make sense, so
 *  it is theirs again instead of starting the agent once more. */
const isMoot = (w: Waiting, task: Task) => (task.error === STOPPED ? !w.now : task.status === "failed");

/** How soon to try an agent again that was not listening yet. */
const LISTENS_MS = 1500;

/** The next message to hand a working agent; one at a time keeps their order. */
function nextToSay(w: Waiting): Part | undefined {
  if (w.now || w.failed) return undefined;
  const first = w.parts.find((p) => p.state !== "sent");
  return first?.state === "new" ? first : undefined;
}

/** Hand one message to an agent at work. */
async function steer(call: Call, d: RepoData | undefined, w: Waiting, part: Part) {
  const path = repoPath(d, `/tasks/${w.task}/steer`);
  if (!path) return;
  setPart(w.repo, w.task, part.id, "sending");
  let status = "later";
  try {
    status = (await call<{ status: string }>(w.repo, "POST", path, { id: part.id, text: part.text, comments: part.comments })).status;
  } catch (e) {
    // An older CodeNib cannot; anything else is a lost connection.
    if (!/HTTP 40[45]/.test(message(e))) status = "soon";
  }
  if (status === "soon") await new Promise((r) => window.setTimeout(r, LISTENS_MS));
  setPart(w.repo, w.task, part.id, status === "sent" ? "sent" : status === "soon" ? "new" : "later");
}

/** Sends what waits, whatever the window shows. Rendered once. */
export function WaitingMessages() {
  const { data, call, view, go, refreshNotes, refreshCheckouts } = useStore();
  const all = useAllWaiting();
  const now = useRef({ data, view });
  now.current = { data, view };
  useEffect(() => {
    for (const w of all) {
      const d = data[w.repo];
      const known = d?.notes?.tasks.find((t) => t.id === w.task);
      if (known?.heard && w.parts.some((p) => known.heard!.includes(p.id))) {
        wereHeard(w.repo, w.task, known.heard);
        return; // What is left is looked at anew.
      }
      const part = known && busy(known) ? nextToSay(w) : undefined;
      if (part) {
        void steer(call, d, w, part);
        return;
      }
      const task = rested(w, d?.notes);
      if (!task) continue;
      if (isMoot(w, task)) {
        change(w.repo, w.task, () => ({ now: false, failed: true, parts: typed(w.parts) }));
        return;
      }
      set(waiting.filter((x) => x !== w));
      void followUp(call, d, w.repo, task, w.text, commentsIn(w.parts))
        .then(async (next) => {
          await Promise.all([refreshNotes(w.repo), refreshCheckouts(w.repo)]);
          const { view } = now.current;
          if (next !== task.id && view.kind === "task" && view.repo === w.repo && view.task === task.id)
            go({ kind: "task", repo: w.repo, task: next });
        })
        .catch((e) => {
          const parts = typed(w.parts);
          if (parts.length) set([...waiting, { ...w, parts, text: wordsOf(parts), now: false, failed: true }]);
          toast.error(`Not sent to “${taskTitle(task, d?.notes?.annotations ?? [])}”: ${message(e)}`);
        });
      return;
    }
  }, [all, data, call, go, refreshNotes, refreshCheckouts]);
  return null;
}
