import { addedName, wordsOnly } from "./pictureText.ts";
import type { Trials } from "./trials";
// What CodeNib's local service returns, as far as the window reads it.

export interface PageRef {
  id: string;
  title: string;
  children?: PageRef[];
  /** Repository docs about this page's code. */
  docs?: string[];
  /** The folder a folder page explains ("" for the top level). */
  folder?: string;
  /** A large file's own page: it sits beside that file. */
  file?: string;
}

/** A document the repository's people wrote: the Wiki's skeleton. */
export interface DocRef {
  id: string;
  title: string;
  path: string;
  /** "repository", or "github_wiki" for the GitHub Wiki's pages. */
  source?: string;
  /** The top-level page whose code it is mostly about, if one. */
  area?: string | null;
  pages?: string[];
  commit?: string;
}

/** Which areas of code the repository's own docs cover. */
export interface Coverage {
  areas: { id: string; title: string; docs: string[]; documented: boolean }[];
  undocumented_areas: string[];
  files: { cited: number; documented: number };
  undocumented_files: string[];
}

export interface Tree {
  repo: string;
  pages: PageRef[];
  docs?: DocRef[];
  coverage?: Coverage;
}

/** A reference in a doc that no longer holds: a missing file or member. */
export interface DocBreak {
  kind: "path" | "member" | "link";
  text: string;
  /** The file it names, for a missing path or member. */
  file?: string;
  reason: string;
  doc_line?: number;
  section?: string;
  /** A change request to fix it, and where to anchor it. */
  request: string;
  anchor: Anchor;
}

export interface DocHealth {
  checked: boolean;
  links: number;
  broken: DocBreak[];
  /** A design doc: what it names may not be built yet. */
  design?: boolean;
  /** In a design doc, code it names that does not exist yet. */
  planned?: DocBreak[];
  sections?: { id: string; title: string; links: number; broken: number; planned?: number }[];
}

export interface RepoInfo {
  id: string;
  name: string;
  repo: string;
  commit_short?: string;
  /** The commit the Wiki was built from. */
  base_commit?: string;
  description?: string;
  file_count?: number;
  /** What its code was written in when it was opened; none, and it holds
   *  documents only. */
  languages?: string[];
  capabilities?: { symbol_navigation?: boolean };
}

export interface Citation {
  file: string;
  start_line: number;
  end_line: number;
  node_name?: string;
  type?: string;
}

/** What a claim on a page rests on: E# is code, R# a recorded call. */
export interface EvidenceItem {
  id: string;
  file: string;
  start_line: number;
  end_line: number;
  symbol?: string;
}

export interface EvidenceRelation {
  id: string;
  source: string;
  target: string;
  anchors: string[];
}

export interface Page {
  id: string;
  title: string;
  markdown: string;
  citations?: Citation[];
  evidence?: { items?: EvidenceItem[]; relations?: EvidenceRelation[] };
  generation?: { mode?: string; model?: string | null; renderer?: string | null; reason?: string | null; source?: string };
  /** A repository doc: its links to code, and what no longer holds. */
  doc_health?: DocHealth;
  /** Written by an earlier CodeNib for this same code, shown while it is rewritten. */
  stale?: boolean;
  /** Read straight off the code while the writer works; also `stale`. */
  draft?: boolean;
  /** For a page written at an earlier commit: the cited files changed since. */
  changed_files?: string[];
  /** The commit an earlier version was written at. */
  written_at?: string;
}

export type AnnotationKind = "question" | "change" | "request" | "note" | "comment" | "answer" | "summary";

export interface Anchor {
  page?: string;
  section?: string;
  quote?: string;
  block?: string;
  suffix?: string;
  path?: string;
  start_line?: number;
  end_line?: number;
  /** The worktree or branch it was asked in; absent for the Wiki's checkout. */
  at?: string;
  /** For a comment on a line of a change: as it leaves the line, or one it removed. */
  side?: "new" | "old";
}

export interface Annotation {
  id: string;
  kind: AnnotationKind;
  text: string;
  author: string;
  status: string;
  on: Anchor;
  reply_to: string;
  task: string;
  created: string;
  updated: string;
}

/** Work an agent handed on to one of its own. */
export interface Subagent {
  /** The call that started it, which names its steps in the thread's log. */
  call: string;
  name: string;
  at: string;
  /** When it answered; absent while it works, or when its run was cut off. */
  ended?: string;
  failed?: boolean;
  /** The subagent that started it, if one did. */
  within?: string;
  /** Of a workflow: how many agents it started, and how many are done. */
  agents?: number;
  over?: number;
}

export interface Task {
  id: string;
  /** The name the person gave it, or a short one its agent gave it when its
   *  first words are too long for a list or the same as another thread's; ""
   *  or absent to go by its first input. */
  title?: string;
  /** The agent that ran it: "claude-code", "codex" or "antigravity". */
  agent?: string;
  /** The model it ran on ("opus"…); "" or absent for the agent's default. */
  model?: string;
  /** How hard it thinks, as the agent takes it; absent for its default. */
  effort?: string;
  /** "plan": it only plans, and edits once told to go ahead. */
  mode?: string;
  /** It was told to carry out its plan. */
  approved?: boolean;
  inputs: string[];
  kind: "question" | "change";
  status: "queued" | "running" | "needs_review" | "done" | "rejected" | "failed";
  created: string;
  /** When it began running ("" while queued). */
  started?: string;
  finished: string;
  error: string;
  results: string[];
  progress: string;
  diff?: {
    files?: ChangedFile[];
    stat?: string;
    /** Commits the agent made itself, because it was asked to; oldest first. */
    commits?: { commit: string; subject: string }[];
    /** Commits the agent pulled in, and the files that are as they left them. */
    pulled?: { commits: string[]; paths: string[] };
    /** Pages the change reaches; `builds` names the planned files of a design it wrote. */
    pages?: { id: string; title?: string; files?: string[]; builds?: string[]; doc?: boolean; sections?: string[] }[];
    /** The last follow-up changed something of its own, shown apart. */
    turn?: boolean;
    /** The commit that merged it into the person's branch, and that branch. */
    merged?: string;
    merged_into?: string;
    /** Hunks of it are in the files of the person already. */
    accepted?: string[];
  };
  /** The changes it had merged before the one it works on now, oldest first. */
  landed?: { commit: string; into?: string }[];
  /** A change task's own worktree, while it has one. */
  worktree?: string;
  /** Set while that worktree is put away because the thread was idle. */
  parked?: string;
  branch?: string;
  base?: string;
  /** The agent session the task continues in. */
  session?: string;
  /** The last step its agent knows, when another one worked after it; -1 else. */
  heard_to?: number;
  /** Set once the change was pushed and a pull request opened. */
  pull_request?: string;
  /** The subagents of its last run, in the order they were started. */
  subagents?: Subagent[];
  /** The change this one was forked from. */
  parent?: string;
  /** The thread on another machine this one was continued from. */
  away?: { machine?: string; id?: string; title?: string; words?: string };
  /** A fork on its way into its parent. */
  joining?: "" | "settling" | "waiting";
  /** How each of its turns ended: the last step, and the message a fork can
   *  start after. */
  turns?: { seq: number; message: string }[];
  /** The repository's tests, run in the worktree after the agent. */
  checks?: {
    command?: string;
    status?: "passed" | "failed" | "error" | "timeout" | "none";
    summary?: string;
    output?: string;
    seconds?: number;
  };
  /** What the person let it touch and had it pass. */
  limits?: Limits;
  /** Which of several versions of one card it is. `picked` once the person
   *  chose: true for the one taken, false for those put away, of which `was`
   *  keeps the status. */
  take?: { card?: string; n?: number; of?: number; picked?: boolean; was?: Task["status"] };
  /** Of a thread that reads the answers of a card's versions against each
   *  other: the card, and the versions it was given. */
  compares?: { card?: string; versions?: string[] };
  /** What the agent of a version said last, once it was asked more. */
  said?: string;
  /** How many seconds its agent worked and its checks ran, over all turns. */
  worked?: number;
  /** The versions it tried of code that has to be fast, each measured. */
  trials?: Trials | Record<string, never>;
  /** The permissions its agent waits for. */
  asking?: string[];
  /** Ids of the messages its agent heard while it worked. */
  heard?: string[];
}

/** A GitHub issue or pull request a ticket follows, with what is new. */
export interface ThreadTicket {
  id: number | string;
  title: string;
  /** The issue or pull request number. */
  thread: number | string;
  url: string;
  unread: number;
  updated: string;
  state?: string;
  kind?: string;
}

/** A reply or question the always-on agent drafted; nothing is sent
 *  until a maintainer sends it. */
export interface ThreadDraft {
  id: string;
  ticket: number | string;
  thread: number | string;
  url: string;
  /** "reply" can be sent; "question" is for the maintainers. */
  kind: string;
  text: string;
  created: string;
  status?: string;
  reason?: string;
  comment_url?: string;
}

/** Drafts still waiting for a maintainer: replies to send and questions to
 *  answer (not those sent or discarded). */
export function waitingDrafts(inbox: ThreadsInbox | undefined): ThreadDraft[] {
  return (inbox?.drafts ?? []).filter((d) => !d.status || d.status === "draft" || d.status === "question");
}

export interface ThreadsInbox {
  available: boolean;
  tickets: ThreadTicket[];
  drafts: ThreadDraft[];
}

/** What waits for the person in a repository's threads. */
export function threadNeeds(inbox: ThreadsInbox | undefined): number {
  if (!inbox?.available) return 0;
  return waitingDrafts(inbox).length + inbox.tickets.filter((t) => t.unread > 0).length;
}

/** One step of a task: what the agent read, edited, ran or said. */
export interface TaskEvent {
  seq: number;
  at: string;
  kind: "read" | "edit" | "run" | "text" | "result" | "error" | "you" | "given" | "wait" | "out" | "ask" | "asked" | "image" | "letter" | "sent" | "agent";
  /** A picture the agent looked at, by its name in the task's folder. */
  picture?: string;
  path?: string;
  command?: string;
  text?: string;
  /** Ties a command or an edit to the `out` step with what it came to. */
  call?: string;
  output?: string;
  diff?: string;
  exit?: number;
  /** Of a message between threads: the other one's id, and what it is called. */
  thread?: string;
  name?: string;
  /** Of a subagent's step: the `call` that started the subagent. */
  within?: string;
  /** Of a workflow's agent: the phase of the workflow it works in. */
  phase?: string;
  /** Wiki pages citing the file read or edited. */
  pages?: { id: string; title: string }[];
}

const AGENT_NAMES: Record<string, string> = { "claude-code": "Claude Code", codex: "Codex", antigravity: "Antigravity" };

/** An agent's name, such as "Claude Code", for its id. */
export function agentName(id: string | undefined | null): string {
  return AGENT_NAMES[id ?? ""] ?? "Claude Code";
}

export interface Agent {
  id: string;
  name: string;
  available: boolean;
  install?: string;
}

/** A better paragraph the agent proposed from a comment, waiting for review. */
export interface Revision {
  id: string;
  page: string;
  page_title: string;
  quote: string;
  comment: string;
  agent: string;
  original: string;
  replacement?: string;
  summary?: string;
  error?: string;
  status: "working" | "needs_review" | "applied" | "rejected" | "failed";
  created: number;
  finished?: number;
}

/** The agent is done writing and CodeNib runs the change's checks. The words
 *  are the ones `runner._checks` puts on the task meanwhile. */
export function isChecking(task: Task): boolean {
  return task.status === "running" && task.progress === "Running the tests";
}

/** One edit to one of the repository's own docs, proposed from a thread. */
export interface DocEdit {
  path: string;
  kind: "decision" | "gotcha" | "convention" | "dead-end";
  why: string;
  evidence: string;
  old: string;
  new: string;
  anchors: string[];
  creates?: boolean;
  /** Names and paths in the new text that this checkout does not have. */
  unverified?: string[];
  /** Other sessions on the same code where the agent saw the lesson come up
   *  again: the stronger case for writing it down. */
  recurs?: { key: string; agent: "claude-code" | "codex" | "transcript"; started: string; title: string }[];
  /** Unified diff of this edit (after the ones before it on the same file). */
  diff: string;
}

/** A finished work thread on the repository: a CodeNib task, or a Claude
 *  Code or Codex session. A proposal from source "docs" is no thread: it fixes
 *  one document whose references to code no longer hold. */
export interface DocThread {
  key: string;
  source: "codenib" | "claude-code" | "codex" | "docs";
  id: string;
  title: string;
  started: string;
  updated: string;
  requests: number;
  outcome?: string;
  /** "new" (not read), or the status of the proposal made from it. */
  state: "new" | DocUpdate["status"];
  proposal?: string | null;
}

/** What a thread taught, as edits to the repository's docs, for review. */
export interface DocUpdate {
  id: string;
  thread: Omit<DocThread, "state" | "proposal"> & { from_request?: number };
  agent: string;
  status: "working" | "needs_review" | "nothing" | "failed" | "applied" | "rejected";
  created: number;
  finished?: number;
  summary?: string;
  error?: string;
  edits: DocEdit[];
  dropped: (Omit<DocEdit, "old" | "new" | "diff"> & { reason: string })[];
  applied?: number[];
  written?: string[];
  /** A "docs" proposal: the references it fixes, and those its edits leave
   *  still pointing at nothing. */
  broken?: DocRef[];
  still_broken?: DocRef[];
  /** Lessons already written that this thread's reader was shown, and
   *  those the thread hit again anyway. */
  lessons_shown?: string[];
  hit_again?: string[];
  /** Each hit with the passage of the thread that shows it. */
  hits?: { id: string; evidence: string }[];
}

/** One edit a thread proposal wrote into the docs, and what came after:
 *  later threads read on its code, and those that hit it again. */
export interface LessonOutcome {
  id: string;
  proposal: string;
  index: number;
  path: string;
  kind: DocEdit["kind"];
  why: string;
  written: number;
  seen_before: number;
  threads: number;
  hit_again: { proposal: string; title: string; source: DocThread["source"]; ended: string; evidence: string }[];
  in_docs: boolean;
}

export interface DocRef {
  kind: DocBreak["kind"];
  text: string;
  reason: string;
  doc_line?: number;
  section?: string;
}

export interface DocUpdates {
  watching: boolean;
  since?: number;
  proposals: DocUpdate[];
  threads: DocThread[];
  lessons?: LessonOutcome[];
  /** Documents that point at code that moved or is gone, with no fix
   *  proposed for as they read now. A service of an older version sends none. */
  broken?: { path: string; title: string; references: number }[];
}

export function threadSource(source: DocThread["source"]): string {
  return source === "codenib"
    ? "CodeNib task"
    : source === "codex"
      ? "Codex"
      : source === "docs"
        ? "Doc check"
        : "Claude Code";
}

/** The local Wiki following the working tree: re-indexing after a change,
 *  then writing again the pages that cite the changed files. */
export interface FollowState {
  state: "current" | "updating" | "failed";
  error?: string;
  updated_at?: string;
  changed?: string[];
}

/** What a change may touch and has to pass; none, or no `only`, for any file. */
export interface Limits {
  only?: string[];
  command?: string;
  /** The files it touched besides `only`, as CodeNib last looked. */
  outside?: string[];
}

/** Who does a card, and how. */
export interface Maker {
  agent: string;
  model: string;
  effort: string;
  mode: string;
}

/** Work written down on the board and not started: no task yet. */
export interface Card extends Maker {
  id: string;
  text: string;
  limits: Limits;
  /** Who else does it, for the person to pick one; absent from an older CodeNib. */
  takes?: Maker[];
  /** Who compares the results once all are done; empty for nobody. */
  compare?: Partial<Maker>;
  created: string;
}

export interface NotesState {
  annotations: Annotation[];
  tasks: Task[];
  /** The board's cards, the first at the top; absent from an older CodeNib. */
  cards?: Card[];
  /** How many versions of a card can be made at most; absent from an older
   *  CodeNib, which makes one. */
  takes?: number;
  agents: Agent[];
  mode: string;
  worktree?: FollowState | null;
}

export interface Source {
  file: string;
  start_line: number;
  end_line: number;
  content: string;
}

/** A task as the person sees it: what it is waiting for. */
export type Need = "needs" | "working" | "done" | "failed";

/** The question or change a task is about: its first input, in the task's
 *  own order, so its title and its place come from the same annotation. */
export function taskInput(task: Task, annotations: Annotation[]): Annotation | undefined {
  for (const id of task.inputs) {
    const found = annotations.find((a) => a.id === id);
    if (found) return found;
  }
  return undefined;
}

/** The question a follow-up replies to, all the way up: the thread's root. */
export function threadRoot(a: Annotation, annotations: Annotation[]): Annotation {
  const seen = new Set<string>();
  let at = a;
  while (at.reply_to && !seen.has(at.id)) {
    seen.add(at.id);
    const up = annotations.find((b) => b.id === at.reply_to);
    if (!up) break;
    at = up;
  }
  return at;
}

/** It changed files, or made the commits it was asked for. */
function changedAnything(task: Task): boolean {
  return !!task.diff?.files?.length || !!task.diff?.commits?.length;
}

/** A plan-first change whose plan is written and waits for a go-ahead. */
export function planWaits(task: Task): boolean {
  return (
    task.kind === "change" &&
    task.mode === "plan" &&
    !task.approved &&
    task.status === "done" &&
    !!task.worktree &&
    !changedAnything(task)
  );
}

/** What *Carry out the plan* sends: a go-ahead the agent need not judge. */
export const GO_AHEAD = { text: "Go ahead: carry out the plan as you wrote it.", go: true };

/** What *Try again* sends: the task once more, in the same conversation. */
export const TRY_AGAIN = "Try again: do the task once more. Your earlier work is still here; keep what is right and put right what is not.";

/** Whether a version can be sent more words, as the service sees it: one
 *  handed to another agent has no session yet and still goes on, and one that
 *  is applied in part does not. */
export function goesOn(task: Task, annotations: Annotation[]): boolean {
  if (!hasEnded(task) || task.diff?.accepted?.length || !takesMessages(task, annotations)) return false;
  // Of one that came from no other machine, `away` is there and empty.
  return !!task.session || Object.keys(task.away ?? {}).length > 0 || (task.heard_to ?? -1) >= 0;
}

/** Whether the person left it to the agent to see if code must change. */
function wasRequest(task: Task, annotations: Annotation[]): boolean {
  return taskInput(task, annotations)?.kind === "request";
}

/** A task that ended with words, not a change to review. */
export function isAnswer(task: Task, annotations: Annotation[]): boolean {
  if (task.kind === "question") return true;
  return wasRequest(task, annotations) && task.mode !== "plan" && !changedAnything(task);
}

/** What the service records for an agent the person stopped. */
export const STOPPED = "stopped by you";

/** A change the person merged into the checkout it was asked in. Not one
 *  that went into the change it was forked from, one applied hunk by hunk,
 *  one with a pull request, or one asked on a branch. */
function wasMerged(task: Task, annotations: Annotation[]): boolean {
  if (task.status !== "done" || task.worktree || task.pull_request || !task.diff?.merged) return false;
  return !annotations.some((a) => task.inputs.includes(a.id) && a.on.at?.startsWith("branch:"));
}

/** Whether a message carries the task on, in its agent's own session: one
 *  with a worktree, or one whose worktree is made anew. That is a request
 *  that changed nothing (it was answered, or stopped before it touched a
 *  file), and a change the person merged, which starts another on their
 *  code as it is now. */
export function takesMessages(task: Task, annotations: Annotation[]): boolean {
  if (task.kind !== "change") return false;
  // The service says to bring it back first: no new task is made of it.
  if (task.take?.picked === false) return true;
  if (task.worktree) return true;
  // Handed to another agent since, it has no session yet and still goes on.
  if (wasMerged(task, annotations)) return !!task.session || (task.heard_to ?? -1) >= 0;
  if (task.status === "failed" && task.error === STOPPED)
    return (!!task.session || (task.heard_to ?? -1) >= 0) && annotations.filter((a) => task.inputs.includes(a.id)).every((a) => a.kind === "request");
  return task.status === "done" && isAnswer(task, annotations);
}

export function taskNeed(task: Task, annotations: Annotation[]): Need {
  if (task.asking?.length && task.status === "running") return "needs";
  if (task.status === "queued" || task.status === "running") return "working";
  if (task.status === "failed") return "failed";
  if (task.status === "needs_review") return "needs";
  if (planWaits(task)) return "needs";
  if (task.status === "done" && isAnswer(task, annotations)) {
    // A new answer waits for the person until they resolve the question.
    // Resolving marks the thread's first question only, so a follow-up's
    // answer is read once its thread is resolved too.
    const asked = annotations.filter((a) => task.inputs.includes(a.id));
    if (asked.some((a) => a.status === "answered" && threadRoot(a, annotations).status !== "resolved")) return "needs";
  }
  return "done";
}

export const hasEnded = (task: Task) => task.status !== "queued" && task.status !== "running";

/** One place in a list: a task, or all the versions of one card, of which
 *  `task` is the first. */
export interface Lane {
  task: Task;
  /** In the order of the card; empty for a task on its own. */
  versions: Task[];
  /** The thread that compares them, if there is one. */
  compare?: Task;
}

/** Every version of the card this one belongs to, itself included. */
export function versionsOf(tasks: Task[], card: string | undefined): Task[] {
  if (!card) return [];
  return tasks.filter((t) => t.take?.card === card).sort((a, b) => (a.take?.n ?? 0) - (b.take?.n ?? 0));
}

/** The latest thread that compares the versions of a card. */
export function comparisonOf(tasks: Task[], card: string | undefined): Task | undefined {
  if (!card) return undefined;
  return tasks.filter((t) => t.compares?.card === card && t.status !== "rejected").sort((a, b) => b.id.localeCompare(a.id))[0];
}

/** The tasks as places in a list. What compares a card's versions is part of
 *  that card while it has any. Versions share one until the person takes
 *  one: from then on that one is a thread like any other, and so is one that
 *  was brought back; those put away are found from it. */
export function lanesOf(tasks: Task[]): Lane[] {
  const seen = new Set<string>();
  return tasks.flatMap((task): Lane[] => {
    const of = task.compares?.card;
    if (of && tasks.some((t) => t.take?.card === of)) return [];
    const card = task.take?.card;
    if (!card) return [{ task, versions: [] }];
    if (seen.has(card)) return [];
    seen.add(card);
    const all = versionsOf(tasks, card);
    const open = all.filter((t) => t.status !== "rejected");
    if (open.length > 1 && !open.some((t) => t.take?.picked)) return [{ task: open[0], versions: open, compare: comparisonOf(tasks, card) }];
    return (open.length ? open : all.slice(0, 1)).map((t) => ({ task: t, versions: [] }));
  });
}

export function laneNeed({ task, versions, compare }: Lane, annotations: Annotation[]): Need {
  if (!versions.length) return taskNeed(task, annotations);
  const all = compare ? [...versions, compare] : versions;
  if (all.some((v) => v.status === "running" && v.asking?.length)) return "needs";
  if (!all.every(hasEnded)) return "working";
  // A comparison that failed takes nothing from the versions.
  const needs = all.map((v) => taskNeed(v, annotations)).filter((n, i) => i < versions.length || n === "needs");
  // Nor does a version that failed, once the person is done with the others.
  return needs.includes("needs") ? "needs" : needs.includes("done") ? "done" : "failed";
}

/** All tasks of one place in a list. */
export const tasksIn = ({ task, versions, compare }: Lane): Task[] => [...(versions.length ? versions : [task]), ...(compare ? [compare] : [])];

/** How many of them wait for the person, without those that are `away`. */
export function needing(notes: Pick<NotesState, "tasks" | "annotations"> | null | undefined, away: (ids: string[]) => boolean = () => false): number {
  return notes ? lanesOf(notes.tasks).filter((l) => laneNeed(l, notes.annotations) === "needs" && !away(tasksIn(l).map((t) => t.id))).length : 0;
}

/** A task's name: the one the person gave it, else its own words. */
export function taskTitle(task: Task, annotations: Annotation[]): string {
  return task.title || taskWords(task, annotations);
}

/** The words a task is about: its first input's text. */
export function taskWords(task: Task, annotations: Annotation[]): string {
  const first = taskInput(task, annotations);
  // One from another machine is named by what it is for here.
  const said = task.away?.words || (first?.text ?? (task.kind === "change" ? "A change" : "A question"));
  // A goal is named by what it asks for, a picture by the words with it.
  const text = wordsOnly(said).replace(/^\/goal\s+(?=\S)/, "") || addedName(said);
  return text.length > 90 ? `${text.slice(0, 88)}…` : text;
}

/** A thread (a question or a change) as the sidebar lists it. Saved with a
 *  repository's snapshot, so its threads show at launch, as last seen,
 *  before its service is up. */
export interface RecentThread {
  id: string;
  kind: Task["kind"];
  title: string;
  need: Need;
  /** When it began, or was asked. */
  at: string;
  /** The thread it was forked from: listed under it, as a subthread. */
  parent?: string;
  /** The one on another machine it was continued from. */
  from?: { machine: string; id: string };
  /** Several versions of one card, listed as one until the person picks: the
   *  card, the ids of its versions, and how many have ended. */
  versions?: { card: string; ids: string[]; ended: number; compare?: string };
}

/** The ids of the threads a row stands for. */
export const idsOf = (t: Pick<RecentThread, "id" | "versions">): string[] => t.versions?.ids ?? [t.id];

const NEED_ORDER: Record<Need, number> = { working: 0, needs: 1, failed: 2, done: 3 };

/** A repository's threads the way an agent workspace lists them: working
 *  and waiting for you first, then the latest. Versions of one card are one
 *  thread, unless `each` is asked for. */
export function recentThreads(notes: Pick<NotesState, "tasks" | "annotations">, each = false): RecentThread[] {
  // What compares versions that were all put away is theirs all the same.
  const open = notes.tasks.filter((t) => t.status !== "rejected");
  const lanes: Lane[] = each ? open.map((task) => ({ task, versions: [] })) : lanesOf(notes.tasks).filter((l) => l.task.status !== "rejected");
  // A fork of a version stands under the row that version is in.
  const rowOf = new Map(lanes.flatMap((l) => l.versions.map((v) => [v.id, l.task.id] as const)));
  return lanes
    .map(({ task: t, versions, compare }) => ({
      thread: {
        id: t.id,
        kind: t.kind,
        title: taskTitle(t, notes.annotations) + (each && t.take?.of ? ` · version ${t.take.n}` : ""),
        need: laneNeed({ task: t, versions, compare }, notes.annotations),
        at: t.started || t.created,
        ...(t.parent ? { parent: rowOf.get(t.parent) ?? t.parent } : {}),
        ...(versions.length
          ? { versions: { card: t.take!.card!, ids: versions.map((v) => v.id), ended: versions.filter(hasEnded).length, ...(compare && { compare: compare.id }) } }
          : {}),
        ...(t.away?.machine && t.away.id ? { from: { machine: t.away.machine, id: t.away.id } } : {}),
      },
      created: t.created,
    }))
    .sort((a, b) => NEED_ORDER[a.thread.need] - NEED_ORDER[b.thread.need] || b.created.localeCompare(a.created))
    .map((x) => x.thread);
}

/** One list of several, each in the order above: a thread takes its place by
 *  what it needs, then by when it was made, which its id says. */
export function mergeThreads<T extends RecentThread>(lists: T[][], made: (t: T) => string): T[] {
  if (lists.length < 2) return lists[0] ?? [];
  return lists.flat().sort((a, b) => NEED_ORDER[a.need] - NEED_ORDER[b.need] || made(b).localeCompare(made(a)));
}

/** What happened in a repository's threads in the last days, as a sentence:
 *  "3 threads started: 2 finished, 1 failed". Empty when nothing did. */
export function latelySays(notes: Pick<NotesState, "tasks" | "annotations">, now: number, days = 7): string {
  const since = now - days * 86_400_000;
  const threads = recentThreads({ ...notes, tasks: notes.tasks.filter((t) => Date.parse(t.created) >= since) });
  if (!threads.length) return "";
  const n = (need: Need) => threads.filter((t) => t.need === need).length;
  const parts = [
    n("done") && `${n("done")} finished`,
    n("needs") && `${n("needs")} waiting for you`,
    n("working") && `${n("working")} at work`,
    n("failed") && `${n("failed")} failed`,
  ].filter(Boolean);
  return `${threads.length} ${threads.length === 1 ? "thread" : "threads"} started: ${parts.join(", ")}`;
}

/** Where a thread stood in the list when it was opened: how it stood then, and
 *  the threads listed after it. */
export interface HeldPlace {
  id: string;
  need: Need;
  after: string[];
}

export function placeOf(threads: RecentThread[], id: string): HeldPlace | null {
  const at = threads.findIndex((t) => t.id === id);
  return at < 0 ? null : { id, need: threads[at].need, after: threads.slice(at + 1).map((t) => t.id) };
}

/** The same list, with the thread opened kept where it stood: reading an
 *  answer settles it, and must not move its row from under the pointer. One
 *  that starts working still goes to the top, as any does. */
export function holdPlace<T extends RecentThread>(threads: T[], held: HeldPlace | null): T[] {
  const thread = threads.find((t) => t.id === held?.id);
  if (!held || !thread || NEED_ORDER[thread.need] <= NEED_ORDER[held.need]) return threads;
  const rest = threads.filter((t) => t !== thread);
  const to = rest.findIndex((t) => held.after.includes(t.id) && NEED_ORDER[t.need] >= NEED_ORDER[held.need]);
  return to < 0 ? threads : [...rest.slice(0, to), thread, ...rest.slice(to)];
}

/** One of the repository's own documents, which this app opens as a page.
 *  The pages CodeNib writes (Overview, Architecture, a folder's) belong to
 *  the online Wiki: the service still names them, and nothing here shows
 *  them. */
export function isDocPage(id: string | null | undefined): boolean {
  return !!id?.startsWith("doc--");
}

/** Where a task's thread is shown: on a document, or, for one asked from a
 *  file's code, on that file in Files; nowhere for one about the repository,
 *  or asked on a page this app no longer has. */
export type TaskPlace =
  | { kind: "none" }
  | { kind: "page"; page: string }
  | { kind: "file"; file: string; line?: number; end?: number; at?: string };

/** A file and the lines of it that are meant: "shop/pricing.py:9-11". */
export const linesIn = (path: string, from?: number | null, to?: number | null) =>
  `${path}${from ? `:${from}${to && to !== from ? `-${to}` : ""}` : ""}`;

export function taskPlace(task: Task, annotations: Annotation[]): TaskPlace {
  const on = taskInput(task, annotations)?.on;
  if (!on?.page && on?.path) return { kind: "file", file: on.path, line: on.start_line, end: on.end_line, at: on.at };
  return on?.page && isDocPage(on.page) ? { kind: "page", page: on.page } : { kind: "none" };
}

/** The threads asked from one file's code, as Files shows them: those of
 *  the worktree or branch it is read from. */
export function fileThreadRoots(annotations: Annotation[], file: string, at = ""): Annotation[] {
  return annotations.filter(
    (a) =>
      !a.reply_to &&
      !a.on.page &&
      a.on.path === file &&
      (a.on.at ?? "") === at &&
      ["question", "change", "request", "note"].includes(a.kind) &&
      a.status !== "resolved",
  );
}

export function flattenPages(pages: PageRef[], depth = 0): (PageRef & { depth: number })[] {
  return pages.flatMap((p) => [{ ...p, depth }, ...flattenPages(p.children ?? [], depth + 1)]);
}

/** "3 min", "2 h", "Yesterday": how long ago, for task rows. */
export function ago(iso: string): string {
  const then = Date.parse(iso);
  if (!Number.isFinite(then)) return "";
  const minutes = Math.max(0, Math.round((Date.now() - then) / 60000));
  if (minutes < 1) return "now";
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} h`;
  const days = Math.round(hours / 24);
  return days === 1 ? "Yesterday" : `${days} days`;
}

/** What a merge says: where it went, and the documents that link to the code
 *  it changed, which may now say something wrong. */
export function mergedNote(task: Task | undefined, branch: string | null | undefined): string {
  const into = `Merged into ${branch ?? "the Wiki source"}`;
  const pages = (task?.diff?.pages ?? []).filter((p) => isDocPage(p.id)).map((p) => p.title || p.id);
  if (!pages.length) return into;
  const named = pages.length > 3 ? `${pages.slice(0, 3).join(", ")} and ${pages.length - 3} more` : pages.join(", ");
  return `${into}. These docs may now be out of date: ${named}.`;
}

/** One exchange of a past agent session that names the code in question. */
export interface MemoryExcerpt {
  role: "user" | "assistant";
  text: string;
  turn: number;
}

/** A past agent session from repository memory. */
export interface MemorySession {
  key: string;
  id: string;
  started: string;
  /** "Claude Code", or "Transcript" for a transcript added by hand. */
  agent: string;
  /** Its first request, on one line. */
  title: string;
  /** The agent's last words in it. */
  outcome: string;
  turns: number;
  /** The checkout it ran in, when it is one of the repository's worktrees. */
  checkout: string | null;
  /** It ran in the Wiki source itself. */
  in_source: boolean;
  files: string[];
  excerpts?: MemoryExcerpt[];
  /** Of the files a checkout changed, those the session named. */
  touched?: string[];
}

/** Lines a commit wrote in a function that later commits rewrote. */
export interface MemoryRewrite {
  symbol: string;
  kept: number;
  added: number;
  by: { sha: string; subject: string }[];
}

export interface MemoryCommit {
  key: string;
  sha: string;
  date: string;
  author: string;
  subject: string;
  body: string;
  /** Functions and types it wrote lines in. */
  wrote: string[];
  rewritten: MemoryRewrite[];
}

/** What repository memory holds about a file or a checkout. */
export interface MemoryAnswer {
  status: "ready" | "building" | "failed" | "off";
  refreshing: boolean;
  error: string;
  built?: string;
  sessions?: MemorySession[];
  more_sessions?: number;
  commits?: MemoryCommit[];
  more_commits?: number;
  /** How many recent commits the index covers. */
  window?: number | null;
  /** The checkout is one of the repository's worktrees on this machine. */
  known?: boolean;
}

/** One session whole, or one commit. */
export type MemoryRecord =
  | ({ kind: "session"; conversation: { role: "user" | "assistant"; text: string }[] } & MemorySession)
  | ({ kind: "commit"; files: string[] } & MemoryCommit);

/** A file a task changed, with how many lines. */
export interface ChangedFile {
  path: string;
  added: number;
  deleted: number;
}

const NONE: string[] = [];
const paths = new WeakMap<ChangedFile[], string[]>();

/** The paths a task changed; the same list for the same task as read. */
export function changedPaths(task: Task | null | undefined): string[] {
  const files = task?.diff?.files;
  if (!files) return NONE;
  const known = paths.get(files);
  if (known) return known;
  const found = files.map((f) => f.path);
  paths.set(files, found);
  return found;
}
