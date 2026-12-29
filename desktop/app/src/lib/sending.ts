// Sending a new thread, from its box or, once its project is open, for the
// person who looks at something else by then.

import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { backend, hostOf, message, type RepoView, type WriterId } from "./backend";
import { agentsAt } from "./machines";
import { agentProblem } from "./agentProblem";
import type { Annotation, Task } from "./model";
import { dropThread, filesAway, onScreen, sendingThread, settleFile, theThread, unholdThread, useAllNewThreads, type Chosen } from "./newThreads";
import { keepAlong } from "./pictures";
import { repoPath, useStore, type RepoData } from "./store";
import { taskEffort, taskMode, taskModel } from "./taskModel";

/** A command the repository keeps in .claude/commands. */
export interface RepoCommand {
  name: string;
  description: string;
  hint: string;
  body: string;
}

/** A task that starts with one of the repository's commands becomes that
 *  command's text, with what follows the name as its $ARGUMENTS (and $1,
 *  $2… word by word), so either agent gets the whole prompt. */
export function expandCommand(text: string, commands: RepoCommand[]): string {
  const m = /^\/(\S+)(?:\s+([\s\S]*))?$/.exec(text.trim());
  const command = m && commands.find((c) => c.name === m[1]);
  if (!m || !command) return text.trim();
  const args = (m[2] ?? "").trim();
  const words = args ? args.split(/\s+/) : [];
  let used = false;
  const body = command.body
    .replace(/\$ARGUMENTS/g, () => ((used = true), args))
    .replace(/\$([1-9])/g, (_, n: string) => ((used = true), words[Number(n) - 1] ?? ""));
  return (used || !args ? body : `${body}\n\n${args}`).trim();
}

/** What an agent's thread runs with, as the person set it. */
export const runBy = (id: WriterId) => ({ agent: id, model: taskModel(id), effort: taskEffort(id) });

/** What the next new thread runs with. */
export const chosenFor = (id: WriterId, crew: boolean): Chosen => ({ ...runBy(id), mode: taskMode(id), crew });

/** A thread can start in it: its service answers, and git keeps its folder. */
export const canStart = (project: RepoView | undefined, d: RepoData | undefined) =>
  project?.status === "ready" && !project.no_git && !!d?.info && !!d.notes;

/** Sends an unsent thread of a project that is open, by what was chosen when
 *  the person sent it. */
export function useSendThread() {
  const store = useStore();
  const now = useRef(store);
  now.current = store;
  return useRef(async (repo: string, id: string, { crew, mode, ...how }: Chosen) => {
    const { repos, data, call, agents, hosts, setAccountsOpen, refreshNotes, go } = now.current;
    const thread = theThread(repo, id);
    const project = repos.find((r) => r.path === repo);
    const base = repoPath(data[repo], "");
    if (!thread || thread.sending || !project || !base) return;
    unholdThread(repo, id);
    const problem = agentProblem(agentsAt(agents, hosts, project.alias ?? ""), how.agent);
    if (problem) {
      if (!project.alias) setAccountsOpen(true);
      toast.error(problem);
      return;
    }
    sendingThread(repo, id, true);
    try {
      // Its own commands, whoever sends it: they may not have been read here.
      const commands = /^\s*\//.test(thread.text)
        ? await call<{ commands: RepoCommand[] }>(repo, "GET", `${base}/commands`).then((r) => r.commands ?? [], () => [])
        : [];
      const note = await call<Annotation>(repo, "POST", `${base}/annotations`, {
        kind: "request",
        text: expandCommand(thread.text, commands),
        on: {},
      });
      const task = crew
        ? await call<Task>(repo, "POST", `${base}/crews`, { annotation: note.id, ...how })
        : await call<Task>(repo, "POST", `${base}/tasks`, {
            annotations: [note.id],
            ...how,
            // CodeNib itself changes nothing: a mode chosen for changes, such as
            // Plan, would hold it back where no bar shows it.
            mode: project.home ? "" : mode,
            separate: true,
          });
      // The task's own screen reads it from the notes: have them first.
      await refreshNotes(repo);
      // Someone reading elsewhere by now is not pulled away.
      const waits = onScreen.has(id);
      dropThread(repo, id);
      if (waits) go({ kind: "task", repo, task: task.id });
    } catch (error) {
      sendingThread(repo, id, false);
      toast.error(message(error));
    }
  }).current;
}

/** Opens the projects that still keep files of threads that were sent: once the
 *  app was closed, only the one on screen opens by itself. */
function useKeepers() {
  const { repos, data, open, refreshRepos } = useStore();
  // Each that was asked to open, and whether it is known by now how that went:
  // until then its state is the one from before.
  const asked = useRef(new Map<string, { known: boolean; error: string }>());
  const [news, tell] = useState(0);
  const keepers = {
    ready: (path: string) => repos.find((r) => r.path === path)?.status === "ready" && !!data[path]?.info,
    /** Opens it. Says why it cannot be, once that is known. */
    open: (path: string): string | null => {
      const project = repos.find((r) => r.path === path);
      const host = hostOf(path);
      const name = (project?.name ?? path.split("/").pop()) + (host ? ` on ${host}` : "");
      if (!project) return `${name} has them, and is not in CodeNib any more. Open it again, or take them out.`;
      const before = asked.current.get(path);
      if (before) {
        if (!before.known || project.status === "starting") return null;
        const error = before.error || (project.status === "ready" ? data[path]?.error : project.error || "It stopped.");
        return error ? `${name} has them, and did not open. ${error}` : null;
      }
      const mine = { known: false, error: "" };
      asked.current.set(path, mine);
      // It answers, and is only to be read.
      if (project.status === "ready") open(path);
      void (project.status === "ready" ? Promise.resolve() : backend.start(path).then(() => undefined))
        .catch((error) => void (mine.error = message(error)))
        .then(refreshRepos)
        .catch(() => undefined)
        .then(() => {
          mine.known = true;
          tell((n) => n + 1);
        });
      return null;
    },
    /** What no thread waits for is asked anew the next time. */
    forget: (but: Set<string>) => {
      for (const path of asked.current.keys()) if (!but.has(path)) asked.current.delete(path);
    },
  };
  const now = useRef(keepers);
  now.current = keepers;
  return { keepers: now, news };
}

/** Sees to the threads that wait for their project to open: what their words
 *  name goes along to its machine, and those that were sent start. */
export function WaitingThreads() {
  const { repos, data } = useStore();
  const { keepers, news } = useKeepers();
  const threads = useAllNewThreads();
  const send = useSendThread();
  const moving = useRef(new Set<string>());
  // Its files did not go along: they are tried again when the person sends it.
  const failed = useRef(new Set<string>());
  useEffect(() => {
    const wanted = new Set<string>();
    const lost = (repo: string, id: string, why: string) => {
      failed.current.add(`${repo}\0${id}`);
      unholdThread(repo, id);
      toast.error("The files with your words did not go along. Send to try again.", { description: why });
    };
    for (const [repo, { list }] of Object.entries(threads)) {
      if (!canStart(repos.find((r) => r.path === repo), data[repo])) continue;
      for (const t of list) {
        const key = `${repo}\0${t.id}`;
        if (t.sending || t.to || moving.current.has(key)) continue;
        const [file] = filesAway(t);
        if (!file) {
          if (t.held && t.by) void send(repo, t.id, t.by);
          continue;
        }
        if (failed.current.has(key) && !t.held) continue;
        const from = t.kept![file];
        if (!keepers.current.ready(from)) {
          // Nothing is opened for words that are still being written.
          if (!t.held) continue;
          wanted.add(from);
          const why = keepers.current.open(from);
          if (why) lost(repo, t.id, why);
          continue;
        }
        moving.current.add(key);
        failed.current.delete(key);
        // One at a time: each that is there makes this run again for the next.
        void keepAlong(backend.api, data, from, repo, [file])
          .then(([there]) => {
            moving.current.delete(key);
            settleFile(repo, t.id, file, there);
          })
          .catch((error) => {
            moving.current.delete(key);
            lost(repo, t.id, message(error));
          });
      }
    }
    keepers.current.forget(wanted);
  }, [threads, repos, data, send, keepers, news]);
  return null;
}
