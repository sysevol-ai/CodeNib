// A change task's pane, inside the worktree it runs in. It is not a terminal:
// it shows what the agent read, edited and ran, on which Wiki pages, lets the
// person send a follow-up in the same session, and ends the task the way the
// Inbox does: review, merge, a pull request, or discard. Every session ends
// as something to review, never as scrollback.

import {
  AlertTriangle,
  BookOpen,
  Check,
  ChevronRight,
  CircleCheck,
  FileText,
  GitFork,
  GitMerge,
  GitPullRequest,
  MessageSquare,
  Paperclip,
  PencilLine,
  Square,
  TerminalSquare,
  Trash2,
  UserRound,
  Users,
  X,
  Quote,
} from "lucide-react";
import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { backend, message } from "@/lib/backend";
import {
  agentName,
  ago,
  isAnswer,
  isDocPage,
  ledTasks,
  mergedNote,
  GO_AHEAD,
  planWaits,
  taskInput,
  taskNeed,
  taskPlace,
  taskTitle,
  threadRoot,
  type Task,
  type TaskEvent,
} from "@/lib/model";
import { splitAbout } from "@/lib/agent";
import { checkoutOf, mergeTarget, placeName } from "@/lib/places";
import { repoPath, useStore } from "@/lib/store";

/** A command run in the change's worktree from the reply box. */
interface Run {
  command: string;
  exit: number | null;
  output: string;
  truncated: boolean;
  timed_out: boolean;
  seconds: number;
}

/** How much of a command's output goes with the next message. */
const RUN_QUOTE_LINES = 40;
import { cn } from "@/lib/utils";
import { Markdown } from "./markdown";
import { wasReviewed } from "@/lib/reviewed";
import { HunkDiff, type DiffLine, type Hunk } from "./ReviewView";
import { StatusMark } from "./StatusMark";
import { FileBeside, addedLines } from "./TaskFile";
import { modelLabel } from "@/lib/taskModel";

/** "12 h ago", "just now", "yesterday". */
function since(iso: string): string {
  const a = ago(iso);
  return a === "now" ? "just now" : a === "Yesterday" ? "yesterday" : a ? `${a} ago` : "";
}

const ICONS: Record<TaskEvent["kind"], React.ReactNode> = {
  read: <BookOpen />,
  edit: <PencilLine />,
  run: <TerminalSquare />,
  text: <MessageSquare />,
  result: <CircleCheck />,
  error: <AlertTriangle />,
  given: <Paperclip />,
  you: <UserRound />,
  task: <Users />,
  lead: <Users />,
};

const VERBS: Record<TaskEvent["kind"], string> = {
  read: "Read",
  edit: "Edited",
  run: "Ran",
  text: "Said",
  result: "Finished",
  error: "Failed",
  given: "Sent along",
  you: "You",
  task: "",
  lead: "Lead agent",
};

/** Pages of steps read back to back before the list waits for its timer: a
 *  long finished task arrives whole at once, not a page per tick. */
const CATCH_UP = 40;

interface EventsPage {
  events: TaskEvent[];
  done: boolean;
  /** The `after` to ask with next (newer CodeNib). */
  next?: number;
  /** The page stopped short; ask again at once (newer CodeNib). */
  more?: boolean;
}

/** A task's steps, polled while it runs: what the agent read, edited, ran. */
export function useTaskEvents(repo: string, taskId: string | undefined) {
  const { data, call } = useStore();
  const d = data[repo];
  const task = taskId ? d?.notes?.tasks.find((t) => t.id.toUpperCase() === taskId.toUpperCase()) : undefined;
  const base = task ? repoPath(d, `/tasks/${task.id}`) : null;
  const running = task?.status === "queued" || task?.status === "running";
  const [events, setEvents] = useState<TaskEvent[]>([]);
  const [missing, setMissing] = useState(false);
  const last = useRef(0);
  const polling = useRef(false);
  const generation = useRef(0);

  const poll = useCallback(async () => {
    // One request at a time: over SSH a reply can take longer than the
    // timer, and two polls from the same cursor showed steps twice.
    if (!base || polling.current) return;
    polling.current = true;
    const mine = generation.current;
    try {
      for (let page = 0; page < CATCH_UP; page++) {
        const r = await call<EventsPage>(repo, "GET", `${base}/events?after=${last.current}`);
        if (generation.current !== mine) return; // another task is shown now
        const fresh = r.events.filter((e) => e.seq > last.current);
        const tail = r.events.length ? r.events[r.events.length - 1].seq : last.current;
        last.current = Math.max(last.current, r.next ?? tail);
        if (fresh.length) setEvents((all) => [...all, ...fresh]);
        setMissing(false);
        // An older CodeNib sends no `more`; a full page meant there was.
        if (!(r.more ?? r.events.length >= 500)) break;
      }
    } catch (e) {
      // An older CodeNib keeps no events; anything else is a lost
      // connection, which the next tick retries from the same step.
      if (generation.current === mine && /HTTP 404/.test(message(e))) setMissing(true);
    } finally {
      if (generation.current === mine) polling.current = false;
    }
  }, [base, call, repo]);

  useEffect(() => {
    // Before the poll effect below, so a new task starts from its first step.
    generation.current += 1;
    polling.current = false;
    last.current = 0;
    setEvents([]);
    setMissing(false);
  }, [repo, taskId]);

  useEffect(() => {
    void poll();
    const timer = window.setInterval(() => void poll(), running ? 1500 : 10000);
    return () => window.clearInterval(timer);
  }, [poll, running]);

  // A lead's steps name its tasks by id; the person knows them by title.
  const notes = d?.notes;
  const named = useMemo(() => {
    const tasks = notes?.tasks ?? [];
    return events.map((e) =>
      e.kind === "task" && e.text
        ? {
            ...e,
            text: e.text.replace(/\b[0-9A-HJKMNP-TV-Z]{26}\b/g, (id) => {
              const t = tasks.find((x) => x.id === id);
              return t ? `“${taskTitle(t, notes?.annotations ?? [])}”` : "a task";
            }),
          }
        : e,
    );
  }, [events, notes]);

  return { task, events: named, missing, running };
}

/** The steps as a list; a page chip opens the page it touched. */
const TOOL_KINDS = new Set<TaskEvent["kind"]>(["read", "edit", "run"]);

type StepItem = { group: TaskEvent[] } | { one: TaskEvent };

/** Consecutive reads, edits and runs make one group; what the agent or the
 *  person says stands on its own, the way Claude Code shows a turn. */
export function groupSteps(events: TaskEvent[]): StepItem[] {
  const items: StepItem[] = [];
  for (const e of events) {
    const last = items[items.length - 1];
    if (TOOL_KINDS.has(e.kind)) {
      if (last && "group" in last) last.group.push(e);
      else items.push({ group: [e] });
    } else {
      items.push({ one: e });
    }
  }
  return items;
}

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** "Read 4 files, edited 2, ran 1 command". */
export function summarizeSteps(group: TaskEvent[]): string {
  const files = (kind: TaskEvent["kind"]) =>
    new Set(group.filter((e) => e.kind === kind).map((e) => e.path ?? e.text ?? "")).size;
  const read = files("read");
  const edited = files("edit");
  const ran = group.filter((e) => e.kind === "run").length;
  const parts: string[] = [];
  if (read) parts.push(`read ${plural(read, "file", "files")}`);
  if (edited) parts.push(`edited ${parts.length ? edited : plural(edited, "file", "files")}`);
  if (ran) parts.push(`ran ${plural(ran, "command", "commands")}`);
  const said = parts.join(", ");
  return said ? said[0].toUpperCase() + said.slice(1) : "Worked";
}

const LIVE: Partial<Record<TaskEvent["kind"], string>> = { read: "Reading", edit: "Editing", run: "Running" };

function stepTarget(e: TaskEvent): string {
  return e.path ?? e.command ?? e.text ?? "";
}

function StepRow({ e, onPage }: { e: TaskEvent; onPage: (page: string) => void }) {
  const docs = (e.pages ?? []).filter((p) => isDocPage(p.id));
  return (
    <li className="tp-event" data-kind={e.kind}>
      <span className="tp-icon" aria-hidden="true">
        {ICONS[e.kind] ?? <MessageSquare />}
      </span>
      <span className="tp-what">
        {VERBS[e.kind] !== "" && <span className="tp-verb">{VERBS[e.kind] ?? e.kind}</span>}{" "}
        {e.path && <span className="mono">{e.path}</span>}
        {e.command && <span className="mono">{e.command}</span>}
        {e.text && !e.path && !e.command && <span className="tp-text">{e.text}</span>}
        {docs.length > 0 && (
          <span className="tp-pages">
            {docs.slice(0, 3).map((p) => (
              <button key={p.id} type="button" className="cb-chip" onClick={() => onPage(p.id)}>
                {p.title}
              </button>
            ))}
          </span>
        )}
      </span>
    </li>
  );
}

function StepGroup({
  group,
  live,
  onPage,
}: {
  group: TaskEvent[];
  live: boolean;
  onPage: (page: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const current = group[group.length - 1];
  return (
    <li className="tp-group" data-open={open ? "yes" : "no"}>
      <button type="button" className="tp-group-head" onClick={() => setOpen((o) => !o)} aria-expanded={open}>
        <span className="tp-group-what">{summarizeSteps(group)}</span>
        {live && current && (
          <span className="tp-group-live">
            {LIVE[current.kind] ?? "Working on"} <span className="mono">{stepTarget(current)}</span>
          </span>
        )}
        <ChevronRight className="tp-group-chev" aria-hidden="true" />
      </button>
      {open && (
        <ol className="tp-group-steps">
          {group.map((e) => (
            <StepRow key={e.seq} e={e} onPage={onPage} />
          ))}
        </ol>
      )}
    </li>
  );
}

/** What the agent said, in full: a log is read top to bottom, as in a
 *  terminal session, so nothing is folded behind "Show all". */
function StepSay({ e }: { e: TaskEvent }) {
  const { about, words: text } = splitAbout((e.text ?? "").trim());
  return (
    <li className="tp-say" data-kind={e.kind}>
      {e.kind === "you" && <span className="tp-say-who">You</span>}
      {e.kind === "lead" && <span className="tp-say-who">Lead agent</span>}
      {about && <span className="ag-about mono">{about}</span>}
      {e.kind === "error" && <span className="tp-say-who">Failed</span>}
      {e.kind === "result" && <span className="tp-say-who">Done</span>}
      {e.kind === "text" || e.kind === "result" ? (
        <div className="tp-say-text note-md">
          <Markdown text={text} />
        </div>
      ) : (
        <p className="tp-say-text">{text}</p>
      )}
    </li>
  );
}

export function StepList({
  events,
  missing,
  running,
  onPage,
  className,
  waiting,
  since,
  lead,
}: {
  events: TaskEvent[];
  missing: boolean;
  running: boolean;
  onPage: (page: string) => void;
  className?: string;
  /** What to say before the first step, such as "Claude Code is reading the request". */
  waiting?: string;
  /** When the task started, to count the wait. */
  since?: string;
  /** What stands before the first step. */
  lead?: React.ReactNode;
}) {
  const listRef = useRef<HTMLOListElement>(null);
  const stick = useRef(true);
  useEffect(() => {
    // Follow new steps unless the person scrolled up to read.
    if (stick.current) listRef.current?.scrollTo({ top: listRef.current.scrollHeight });
  }, [events.length]);
  if (missing && events.length === 0) {
    return <p className="tp-empty">This CodeNib keeps no step-by-step record for tasks.</p>;
  }
  const items = groupSteps(events);
  // What was sent along with the request is not yet a step of the agent's.
  const started = events.some((e) => e.kind !== "given");
  return (
    <ol
      className={cn("tp-events", className)}
      ref={listRef}
      onScroll={(ev) => {
        const el = ev.currentTarget;
        stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 24;
      }}
    >
      {lead}
      {items.map((item, i) =>
        "group" in item ? (
          <StepGroup
            key={item.group[0].seq}
            group={item.group}
            live={running && i === items.length - 1}
            onPage={onPage}
          />
        ) : ["text", "you", "lead", "error", "result"].includes(item.one.kind) ? (
          <StepSay key={item.one.seq} e={item.one} />
        ) : (
          <StepRow key={item.one.seq} e={item.one} onPage={onPage} />
        ),
      )}
      {!started && (
        <li className="tp-empty">
          {running ? (
            <>
              {waiting ?? "The agent is reading the request"}
              {since && (
                <>
                  {" · "}
                  <Elapsed since={since} />
                </>
              )}
              <span className="tp-empty-note">Its first step shows here when it opens a file or runs a command.</span>
            </>
          ) : (
            "No steps recorded."
          )}
        </li>
      )}
      {running && started && !("group" in items[items.length - 1]) && (
        <li className="tp-thinking">Working…</li>
      )}
    </ol>
  );
}

/** How many of a lead agent's tasks work or wait; they go on when it stops. */
export const tasksAtWork = (task: Task, notes: Parameters<typeof ledTasks>[1]) =>
  ledTasks(task, notes).filter((t) => t.status === "queued" || t.status === "running").length;

/** The tasks a lead agent started, each with where it stands. */
export function LedTasks({ repo, task, onOpen }: { repo: string; task: Task; onOpen: (id: string) => void }) {
  const { data, call, refreshNotes } = useStore();
  const [stopping, setStopping] = useState(false);
  const notes = data[repo]?.notes;
  const tasks = ledTasks(task, notes);
  if (!tasks.length) return null;
  const leading = task.status === "queued" || task.status === "running";
  const atWork = tasksAtWork(task, notes);
  const stopAll = () => {
    const path = repoPath(data[repo], `/tasks/${task.id}/stop?everything=true`);
    if (!path) return;
    setStopping(true);
    void call(repo, "POST", path)
      .then(() => refreshNotes(repo))
      .catch((e) => toast.error(message(e)))
      .finally(() => setStopping(false));
  };
  const merged = tasks.filter((t) => t.diff?.merged_into).length;
  const cost = [task, ...tasks].reduce((sum, t) => sum + (t.usage?.cost_usd ?? 0), 0);
  const stands = (t: Task) =>
    t.diff?.merged_into
      ? "merged"
      : t.status === "needs_review"
        ? t.error === "stopped by you"
          ? "stopped"
          : t.led
            ? "to be merged"
            : "not merged"
        : t.status === "done"
          ? "answered"
          : t.status === "queued"
            ? "waiting"
            : t.error === "stopped by you"
              ? "stopped"
              : t.status;
  return (
    <section className="tv-files tv-led" aria-label="Its tasks">
      <h3>
        Its tasks
        <span className="tv-led-sum" title={cost ? "Merged tasks, and what all the agents cost so far as they report it" : undefined}>
          {merged} of {tasks.length} merged{cost ? ` · $${cost.toFixed(2)}` : ""}
        </span>
        {atWork > 0 && (
          <button
            type="button"
            className="tv-led-stop"
            disabled={stopping}
            onClick={stopAll}
            title={`Stop ${leading ? "the lead agent and " : ""}its ${plural(atWork, "task", "tasks")} still at work. What they changed so far stays.`}
          >
            <Square />
            Stop all
          </button>
        )}
      </h3>
      <ul>
        {tasks.map((t) => (
          <li key={t.id}>
            <button type="button" className="tv-file" onClick={() => onOpen(t.id)} title={t.progress || t.error || undefined}>
              <StatusMark status={taskNeed(t, notes?.annotations ?? [])} />
              <span className="tv-led-name">{taskTitle(t, notes?.annotations ?? [])}</span>
              <span className="tv-count">{stands(t)}</span>
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** How long the agent has been at it, as a terminal session shows. */
function Elapsed({ since }: { since?: string }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  const start = since ? Date.parse(since) : NaN;
  if (Number.isNaN(start)) return null;
  const s = Math.max(0, Math.round((now - start) / 1000));
  return <span className="mono tp-clock">{`${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`}</span>;
}

/** The repository's tests as CodeNib ran them after the agent. */
export function Checks({ checks }: { checks: NonNullable<Task["checks"]> }) {
  const [open, setOpen] = useState(false);
  if (!checks.status || checks.status === "none") return null;
  const ok = checks.status === "passed";
  return (
    <div className={cn("tp-checks", ok ? "is-ok" : "is-bad")}>
      <button type="button" className="tp-checks-head" onClick={() => setOpen((o) => !o)} aria-expanded={open}>
        {ok ? <CircleCheck /> : <AlertTriangle />}
        <span>
          {checks.command ? <span className="mono">{checks.command}</span> : "Tests"}: {checks.summary || checks.status}
        </span>
        {checks.output && <ChevronRight className="tp-group-chev" aria-hidden="true" />}
      </button>
      {open && checks.output && <pre className="tp-checks-out">{checks.output}</pre>}
    </div>
  );
}

type DiffHunk = Hunk;

/** The files a task changed so far, from its worktree's diff. */
function useChangedFiles(repo: string, base: string | null, running: boolean, turn = false) {
  const { call } = useStore();
  const [files, setFiles] = useState<{ path: string; added: number; deleted: number }[] | null>(null);
  const [hunks, setHunks] = useState<DiffHunk[]>([]);
  useEffect(() => {
    if (!base) return;
    let alive = true;
    const load = () =>
      call<{ hunks: DiffHunk[] }>(repo, "GET", `${base}/diff${turn ? "?turn=1" : ""}`)
        .then((r) => {
          if (!alive) return;
          const by = new Map<string, { path: string; added: number; deleted: number }>();
          for (const h of r.hunks ?? []) {
            const f = by.get(h.path) ?? { path: h.path, added: 0, deleted: 0 };
            f.added += h.added;
            f.deleted += h.deleted;
            by.set(h.path, f);
          }
          setFiles([...by.values()]);
          setHunks(r.hunks ?? []);
        })
        .catch(() => alive && setFiles((was) => was ?? []));
    void load();
    if (!running) return () => void (alive = false);
    const timer = window.setInterval(load, 5000);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, [repo, base, running, turn, call]);
  return { files, hunks };
}

/** One line for a task on the page it was started from: what it is doing
 *  now, and the way into its own view. The steps themselves are shown only
 *  there and in the Inbox, so no other page carries them. */
export function TaskLine({ repo, taskId }: { repo: string; taskId: string }) {
  const { data, go } = useStore();
  const annotations = data[repo]?.notes?.annotations ?? [];
  const task = data[repo]?.notes?.tasks.find((t) => t.id === taskId);
  if (!task) return null;
  const need = taskNeed(task, annotations);
  const running = task.status === "running";
  return (
    <button type="button" className="task-line" onClick={() => go({ kind: "task", repo, task: task.id })}>
      <StatusMark status={need} />
      <span className="tl-title">{taskTitle(task, annotations)}</span>
      <span className="tl-sub">
        {running
          ? task.progress || `${agentName(task.agent)} is working`
          : need === "needs"
            ? isAnswer(task, annotations)
              ? `New answer from ${agentName(task.agent)}`
              : "Waiting for your review"
            : `${agentName(task.agent)} · ${task.status.replace("_", " ")}`}
        {running && (
          <>
            {" · "}
            <Elapsed since={task.started} />
          </>
        )}
      </span>
      <span className="tl-open">Open</span>
    </button>
  );
}

/** Unsent follow-ups, by task: leaving a task to read a file or a page, and
 *  coming back, keeps the words typed and quoted so far. */
const drafts = new Map<string, { text: string; quote: string }>();

/** A task as its own screen, as an agent IDE shows a session: the steps the
 *  agent took fill the left, with the follow-up box and Stop beneath them;
 *  the files it changed so far and the ways to end the task sit on the right. */
export function TaskView({ repo, taskId }: { repo: string; taskId: string }) {
  const { data, call, go, refreshNotes, refreshCheckouts, checkouts, setNewTask } = useStore();
  const d = data[repo];
  const annotations = d?.notes?.annotations ?? [];
  const { task, events, missing, running } = useTaskEvents(repo, taskId);
  const parentTask = task?.parent ? d?.notes?.tasks.find((t) => t.id === task.parent) : undefined;
  const base = task ? repoPath(d, `/tasks/${task.id}`) : null;
  const [text, setText] = useState(() => drafts.get(taskId)?.text ?? "");
  const [busy, setBusy] = useState(false);
  // A message just sent shows at once, before the service records it.
  const [pending, setPending] = useState<string | null>(null);
  // Merging changes the person's own checkout: the button asks once more,
  // in place, instead of a dialog.
  const [armed, setArmed] = useState(false);
  // Until the change has been looked at, reviewing it is the main action,
  // not merging it.
  const reviewed = wasReviewed(taskId);
  useEffect(() => {
    if (!armed) return;
    const t = setTimeout(() => setArmed(false), 4000);
    return () => clearTimeout(t);
  }, [armed]);
  const checkout = checkouts[repo]?.find((c) => c.task === taskId)?.key;
  // Like a changes panel: everything the task changed, or only its last turn.
  const hasTurn = !running && !!task?.diff?.turn;
  const [lastTurn, setLastTurn] = useState(false);
  const { files, hunks } = useChangedFiles(
    repo,
    task?.kind === "change" ? base : null,
    running,
    hasTurn && lastTurn,
  );
  // A changed file opens beside the steps, so the work stays in view.
  const [shown, setShown] = useState<string | null>(null);
  // Files opened stay open as tabs over the pane, as in an editor.
  const [tabs, setTabs] = useState<string[]>([]);
  const openFile = (path: string) => {
    setTabs((open) => (open.includes(path) ? open : [...open, path]));
    setShown(path);
  };
  const closeTab = (path: string) => {
    const at = tabs.indexOf(path);
    const rest = tabs.filter((p) => p !== path);
    setTabs(rest);
    if (shown === path) setShown(rest[Math.min(at, rest.length - 1)] ?? null);
  };
  const closeFiles = () => {
    setTabs([]);
    setShown(null);
  };
  // The pane shows what changed, or the whole file as the change left it.
  const [whole, setWhole] = useState(false);
  // A question about a file: the file opens beside the answer.
  const [beside, setBeside] = useState<{ file: string; line?: number } | null>(null);
  // Words selected in the steps can go with the next message, quoted, so a
  // reply can point at what the agent said or did. Selecting only offers it
  // (a small button by the words): selecting to copy changes nothing.
  const [quote, setQuote] = useState(() => drafts.get(taskId)?.quote ?? "");
  useEffect(() => {
    if (text || quote) drafts.set(taskId, { text, quote });
    else drafts.delete(taskId);
  }, [taskId, text, quote]);
  // Commands run with ! in the reply box, newest last; their output is quoted
  // in the next message, as Delta's ! adds it to the thread.
  const [runs, setRuns] = useState<Run[]>([]);
  const [offer, setOffer] = useState<{ text: string; left: number; top: number } | null>(null);
  useEffect(() => {
    if (!offer) return;
    const gone = () => {
      if (!window.getSelection()?.toString().trim()) setOffer(null);
    };
    document.addEventListener("selectionchange", gone);
    return () => document.removeEventListener("selectionchange", gone);
  }, [offer]);
  // Esc closes the file pane wherever the focus is: WebKit leaves it on the
  // page, not on the button that opened the pane.
  const paneOpen = !!(shown || beside);
  useEffect(() => {
    if (!paneOpen) return;
    const close = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || e.defaultPrevented) return;
      if (document.querySelector("[role=dialog], [role=menu]")) return;
      e.preventDefault();
      setShown(null);
      setTabs([]);
      setBeside(null);
    };
    window.addEventListener("keydown", close);
    return () => window.removeEventListener("keydown", close);
  }, [paneOpen]);
  // Ctrl-Tab and Ctrl-Shift-Tab step through the files open beside the task.
  useEffect(() => {
    if (tabs.length < 2) return;
    const step = (e: KeyboardEvent) => {
      if (e.key !== "Tab" || !e.ctrlKey || e.metaKey || e.altKey) return;
      e.preventDefault();
      const at = Math.max(0, tabs.indexOf(shown ?? ""));
      setShown(tabs[(at + (e.shiftKey ? -1 : 1) + tabs.length) % tabs.length]);
    };
    window.addEventListener("keydown", step);
    return () => window.removeEventListener("keydown", step);
  }, [tabs, shown]);
  useEffect(() => {
    setShown(null);
    setTabs([]);
    setBeside(null);
    setQuote("");
    setRuns([]);
    setLastTurn(false);
  }, [taskId]);

  if (!task) return <p className="empty-wait">This task is no longer here.</p>;
  const need = taskNeed(task, annotations);
  const first = taskInput(task, annotations);
  // Where a question was asked, to go back to it.
  const place = taskPlace(task, annotations);
  const target = mergeTarget(repo, taskInput(task, annotations)?.on.at, checkouts[repo]);
  const pageTitle =
    place.kind === "page" ? (d?.tree?.docs?.find((p) => p.id === place.page)?.title ?? place.page) : "The repository";
  const placeLabel =
    place.kind === "file"
      ? `${place.file}${place.line ? `:${place.line}` : ""}${place.at ? ` in ${placeName(place.at)}` : ""}`
      : pageTitle;
  const openPlace = () => {
    if (place.kind === "file")
      go({ kind: "files", repo, page: "", file: place.file, line: place.line, checkout: checkoutOf(repo, place.at) });
    else if (place.kind === "page") go({ kind: "page", repo, page: place.page });
  };
  // The repository's docs that link to lines this change edited: each may
  // now say something wrong, and can be updated in the same change.
  const repoDocs = d?.tree?.docs ?? [];
  const reached = (task.diff?.pages ?? [])
    .filter((p) => p.doc)
    .map((p) => ({ ...p, path: repoDocs.find((doc) => doc.id === p.id)?.path ?? "" }))
    .filter((p) => p.path);
  const changedPaths = new Set((files ?? []).map((f) => f.path));
  const staleDocs = reached.filter((p) => !changedPaths.has(p.path));
  const updateDocs = () =>
    act(
      () =>
        call(repo, "POST", `${base}/messages`, {
          text:
            "Also bring these docs in line with your change, in this worktree: " +
            staleDocs
              .map((p) =>
                p.sections?.length
                  ? `${p.path} (its ${p.sections.map((s) => `"${s}"`).join(", ")} ${p.sections.length === 1 ? "section links" : "sections link"} to ${(p.files ?? []).join(", ")})`
                  : `${p.path} (it links to ${(p.files ?? []).join(", ")})`,
              )
              .join("; ") +
            ". Change only what your change made wrong; keep the rest as it is written.",
        }),
      `${agentName(task.agent)} is updating the docs`,
    );
  // The lines a question was asked about, marked when its file is shown.
  const askedOn = taskInput(task, annotations)?.on;
  const askedLines = new Set<number>();
  if (askedOn?.start_line)
    for (let n = askedOn.start_line; n <= Math.min(askedOn.end_line ?? askedOn.start_line, askedOn.start_line + 500); n++)
      askedLines.add(n);
  // A file asked about opens beside the answer; a page opens in its place.
  const showPlace = () =>
    place.kind === "file"
      ? setBeside(beside ? null : { file: place.file, line: place.line })
      : openPlace();
  const markRead = async () => {
    const first = taskInput(task, annotations);
    if (!first) return;
    const root = threadRoot(first, annotations);
    await act(() => call(repo, "PATCH", repoPath(d, `/annotations/${root.id}`)!, { status: "resolved" }), "Marked as read");
  };
  const after = async () => {
    await Promise.all([refreshNotes(repo), refreshCheckouts(repo)]);
  };
  const act = async (work: () => Promise<unknown>, done: string): Promise<boolean> => {
    if (busy) return false;
    setBusy(true);
    try {
      await work();
      toast(done);
      await after();
      return true;
    } catch (e) {
      toast.error(message(e));
      return false;
    } finally {
      setBusy(false);
    }
  };
  // A line of the change's diff, clicked, joins the quote of the next
  // message: comment on several lines, then send them together.
  // It ended in words, not a change: a question, or a request with no edit.
  const answer = isAnswer(task, annotations) && !running;
  const atWork = tasksAtWork(task, d?.notes);
  const canComment = task.kind === "change" && !running && !!task.worktree;
  const commentOn = (line: DiffLine) => {
    const where = line.n ? `${line.path}:${line.n}` : `${line.path} (removed)`;
    const entry = `${where}  ${line.text.trim()}`;
    setQuote((was) => (was.split("\n").includes(entry) ? was : was ? `${was}\n${entry}` : entry));
    document.getElementById(`follow-up-${task.id}`)?.focus();
  };
  const canRun = task.kind === "change" && !running && !!task.worktree;
  const command = canRun && text.trimStart().startsWith("!") ? text.trimStart().slice(1).trim() : "";
  const runCommand = async () => {
    if (!command || busy) return;
    setBusy(true);
    try {
      const ran = await call<Run>(repo, "POST", `${base}/run`, { command });
      setRuns((was) => [...was.slice(-4), ran]);
      setText("");
      const tail = ran.output.replace(/\s+$/, "").split("\n").slice(-RUN_QUOTE_LINES).join("\n");
      const said = `$ ${ran.command}${tail ? `\n${tail}` : ""}${ran.exit ? `\n(exit ${ran.exit})` : ""}`;
      setQuote((was) => (was ? `${was}\n${said}` : said));
    } catch (e) {
      toast.error(message(e));
    } finally {
      setBusy(false);
    }
  };
  const send = async () => {
    if (command) return void runCommand();
    const quoted = quote ? `${quote.split("\n").map((l) => `> ${l}`).join("\n")}\n\n` : "";
    const message = quoted + text;
    const was = { text, quote };
    setPending(message);
    setText("");
    setQuote("");
    // A change carries on in its worktree; a question is asked again on its
    // thread, as a reply, which starts a task of its own.
    const followUp = async () => {
      const first = taskInput(task, annotations);
      const notes = repoPath(d, "/annotations");
      const tasks = repoPath(d, "/tasks");
      if (!first || !notes || !tasks) throw new Error("This question's thread is not loaded yet");
      const root = threadRoot(first, annotations);
      const asked = await call<{ id: string }>(repo, "POST", notes, {
        kind: "request",
        text: message,
        on: first.on,
        reply_to: root.id,
      });
      const next = await call<Task>(repo, "POST", tasks, {
        annotations: [asked.id],
        agent: task.agent,
        model: task.model ?? "",
        effort: task.effort ?? "",
      });
      go({ kind: "task", repo, task: next.id });
    };
    const ok = await act(
      () => (task.kind === "question" ? followUp() : call(repo, "POST", `${base}/messages`, { text: message })),
      task.kind === "question" ? `Asked ${agentName(task.agent)}` : `Sent to ${agentName(task.agent)}`,
    );
    if (!ok) {
      // Give the words back to edit and send again.
      setText(was.text);
      setQuote(was.quote);
    }
    setPending(null);
  };
  const shownEvents =
    pending && !events.some((e) => e.kind === "you" && e.text === pending)
      ? [...events, { seq: Number.MAX_SAFE_INTEGER, at: new Date().toISOString(), kind: "you" as const, text: pending }]
      : events;

  return (
    <section
      className="task-view"
      aria-label="The task"
      onKeyDown={(e) => {
        // Esc stops the agent, as in a terminal.
        if (e.key === "Escape" && (shown || beside)) {
          e.preventDefault();
          closeFiles();
          setBeside(null);
          return;
        }
        if (e.key === "Escape" && task.status === "running" && task.kind === "change") {
          e.preventDefault();
          void act(() => call(repo, "POST", `${base}/stop`), "Stopped");
        }
      }}
    >
      <header className="tv-head">
        <StatusMark status={need} />
        <span className="tp-title">{taskTitle(task, annotations)}</span>
        <span className="tp-sub">
          {running
            ? task.progress || `${agentName(task.agent)} is working`
            : task.error === "stopped by you"
              ? "Stopped"
              : answer
                ? need === "needs"
                  ? `New answer from ${agentName(task.agent)}`
                  : task.status === "done"
                    ? "Answered"
                    : task.status.replace("_", " ")
                : planWaits(task)
                  ? `Plan from ${agentName(task.agent)}: go ahead, or say what to change`
                  : need === "needs"
                    ? "Waiting for your review"
                    : task.diff?.merged_into
                      ? "Merged"
                      : task.led
                        ? "Its lead agent has it"
                        : task.status.replace("_", " ")}
          {task.status === "running" && (
            <>
              {" · "}
              <Elapsed since={task.started} />
            </>
          )}
          {!running && atWork > 0 && ` · ${plural(atWork, "task", "tasks")} still at work`}
          {parentTask && (
            <>
              {first?.author === "agent" ? " · led by " : " · forked from "}
              <button
                type="button"
                className="tv-parent"
                onClick={() => go({ kind: "task", repo, task: parentTask.id })}
              >
                {taskTitle(parentTask, annotations)}
              </button>
            </>
          )}
        </span>
      </header>
      <div className={cn("tv-body", (shown || beside) && "has-file")}>
        <div
          className="tv-log"
          onMouseUp={(ev) => {
            if ((ev.target as HTMLElement).closest(".tv-quote-offer")) return;
            const selection = window.getSelection();
            const picked = selection?.toString().trim() ?? "";
            if (!picked || task.kind !== "change" || !selection?.rangeCount) return setOffer(null);
            const box = ev.currentTarget.getBoundingClientRect();
            const at = selection.getRangeAt(0).getBoundingClientRect();
            setOffer({
              text: picked.length > 1200 ? `${picked.slice(0, 1200)}…` : picked,
              left: Math.min(Math.max(at.left - box.left, 0), box.width - 140),
              top: at.bottom - box.top + 6,
            });
          }}
        >
          {offer && (
            <button
              type="button"
              className="tv-quote-offer"
              style={{ left: offer.left, top: offer.top }}
              onMouseDown={(ev) => ev.preventDefault()}
              onClick={() => {
                setQuote(offer.text);
                setOffer(null);
                window.getSelection()?.removeAllRanges();
              }}
            >
              <Quote /> Quote in reply
            </button>
          )}
          <StepList
            className="tv-events"
            events={shownEvents}
            missing={missing}
            running={running}
            waiting={`${agentName(task.agent)} is reading the request`}
            since={task.started}
            onPage={(page) => go({ kind: "page", repo, page, checkout })}
          />
          {task.checks && !running && <Checks checks={task.checks} />}
          {runs.length > 0 && (
            <div className="tv-runs" aria-label="Commands you ran">
              {runs.map((r, i) => (
                <details key={i} className={cn("tv-run", r.exit !== 0 && "is-bad")} open={i === runs.length - 1}>
                  <summary>
                    <span className="mono tv-run-cmd">$ {r.command}</span>
                    <span className="tv-run-meta">
                      {r.timed_out ? "stopped after 2 min" : r.exit === 0 ? "ok" : `exit ${r.exit}`} · {r.seconds}s
                    </span>
                  </summary>
                  <pre className="tv-run-out">{(r.truncated ? "…\n" : "") + (r.output || "(no output)")}</pre>
                </details>
              ))}
            </div>
          )}
          {quote && (
            <div className="tv-quote">
              <span className="tv-quote-text" title={quote}>
                {quote}
              </span>
              <button type="button" className="tv-quote-x" aria-label="Don't quote it" onClick={() => setQuote("")}>
                <X />
              </button>
            </div>
          )}
          <form
            className="tp-compose"
            onSubmit={(e) => {
              e.preventDefault();
              if (text.trim()) void send();
            }}
          >
            <Textarea
              id={`follow-up-${task.id}`}
              placeholder={
                running
                  ? `${agentName(task.agent)} is working…`
                  : !task.worktree
                    ? `Ask ${agentName(task.agent)} a follow-up…`
                    : `Ask ${agentName(task.agent)} to carry on in this worktree… (! runs a command there)`
              }
              value={text}
              onChange={(e) => setText(e.target.value)}
              disabled={running || busy}
              rows={2}
              onKeyDown={(e) => {
                if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && text.trim()) {
                  e.preventDefault();
                  void send();
                }
              }}
            />
            {task.status === "running" && task.kind === "change" ? (
              <Button
                type="button"
                size="sm"
                variant="outline"
                disabled={busy}
                title={
                  atWork > 0
                    ? "Stop only the lead agent (Esc). Its tasks go on; a message lets it pick them up again."
                    : "Stop the agent (Esc). What it changed so far stays here."
                }
                onClick={() => void act(() => call(repo, "POST", `${base}/stop`), "Stopped")}
              >
                <Square />
                Stop
              </Button>
            ) : (
              <Button type="submit" size="sm" disabled={running || busy || !text.trim() || (text.trimStart().startsWith("!") && canRun && !command)}>
                {command ? "Run" : "Send"}
              </Button>
            )}
          </form>
        </div>
        {shown && (
          <section className={cn("tv-file-pane", tabs.length > 1 && "has-tabs")} aria-label={`What changed in ${shown}`}>
            {tabs.length > 1 && (
              <div className="tv-tabs" role="tablist" aria-label="Open files">
                {tabs.map((path) => (
                  <div key={path} className={cn("tv-tab", path === shown && "is-on")}>
                    <button
                      type="button"
                      role="tab"
                      aria-selected={path === shown}
                      className="tv-tab-name mono"
                      onClick={() => setShown(path)}
                      onAuxClick={(e) => e.button === 1 && closeTab(path)}
                      title={path}
                    >
                      {path.split("/").pop()}
                    </button>
                    <button
                      type="button"
                      className="tv-tab-x"
                      onClick={() => closeTab(path)}
                      aria-label={`Close ${path}`}
                      title="Close the tab"
                    >
                      <X />
                    </button>
                  </div>
                ))}
              </div>
            )}
            <header className="tv-file-head">
              <span className="mono tv-file-path" title={shown}>
                {shown}
              </span>
              {task.worktree && (
                <div className="seg tv-file-mode" role="radiogroup" aria-label="Show">
                  {[
                    { on: false, label: "Changes", title: "Only what the change did to this file" },
                    { on: true, label: "File", title: "The whole file as the change left it" },
                  ].map((o) => (
                    <button
                      key={o.label}
                      type="button"
                      role="radio"
                      aria-checked={whole === o.on}
                      className={cn("seg-option", whole === o.on && "is-on")}
                      onClick={() => setWhole(o.on)}
                      title={o.title}
                    >
                      {o.label}
                    </button>
                  ))}
                </div>
              )}
              {checkout && (
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => go({ kind: "files", repo, page: "", file: shown, checkout })}
                  title="Open the whole file in the task's worktree"
                >
                  Open the file
                </Button>
              )}
              <Button
                size="sm"
                variant="ghost"
                onClick={closeFiles}
                aria-label={tabs.length > 1 ? "Close every file" : "Close"}
                title={tabs.length > 1 ? "Close every file (Esc)" : "Close (Esc)"}
              >
                <X />
              </Button>
            </header>
            <div className="tv-file-body">
              {whole && task.worktree ? (
                <FileBeside
                  key={shown}
                  repo={repo}
                  task={base!}
                  path={shown}
                  marked={addedLines(hunks.filter((h) => h.path === shown))}
                  stamp={hunks.filter((h) => h.path === shown).map((h) => h.id).join(",")}
                />
              ) : (
                <>
                  {hunks.filter((h) => h.path === shown).map((h) => (
                    <HunkDiff key={h.id} hunk={h} onLine={canComment ? commentOn : undefined} />
                  ))}
                  {!hunks.some((h) => h.path === shown) && <p className="tv-quiet">No changes left in this file.</p>}
                </>
              )}
            </div>
          </section>
        )}
        {!shown && beside && (
          <section className="tv-file-pane tv-beside" aria-label={`The file ${beside.file}`}>
            <header className="tv-file-head">
              <span className="mono tv-file-path" title={beside.file}>
                {beside.file}
              </span>
              <Button size="sm" variant="ghost" onClick={openPlace} title="Open the file in its own view">
                Open the file
              </Button>
              <Button size="sm" variant="ghost" onClick={() => setBeside(null)} aria-label="Close" title="Close (Esc)">
                <X />
              </Button>
            </header>
            <div className="tv-file-body">
              <FileBeside
                key={beside.file}
                repo={repo}
                path={beside.file}
                at={place.kind === "file" ? place.at : undefined}
                marked={askedLines} mark="is-asked" />
            </div>
          </section>
        )}
        <aside className="tv-side" aria-label={task.kind === "change" ? "What it changed" : "About the question"}>
          {(task.kind === "question" || answer) && (
            <section className="tv-files tv-asked">
              <h3>Asked</h3>
              <dl className="tv-facts">
                <dt>Where</dt>
                <dd>
                  {place.kind === "none" ? placeLabel : <button
                    type="button"
                    className="sb-link tv-where"
                    onClick={showPlace}
                    aria-pressed={place.kind === "file" ? !!beside : undefined}
                    title={place.kind === "file" ? "Show the file beside the answer" : "Open where it was asked"}
                  >
                    {/* A long path breaks after a slash. */}
                    {placeLabel.split("/").map((part, i) => (
                      <Fragment key={i}>
                        {i > 0 && (
                          <>
                            /<wbr />
                          </>
                        )}
                        {part}
                      </Fragment>
                    ))}
                  </button>}
                </dd>
                <dt>Agent</dt>
                <dd>
                  {agentName(task.agent)}
                  {modelLabel(task.model, task.effort) ? ` · ${modelLabel(task.model, task.effort)}` : ""}
                  {task.lead ? " · Orchestrator on" : ""}
                </dd>
                <dt>Asked</dt>
                <dd>{since(task.created)}</dd>
                {task.finished && task.status === "done" && (
                  <>
                    <dt>Answered</dt>
                    <dd>{since(task.finished)}</dd>
                  </>
                )}
              </dl>
            </section>
          )}
          <LedTasks repo={repo} task={task} onOpen={(id) => go({ kind: "task", repo, task: id })} />
          {task.kind === "change" && !answer && (
            <section className="tv-files">
              <h3>{running ? "Changed so far" : "Changed"}</h3>
              {hasTurn && (
                <div className="seg tv-turn" role="radiogroup" aria-label="Which changes">
                  {[
                    { on: false, label: "All changes" },
                    { on: true, label: "Last turn" },
                  ].map((o) => (
                    <button
                      key={o.label}
                      type="button"
                      role="radio"
                      aria-checked={lastTurn === o.on}
                      className={cn("seg-option", lastTurn === o.on && "is-on")}
                      onClick={() => setLastTurn(o.on)}
                      title={o.on ? "Only what your last message changed" : "Everything the task changed"}
                    >
                      {o.label}
                    </button>
                  ))}
                </div>
              )}
              {files === null ? (
                <p className="tv-quiet">Reading the worktree…</p>
              ) : files.length === 0 ? (
                <p className="tv-quiet">No files changed yet.</p>
              ) : (
                <ul>
                  {files.map((f) => (
                    <li key={f.path}>
                      <button
                        type="button"
                        className={cn("tv-file", shown === f.path && "is-on")}
                        aria-pressed={shown === f.path}
                        data-open={tabs.includes(f.path) || undefined}
                        onClick={() => (shown === f.path ? closeTab(f.path) : openFile(f.path))}
                        title={`Show what changed in ${f.path}`}
                      >
                        <span className="mono tv-path">{f.path}</span>
                        <span className="tv-count">
                          <span className="is-add">+{f.added}</span> <span className="is-del">−{f.deleted}</span>
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          )}
          {task.kind === "change" && reached.length > 0 && (
            <section className="tv-files tv-docs">
              <h3>Docs it reaches</h3>
              <ul>
                {reached.map((p) => (
                  <li key={p.id}>
                    <button
                      type="button"
                      className="tv-file"
                      onClick={() => go({ kind: "page", repo, page: p.id })}
                      title={`${p.path}${p.sections?.length ? ` (${p.sections.join(", ")})` : ""} links to ${(p.files ?? []).join(", ")}, which this change edits`}
                    >
                      <span className="mono tv-path">{p.path}</span>
                      <span className="tv-count">{changedPaths.has(p.path) ? "updated" : "may be stale"}</span>
                    </button>
                  </li>
                ))}
              </ul>
            </section>
          )}
          <div className="tv-actions">
            {task.status === "needs_review" && !running && staleDocs.length > 0 && (
              <Button
                size="sm"
                variant="outline"
                disabled={busy}
                onClick={() => void updateDocs()}
                title="The agent edits these docs to match the change, in the same worktree; you review them with the rest"
              >
                <FileText />
                Update the docs too
              </Button>
            )}
            {planWaits(task) && !running && (
              <Button
                size="sm"
                disabled={busy}
                onClick={() =>
                  void act(
                    () => call(repo, "POST", `${base}/messages`, GO_AHEAD),
                    `${agentName(task.agent)} is carrying out the plan`,
                  )
                }
                title="The agent changes the code as its plan says, in its worktree"
              >
                <Check />
                Carry out the plan
              </Button>
            )}
            {answer && need === "needs" && (
              <Button size="sm" disabled={busy} onClick={() => void markRead()} title="The answer leaves Needs you; the thread stays">
                <Check />
                Mark as read
              </Button>
            )}
            {answer && place.kind !== "none" && (
              <Button size="sm" variant="outline" onClick={showPlace} aria-pressed={place.kind === "file" ? !!beside : undefined}>
                {place.kind === "file" ? <FileText /> : <BookOpen />}
                {place.kind === "file" ? (beside ? "Hide the file" : "Show the file") : "Open the page"}
              </Button>
            )}
            {task.status === "needs_review" && (
              <>
                <Button
                  size="sm"
                  variant={reviewed ? "outline" : "default"}
                  onClick={() => go({ kind: "review", repo, task: task.id })}
                >
                  Review the change
                </Button>
                {parentTask?.status === "needs_review" && parentTask.worktree && (
                  <Button
                    size="sm"
                    disabled={busy}
                    title="Merge this fork into the change it was forked from, which then holds both"
                    onClick={() =>
                      void act(
                        () => call(repo, "POST", `${base}/accept`, { mode: "parent" }),
                        "Merged into the change it was forked from",
                      ).then((ok) => ok && go({ kind: "task", repo, task: parentTask.id }))
                    }
                  >
                    <GitMerge />
                    Merge into the parent change
                  </Button>
                )}
                <Button
                  size="sm"
                  variant={parentTask?.status === "needs_review" || !reviewed ? "outline" : "default"}
                  disabled={busy}
                  onClick={() => {
                    if (!armed) return setArmed(true);
                    setArmed(false);
                    void act(
                      () => call(repo, "POST", `${base}/accept`, { mode: "merge" }),
                      mergedNote(task, target),
                    );
                  }}
                  aria-live="polite"
                  data-armed={armed ? "yes" : undefined}
                >
                  <GitMerge />
                  {armed ? `Click again to merge into ${target ?? "main"}` : `Merge into ${target ?? "main checkout"}`}
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={busy}
                  onClick={() =>
                    void act(async () => {
                      const r = await call<{ pull_request?: string }>(repo, "POST", `${base}/accept`, { mode: "pull_request" });
                      if (r?.pull_request) void backend.openExternal(r.pull_request);
                    }, "Pushed the branch")
                  }
                >
                  <GitPullRequest />
                  Push and open a pull request
                </Button>
              </>
            )}
            {task.pull_request && (
              <Button size="sm" variant="ghost" onClick={() => void backend.openExternal(task.pull_request!)}>
                <GitPullRequest />
                Pull request
              </Button>
            )}
            {task.kind === "change" && task.branch && !running && (
              <Button
                size="sm"
                variant="ghost"
                onClick={() => setNewTask({ repo, parent: task.id })}
                title="Start a new task from this change, in a worktree of its own"
              >
                <GitFork />
                Fork
              </Button>
            )}
            {checkout && (
              <Button
                size="sm"
                variant="ghost"
                onClick={() => go({ kind: "page", repo, page: "", checkout })}
                title="The files of the task's worktree"
              >
                <BookOpen />
                Browse its worktree
              </Button>
            )}
            {checkout && (
              <Button size="sm" variant="ghost" onClick={() => void backend.openTerminal(checkout).catch((e) => toast.error(message(e)))}>
                <TerminalSquare />
                Open in Terminal
              </Button>
            )}
            {!running && checkout && (
              <Button
                size="sm"
                variant="ghost"
                disabled={busy}
                onClick={() =>
                  void act(async () => {
                    if (task.status === "needs_review") await call(repo, "POST", `${base}/reject`, {});
                    else await call(repo, "DELETE", `${base}/worktree`);
                    go({ kind: "page", repo, page: "" });
                  }, "Discarded the worktree")
                }
              >
                <Trash2 />
                Discard
              </Button>
            )}
          </div>
        </aside>
      </div>
    </section>
  );
}
