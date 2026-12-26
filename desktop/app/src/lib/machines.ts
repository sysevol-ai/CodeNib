// One project on several machines. Each has a service of its own, and this
// app is connected to all of them: it carries the threads' messages between
// them, and a thread's work from one to another.

import { useEffect, useRef } from "react";
import { backend, type RepoView, type WriterId } from "./backend";
import { taskTitle, type NotesState, type Task } from "./model";
import { repoPath, type RepoData } from "./store";
import { taskEffort, taskMode, taskModel } from "./taskModel";

type Data = Record<string, RepoData>;

/** A machine's name as a thread's address has it; the service's
 *  `machine_name` does the same. */
export const machineName = (host: string) =>
  host
    .toLowerCase()
    .replace(/[^a-z0-9.]+/g, "-")
    .replace(/^[-.]+|[-.]+$/g, "")
    .slice(0, 40) || "elsewhere";

/** The same project on the other machines, as far as it is open there. */
export function siblings(repos: RepoView[], path: string): RepoView[] {
  const here = repos.find((r) => r.path === path);
  if (!here?.id) return [];
  return repos.filter((r) => r.path !== path && r.id === here.id && r.host !== here.host);
}

/** The thread that `<machine>--<end of its id>` names, seen from *path*. */
export function threadAt(repos: RepoView[], data: Data, path: string, address: string): { repo: string; task: string } | null {
  const cut = address.lastIndexOf("--");
  if (cut < 0) return null;
  const [machine, end] = [address.slice(0, cut), address.slice(cut + 2)];
  for (const r of siblings(repos, path)) {
    if (machineName(r.host) !== machine) continue;
    const task = data[r.path]?.notes?.tasks.find((t) => t.id.toLowerCase().endsWith(end));
    if (task) return { repo: r.path, task: task.id };
  }
  return null;
}

/** The thread that one from another machine can be merged back into. */
export function originOf(repos: RepoView[], data: Data, path: string, task: Task) {
  const { machine, id } = task.away ?? {};
  if (!machine || !id) return null;
  const at = threadAt(repos, data, path, `${machine}--${id.toLowerCase()}`);
  const host = repos.find((r) => r.path === at?.repo)?.host;
  const it = at && data[at.repo]?.notes?.tasks.find((t) => t.id === at.task);
  return at && host && it?.worktree && OPEN.includes(it.status) ? { ...at, host } : null;
}

const OPEN = ["queued", "running", "needs_review"];

function known(notes: NotesState | undefined, host: string) {
  return (notes?.tasks ?? [])
    .filter((t) => t.kind === "change" && OPEN.includes(t.status))
    .slice(-12)
    .reverse()
    .map((t) => ({
      machine: host,
      id: t.id,
      title: taskTitle(t, notes!.annotations),
      agent: t.agent,
      working: t.status !== "needs_review",
    }));
}

interface Letter {
  id: string;
  to: string;
}

/** Tell each machine which threads the others have, and take what its
 *  threads wrote to them. A message leaves its outbox only once it is there. */
export function useMachines(repos: RepoView[], data: Data, refresh: (repo: string) => void) {
  const now = useRef({ repos, data, refresh });
  now.current = { repos, data, refresh };
  const several = repos.some((r) => r.status === "ready" && siblings(repos, r.path).length > 0);
  useEffect(() => {
    if (!several) return;
    let busy = false;
    const meet = async (path: string) => {
      const { repos, data } = now.current;
      const here = repos.find((r) => r.path === path);
      const others = siblings(repos, path).filter((r) => r.status === "ready");
      const to = repoPath(data[path], "/elsewhere");
      if (!here || !to) return;
      const threads = others.flatMap((r) => known(data[r.path]?.notes, r.host));
      const { letters } = await backend.api<{ letters: Letter[] }>(path, "PUT", to, { here: here.host, threads });
      for (const letter of letters) {
        const at = others.find((r) => data[r.path]?.notes?.tasks.some((t) => t.id === letter.to));
        const post = at && repoPath(data[at.path], "/letters");
        if (!post) continue; // that machine is not connected now
        await backend.api(at.path, "POST", post, letter);
        await backend.api(path, "DELETE", repoPath(data[path], `/letters/${letter.id}`)!);
        now.current.refresh(at.path);
      }
    };
    const timer = window.setInterval(() => {
      if (busy) return;
      busy = true;
      const { repos } = now.current;
      const open = repos.filter((r) => r.status === "ready" && siblings(repos, r.path).length > 0);
      // One machine that fails does not keep the others from theirs.
      void Promise.allSettled(open.map((r) => meet(r.path))).then(() => (busy = false));
    }, 4000);
    return () => window.clearInterval(timer);
  }, [several]);
}

/** Bring a thread to another machine, as a thread there. With *parent*, a
 *  thread of that machine, it is merged into that one. */
export async function bring(
  data: Data,
  from: string,
  task: Task,
  to: string,
  how: { agent?: WriterId; parent?: string } = {},
): Promise<Task> {
  const there = (rest: string) => {
    const path = repoPath(data[to], rest);
    if (!path) throw new Error("The project is not open on that machine yet");
    return path;
  };
  const { have } = await backend.api<{ have: string[] }>(to, "GET", there("/commits"));
  const parcel = await backend.api(from, "POST", repoPath(data[from], `/tasks/${task.id}/parcel`)!, { have });
  const { agent, parent } = how;
  return backend.api<Task>(to, "POST", there("/arrivals"), {
    parcel,
    ...(agent ? { agent, model: taskModel(agent), effort: taskEffort(agent), mode: taskMode(agent) } : {}),
    ...(parent ? { parent } : {}),
  });
}
