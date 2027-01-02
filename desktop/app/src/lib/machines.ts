// One project on several machines. Each has a service of its own, and this
// app is connected to all of them: it carries the threads' messages between
// them, and a thread's work from one to another.

import { useEffect, useRef } from "react";
import { backend, hostOf, pathOf, type AgentStatus, type HostView, type RepoView, type WriterId } from "./backend";
import { agentName, mergeThreads, needing, recentThreads, taskTitle, type NotesState, type RecentThread, type Task } from "./model";
import { repoPath, useStore, type RepoData } from "./store";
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

export const THIS_MAC = "This Mac";

/** One machine that a project can be worked on. */
export interface Machine {
  /** The SSH alias; none for this Mac. */
  alias: string;
  name: string;
  /** The project there, as this app names it; none where it is not. */
  key?: string;
  /** Its folder there. */
  folder?: string;
  /** The project in the app that knows this copy, when it is not open yet. */
  via?: string;
}

/** The machines a project can run on: where it is, then this Mac and the
 *  hosts in use that do not have it. One that is not in the app is nowhere. */
export function machinesFor(repos: RepoView[], hosts: HostView[], path: string): Machine[] {
  const here = repos.find((r) => r.path === path);
  const all: Machine[] = (here ? [here, ...repos.filter((r) => r !== here && here.id && r.id === here.id)] : []).map((r) => ({
    alias: r.alias ?? "",
    name: r.host,
    key: r.path,
    folder: pathOf(r.path),
  }));
  const open = new Set(all.map((m) => m.alias));
  for (const { key: via } of [...all])
    for (const clone of repos.find((r) => r.path === via)?.clones ?? []) {
      const alias = hostOf(clone) ?? "";
      if (open.has(alias) || all.some((m) => m.key === clone)) continue;
      all.push({ alias, name: alias || THIS_MAC, key: clone, folder: pathOf(clone), via });
    }
  for (const alias of ["", ...hosts.filter((h) => h.added).map((h) => h.alias)])
    if (!all.some((m) => m.alias === alias)) all.push({ alias, name: alias || THIS_MAC });
  const place = (m: Machine) => (m.alias ? 1 + hosts.findIndex((h) => h.alias === m.alias) || hosts.length + 1 : 0);
  return all.sort((a, b) => place(a) - place(b));
}

/** What the copies of a project share: which project it is. */
export const projectKey = (r: Pick<RepoView, "id" | "path">) => r.id ?? r.path;

/** Each project once, whatever machines it is open on: as the one in use, else
 *  where the person last worked on it, else its first. */
export function projectsOnce(projects: RepoView[], using: string): Once[] {
  const groups = new Map<string, RepoView[]>();
  for (const r of projects) groups.set(projectKey(r), [...(groups.get(projectKey(r)) ?? []), r]);
  return [...groups.entries()].map(([id, all]) => {
    const last = lastUsed()[id];
    return { repo: all.find((r) => r.path === using) ?? all.find((r) => r.path === last) ?? all[0], on: [...new Set([...all.map((r) => r.host), ...all.flatMap((r) => r.clones).map((c) => hostOf(c) ?? THIS_MAC)])], all };
  });
}

/** The projects with those at `paths` in that order, in the places these had,
 *  as the app keeps them. */
export function arranged(repos: RepoView[], paths: string[]): RepoView[] {
  const named = repos.filter((r) => paths.includes(r.path)).sort((a, b) => paths.indexOf(a.path) - paths.indexOf(b.path));
  return repos.map((r) => (paths.includes(r.path) ? named.shift()! : r));
}

export interface Once {
  repo: RepoView;
  /** The machines that have it, by name. */
  on: string[];
  /** As what it is open, on one or several of them. */
  all: RepoView[];
}

/** A project keeps one name, also where a machine writes that in another way. */
export const projectName = ({ all }: Once) => (all.find((r) => !r.alias) ?? all[0]).name;

/** What tells a project from another of its name: the machine, if that is not
 *  this Mac, or the folder it is in where both are on one machine. */
export function nameAside(project: Once, projects: Once[]): string {
  const at = ({ repo }: Once) => repo.alias ?? "";
  const like = projects.filter((p) => p !== project && projectName(p) === projectName(project));
  return like.some((p) => at(p) === at(project)) ? pathOf(project.repo.path).split("/").slice(-2)[0] : like.length ? at(project) : "";
}

/** What tells one copy of a project from its others: the machine, if that is
 *  not this Mac, and the folder, if the machine has more than one. */
export function placeName(repo: RepoView, all: RepoView[]): string {
  const more = all.some((r) => r !== repo && r.host === repo.host);
  return [repo.alias, more && pathOf(repo.path).split("/").pop()].filter(Boolean).join(" · ");
}

/** A thread among all of its project's. Copies of a project can hold the same
 *  thread, so `id` (and `parent`) also say which copy it is in. */
export interface ListedThread extends RecentThread {
  repo: RepoView;
  /** Its id in that copy. */
  task: string;
  /** From the service there, not as last seen. */
  live: boolean;
}

export const listedId = (repo: string, task: string) => `${task} ${repo}`;

const threadsOf = new WeakMap<NotesState, RecentThread[]>();
function threadsIn(notes: NotesState): RecentThread[] {
  const known = threadsOf.get(notes) ?? recentThreads(notes);
  threadsOf.set(notes, known);
  return known;
}

/** The threads of a project from every machine it is open on, in one list: a
 *  person looks for what they asked for, not for where it runs. One continued
 *  on another machine stands under the thread it came from, as any fork. */
export function projectThreads(all: RepoView[], data: Data): ListedThread[] {
  const lists = all.map((repo) => {
    const { notes, recent } = data[repo.path] ?? {};
    return (notes ? threadsIn(notes) : (recent ?? [])).map((t): ListedThread => ({
      ...t,
      id: listedId(repo.path, t.id),
      parent: t.parent && listedId(repo.path, t.parent),
      repo,
      task: t.id,
      live: !!notes,
    }));
  });
  const threads = all.length > 1 ? lists.flat() : [];
  for (const t of threads) {
    if (t.parent || !t.from) continue;
    const { machine, id } = t.from;
    t.parent = threads.find((o) => o.repo !== t.repo && o.task === id && machineName(o.repo.host) === machine)?.id;
  }
  return mergeThreads(lists, (t) => t.task);
}

/** How many of its threads wait for the person: of a project that is not open,
 *  as last seen. */
export function needsIn(d: Data[string] | undefined): number {
  return d?.notes ? needing(d.notes) : (d?.recent ?? []).filter((t) => t.need === "needs").length;
}

/** The latest a person worked on, first; one with no thread stays in its place
 *  after those that have some. */
export function byRecency(projects: Once[], data: Data): Once[] {
  const at = (r: RepoView) =>
    (data[r.path]?.notes?.tasks.map((t) => t.started || t.created) ?? data[r.path]?.recent?.map((t) => t.at) ?? []).reduce((a, b) => (b > a ? b : a), "");
  const last = new Map(projects.map((p) => [p, p.all.map(at).reduce((a, b) => (b > a ? b : a), "")]));
  return [...projects].sort((a, b) => last.get(b)!.localeCompare(last.get(a)!));
}

const LAST = "codenib.machine-of";
function lastUsed(): Record<string, string> {
  try {
    return JSON.parse(localStorage.getItem(LAST) ?? "{}") as Record<string, string>;
  } catch {
    return {};
  }
}
/** The person works on this project there from now on. */
export function worksThere(id: string | null | undefined, path: string) {
  if (id) localStorage.setItem(LAST, JSON.stringify({ ...lastUsed(), [id]: path }));
}

/** The agents of the machine a project is on, or of *alias*; null until that
 *  machine was asked. */
export function useAgentsAt(repo: string, alias?: string): AgentStatus[] | null {
  const { agents, hosts } = useStore();
  return agentsAt(agents, hosts, alias ?? hostOf(repo) ?? "");
}

export function agentsAt(agents: AgentStatus[] | null, hosts: HostView[], alias: string): AgentStatus[] | null {
  if (!alias) return agents;
  const host = hosts.find((h) => h.alias === alias);
  if (!host?.probed || !host.reachable) return null;
  return host.agents
    .filter((a) => !a.problem)
    .map((a) => ({ ...a, name: agentName(a.id), detail: a.detail, path: null, install: "", docs: "", host: alias }));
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
