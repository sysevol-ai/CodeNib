import type { RepoView } from "./backend";
import type { RepoData } from "./store";
import type { Task, TaskEvent } from "./model";

// CodeNib as an agent (`codenib/control`): it runs the person's projects with
// tools, and each call stands in its conversation as a line that leads to the
// thread it is about. A thread is named `<project>#<the end of its id>`.

type Data = Record<string, RepoData>;

const MARK = "codenib: ";
const REF = /([\w./-]+)#([0-9a-z]{6})\b/g;

export const isAppStep = (e: TaskEvent) => e.kind === "run" && !!e.command?.startsWith(MARK);

const VERBS: Record<string, [string, string]> = {
  list_projects: ["Looking at the projects", "Looked at the projects"],
  list_threads: ["Looking at the threads", "Looked at the threads"],
  open_project: ["Opening", "Opened"],
  start_thread: ["Starting", "Started"],
  read_thread: ["Reading", "Read"],
  wait_for_threads: ["Waiting for", "Waited for"],
  message_thread: ["Telling", "Told"],
  hand_over_thread: ["Handing over", "Handed over"],
  stop_thread: ["Stopping", "Stopped"],
};

export interface AppStep {
  tool: string;
  verb: string;
  /** What it was called with, by name. */
  given: Record<string, string>;
  /** The threads it is about, as named to the agent. */
  refs: { project: string; id: string }[];
  said: string;
}

/** The words a tool gave back; Claude Code wraps them in JSON. */
function words(output: string | undefined): string {
  const text = output ?? "";
  if (!text.startsWith("{")) return text;
  try {
    const { result } = JSON.parse(text) as { result?: unknown };
    return typeof result === "string" ? result : text;
  } catch {
    return text; // cut short: what is there still names the thread
  }
}

export function appStep(e: TaskEvent, result: TaskEvent | undefined): AppStep {
  const tool = e.command!.slice(MARK.length);
  const [doing, done] = VERBS[tool] ?? [tool, tool];
  const given: Record<string, string> = {};
  for (const line of (e.text ?? "").split("\n")) {
    const at = /^([a-z_]+): (.*)$/.exec(line);
    if (at && !(at[1] in given)) given[at[1]] = at[2];
  }
  const said = words(result?.output);
  // A read quotes whole conversations, which may name others.
  const from = tool === "start_thread" ? said : `${given.thread ?? ""} ${given.threads ?? ""}`;
  const refs = [...from.matchAll(REF)].map((m) => ({ project: m[1], id: m[2] }));
  const listed = tool.startsWith("list_") || tool === "open_project";
  return { tool, verb: result ? done : doing, given, said, refs: listed ? [] : tool === "start_thread" ? refs.slice(0, 1) : refs };
}

/** The open projects an agent may mean by a name: its whole name, or the last
 *  part. Two can share that, so it is the thread that settles which. */
export function projectsNamed(repos: RepoView[], name: string): RepoView[] {
  const last = (s: string) => s.toLowerCase().split("/").pop();
  return repos.filter((r) => !r.home && last(r.name) === last(name));
}

export function threadNamed(repos: RepoView[], data: Data, project: string, id: string): { repo: RepoView; task: Task } | null {
  for (const repo of projectsNamed(repos, project)) {
    const task = data[repo.path]?.notes?.tasks.find((t) => t.id.toLowerCase().endsWith(id));
    if (task) return { repo, task };
  }
  return null;
}

/** Threads named in an answer, as links the Markdown knows; code stays as it is. */
export const linkThreads = (text: string) =>
  text
    .split(/(```[\s\S]*?(?:```|$))/)
    .map((part) => (part.startsWith("```") ? part : part.replace(NAMED, (_, before: string, project: string, id: string) => `${before}[${project}#${id}](#thread-${encodeURIComponent(project)}-${id})`)))
    .join("");
const NAMED = /(^|[\s(*_])`?([\w./-]+)#([0-9a-z]{6})`?(?![\w/])/gm;
