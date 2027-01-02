// A change task's pane, inside the worktree it runs in. It is not a terminal:
// it shows what the agent read, edited and ran, on which Wiki pages, lets the
// person send a follow-up in the same session, and ends the task the way the
// board does: review, merge, a pull request, or discard. Every session ends
// as something to review, never as scrollback.

import {
  MoreHorizontal,
  AlertTriangle,
  BookOpen,
  Bot,
  Check,
  ChevronLeft,
  ChevronRight,
  CircleCheck,
  CircleDashed,
  FileText,
  GitFork,
  GitMerge,
  GitPullRequest,
  Image as ImageIcon,
  LoaderCircle,
  MessageSquare,
  Paperclip,
  PencilLine,
  Quote,
  Split,
  TerminalSquare,
  Trash2,
  UserRound,
  Waypoints,
  WifiOff,
  X,
  Workflow,
} from "lucide-react";
import { createContext, Fragment, memo, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { whatFailed } from "@/lib/failed";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { type Doing, type DoingNow, doingLine, doingNow, doingShort, passedAtOnce, secondsSay, stillAway, tokensSay } from "@/lib/doing";
import { backend, message, type WriterId } from "@/lib/backend";
import { ToolOutput } from "@/components/app/ToolOutput";
import { draftOf, followUp, hearsAtOnce, keepDraft, sendLater, sendNow, takeBack, useWaiting, wereHeard, workingHint } from "@/lib/followUp";
import {
  STOPPED,
  agentName,
  isAnswer,
  isDocPage,
  mergedNote,
  GO_AHEAD,
  planWaits,
  taskInput,
  taskNeed,
  linesIn,
  taskPlace,
  taskTitle,
  threadRoot,
  type Annotation,
  type Task,
  type TaskEvent,
} from "@/lib/model";
import { choosePython, wantsPython } from "@/lib/environment";
import { splitAbout } from "@/lib/agent";
import { useContextShown, setChangesOpen, useContextPane } from "@/lib/panes";
import { checkoutOf, mergeTarget, placeName } from "@/lib/places";
import { repoPath, useStore } from "@/lib/store";
import { keepSide, runOf, useSideScroll, type TaskSide } from "@/lib/taskSide";
import { appStep, isAppStep, linkThreads, projectsNamed, threadNamed } from "@/lib/appSteps";
import { byPhase, isSubagent, isWorkflow, openAsks, ownSteps, runBegan, runSince, startedBy, stepsWithin, subagentName, workflowSays } from "@/lib/subagents";
import { keepChanges, openChanges, seesChanges, toFile } from "@/lib/taskFiles";

/** The message that tells a plan-first change to carry out its plan. */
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
/** What "Go on from here" sends after a run that failed. */
const GO_ON = "Go on from where you stopped.";
import { scrollOn, writeIn } from "@/hooks/use-box";
import { LONG, useLongList } from "@/hooks/use-long-list";
import { cn } from "@/lib/utils";
import { AgentLogo } from "./AgentLogo";
import { Coloured } from "./CodeLines";
import { Markdown } from "./markdown";
import { changeKey, wasReviewed } from "@/lib/reviewed";
import { useLineNotes } from "./LineNotes";
import { FileLabel, FileRows, PulledFiles, type Changed, type Pulled } from "./ChangedFiles";
import { HunkDiff, type Hunk } from "./ReviewView";
import { StatusMark } from "./StatusMark";
import { TakeLink } from "./TakesView";
import { PaneEdge } from "./PaneEdge";
import { RepoContents } from "./ContextPane";
import type { Trail } from "./RepoFiles";
import { Composer } from "./Composer";
import { Impact, type Reached } from "./Impact";
import { Versions } from "./Versions";
import { GoalPart } from "./GoalPart";
import { Picture, SentPictures, TalkPlace } from "./Pictures";
import { useLookup } from "@/lib/lookup";
import { bring, originOf } from "@/lib/machines";
import { StepLetter } from "./StepLetter";
import { SessionBar, useSession } from "./SessionBar";
import { joinPictures, splitPictures } from "@/lib/pictures";
import { TaskWhere, taskEnv } from "./TaskList";
import { FarReads, useDataPaths } from "./FarReads";
import { Measure, useMeasured } from "./Measure";
import { Kernels, useKernels } from "./Kernels";
import { modelLabel } from "@/lib/taskModel";
import { answersOf, AskBox, AskedLine, refuse, useAnswer, type Answer } from "./AskBox";
import { SettingPicks, useNextSettings, useTaskSettings } from "./ModelPick";
import { fileFinder, type FileRef, type FindFile } from "@/lib/fileRefs";
import { highlightCommand } from "@/lib/highlight";
import { choose, trialsOf } from "@/lib/trials";
import { isKernelCode } from "@/lib/dataPath";
import { foldTurn, foldTurns, readingAt, useTalkPlan } from "@/lib/talkPlan";
import { firstLine, Folding, FoldMark, TalkContents } from "./TalkContents";
import { PullRequest } from "./PullRequest";
import { RunningHead } from "./RunningHead";
import { SubagentAsked, SubagentView, WorkflowScript } from "./SubagentView";
import { agoSaid } from "@/lib/when";
import { soughtDone, soughtIn, stepThatWrote } from "@/lib/wrote";

const ICONS: Record<TaskEvent["kind"], React.ReactNode> = {
  read: <BookOpen />,
  edit: <PencilLine />,
  run: <TerminalSquare />,
  text: <MessageSquare />,
  result: <CircleCheck />,
  error: <AlertTriangle />,
  given: <Paperclip />,
  you: <UserRound />,
  wait: <WifiOff />,
  out: <TerminalSquare />,
  ask: <MessageSquare />,
  asked: <MessageSquare />,
  image: <ImageIcon />,
  letter: <MessageSquare />,
  agent: <Bot />,
  sent: <MessageSquare />,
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
  wait: "Waiting",
  out: "Printed",
  ask: "Asked",
  asked: "Answered",
  image: "Looked at",
  letter: "Heard",
  agent: "Took over",
  sent: "Wrote",
};

/** Pages of steps read back to back before the list waits for its timer: a
 *  long finished task arrives whole at once, not a page per tick. */
const CATCH_UP = 40;

/** Steps already read, by task, latest last: going back to a task shows them
 *  at once and asks only for what is new. */
const readSteps = new Map<string, TaskEvent[]>();
const READ_KEPT = 40;

function keepLatest<T>(all: Map<string, T>, key: string, one: T) {
  all.delete(key);
  all.set(key, one);
  for (const old of all.keys()) {
    if (all.size <= READ_KEPT) break;
    all.delete(old);
  }
}

interface EventsPage {
  events: TaskEvent[];
  done: boolean;
  /** The `after` to ask with next (newer CodeNib). */
  next?: number;
  /** The page stopped short; ask again at once (newer CodeNib). */
  more?: boolean;
  /** What the agent is in the middle of saying (newer CodeNib). */
  saying?: string;
  /** What it does at this moment (newer CodeNib). */
  doing?: Doing;
  /** Asked again with this as `seen`, the answer is held until there is news
   *  (newer CodeNib; an older one answers at once, and is asked by the clock). */
  stamp?: string;
}

/** How long an answer may be held, in seconds; and how soon to ask again after
 *  one that came, so that words which stream in do not ask without a pause. */
const HOLD = 20;
const PAUSE_MS = 60;

/** A task's steps as it takes them: what the agent read, edited, ran. */
export function useTaskEvents(repo: string, taskId: string | undefined) {
  const { data, call, refreshNotes } = useStore();
  const d = data[repo];
  const task = taskId ? d?.notes?.tasks.find((t) => t.id.toUpperCase() === taskId.toUpperCase()) : undefined;
  const base = task ? repoPath(d, `/tasks/${task.id}`) : null;
  const running = task?.status === "queued" || task?.status === "running";
  const key = `${repo}\0${taskId ?? ""}`;
  const [events, setEvents] = useState<TaskEvent[]>(() => readSteps.get(key) ?? []);
  const [missing, setMissing] = useState(false);
  const [saying, setSaying] = useState("");
  const [doing, setDoing] = useState<DoingNow | null>(null);
  const stamp = useRef("");
  const again = useRef(0);
  // Nothing is known of the task's steps until the first answer.
  const [reading, setReading] = useState(() => !readSteps.has(key));
  const shown = useRef(events);
  const last = useRef(events[events.length - 1]?.seq ?? 0);
  const polling = useRef(false);
  const generation = useRef(0);

  const poll = useCallback(async () => {
    // One request at a time: over SSH a reply can take longer than the
    // timer, and two polls from the same cursor showed steps twice.
    if (!base || polling.current) return;
    polling.current = true;
    const mine = generation.current;
    window.clearTimeout(again.current);
    // Drawing a long task takes longer than reading it: what is read back to
    // back shows at once, unless the connection is slow.
    let drawn = performance.now();
    let ended = false;
    let handed = false;
    const draw = () => {
      drawn = performance.now();
      setEvents(shown.current);
      keepLatest(readSteps, key, shown.current);
      setReading(false);
    };
    try {
      for (let page = 0; page < CATCH_UP; page++) {
        const held = running ? `&wait=${HOLD}&seen=${page ? "" : encodeURIComponent(stamp.current)}` : "";
        const r = await call<EventsPage>(repo, "GET", `${base}/events?after=${last.current}${held}`);
        if (generation.current !== mine) return; // another task is shown now
        stamp.current = r.stamp ?? "";
        const fresh = r.events.filter((e) => e.seq > last.current);
        const tail = r.events.length ? r.events[r.events.length - 1].seq : last.current;
        last.current = Math.max(last.current, r.next ?? tail);
        if (fresh.length) {
          const from = shown.current[shown.current.length - 1]?.seq ?? 0;
          shown.current = [...shown.current, ...fresh.filter((e) => e.seq > from)];
          handed ||= fresh.some((e) => isSubagent(e) || (e.kind === "out" && shown.current.some((s) => s.call === e.call && isSubagent(s))));
          if (taskId) wereHeard(repo, taskId, fresh.flatMap((e) => (e.kind === "you" && e.call ? [e.call] : [])));
        }
        setSaying(r.saying ?? "");
        setDoing((was) => doingNow(r.doing, was));
        setMissing(false);
        // An older CodeNib sends no `more`; a full page meant there was.
        const more = r.more ?? r.events.length >= 500;
        ended = r.done;
        if (!more || page === CATCH_UP - 1 || performance.now() - drawn > 1000) draw();
        if (!more) break;
      }
      // It is over: the list of tasks tells how, and does so now. That list
      // has its subagents too.
      if (running && (ended || handed)) void refreshNotes(repo);
      if (running && ended) return;
      if (stamp.current) again.current = window.setTimeout(() => void ask.current(), PAUSE_MS);
    } catch (e) {
      stamp.current = "";
      // An older CodeNib keeps no events; anything else is a lost
      // connection, which the next tick retries from the same step.
      if (generation.current === mine && /HTTP 404/.test(String(e))) {
        setMissing(true);
        setReading(false);
      } else if (generation.current === mine && shown.current.length) draw();
    } finally {
      if (generation.current === mine) polling.current = false;
    }
  }, [base, call, repo, key, taskId, running, refreshNotes]);
  const ask = useRef(poll);
  ask.current = poll;

  useEffect(() => {
    // Before the poll effect below, so another task starts from its own steps.
    generation.current += 1;
    polling.current = false;
    shown.current = readSteps.get(key) ?? [];
    last.current = shown.current[shown.current.length - 1]?.seq ?? 0;
    setEvents(shown.current);
    setSaying("");
    setDoing(null);
    stamp.current = "";
    setReading(!readSteps.has(key));
    setMissing(false);
    return () => {
      // An answer still on its way must not ask again for a view that is gone.
      generation.current += 1;
      window.clearTimeout(again.current);
    };
  }, [key]);

  const talking = !!saying;
  useEffect(() => {
    void poll();
    // An older CodeNib does not hold its answer: a step shows soon after the
    // agent takes it. One request at a time, so a slow connection is asked no
    // more often than it answers.
    const timer = window.setInterval(() => void poll(), !running ? 10000 : talking ? 200 : 500);
    return () => window.clearInterval(timer);
  }, [poll, running, talking]);

  // The steps tell of a question sooner than the list of tasks does.
  const asking = useMemo(() => (running && events.length ? openAsks(events) : null), [running, events]);
  const now = useMemo(() => (task && asking ? { ...task, asking } : task), [task, asking]);
  /** The agent waits for a yes or a no, and its steps hold what about. */
  const asks = task?.status === "running" && !!asking?.length;
  return { task: now, events, missing, running, asks, reading: reading && !!task, saying: running ? saying : "", doing: running ? doing : null };
}

/** What a working task says of itself: a stage such as the test run. What its
 *  agent does or says is a step, read below, and would only repeat here. */
function workingOn(task: Task, doing: DoingNow | null): string {
  const agent = agentName(task.agent);
  if (doing) return `${agent} ${doingShort(doing)}`;
  return !task.progress || new RegExp(`^${agent}(: | ran | is (editing|reading|searching) )`).test(task.progress) ? `${agent} is working` : task.progress;
}

/** The person's words; what they quote is told apart from what they say. */
function Said({ text: all }: { text: string }) {
  const { words: text, paths } = splitPictures(all);
  const parts: { quoted: boolean; lines: string[] }[] = [];
  for (const line of text.split("\n")) {
    const quoted = /^> ?/.test(line);
    const last = parts[parts.length - 1];
    if (last?.quoted === quoted) last.lines.push(line);
    else parts.push({ quoted, lines: [line] });
  }
  return (
    <>
      {parts.map((p, i) => {
        const words = p.lines.map((l) => (p.quoted ? l.replace(/^> ?/, "") : l)).join("\n").trim();
        if (!words) return null;
        return (
          <p key={i} className={cn("tp-say-text", p.quoted && "is-quote")}>
            {words}
          </p>
        );
      })}
      <SentPictures paths={paths} />
    </>
  );
}

/** The words a task began with: the first message of its conversation. */
export function FirstWords({ first }: { first: Annotation | undefined }) {
  if (!first) return null;
  const { about, words } = splitAbout(first.text);
  const { path, start_line: from, end_line: to } = first.on;
  const where = path ? linesIn(path, from, to) : about;
  return (
    <li className="tp-say" data-kind="you" data-turn="0">
      <FoldMark turn={0} />
      {where && <span className="ag-about mono">{where}</span>}
      <Said text={words} />
    </li>
  );
}

/** Marks an answer as done with, which moves it to *Done*; null when there is
 *  none to settle. Reading it is not enough: only the person says so. */
export function useAnswerDone(repo: string, task: Task | undefined): (() => void) | null {
  const { data, call, refreshNotes } = useStore();
  const d = data[repo];
  const annotations = d?.notes?.annotations ?? [];
  const first = task ? taskInput(task, annotations) : undefined;
  const waits = task && first && taskNeed(task, annotations) === "needs" && isAnswer(task, annotations);
  const path = waits ? repoPath(d, `/annotations/${threadRoot(first, annotations).id}`) : null;
  if (!path) return null;
  return () =>
    void call(repo, "PATCH", path, { status: "resolved" })
      .then(() => refreshNotes(repo))
      .catch((e) => toast.error(message(e)));
}

/** The files a conversation can name: the repository's, and any the task
 *  itself made (*also*). */
export function useFindFile(repo: string, also?: string[]): FindFile {
  const { data, loadFiles } = useStore();
  const d = data[repo];
  const wanted = !!d?.info && !d.files;
  useEffect(() => {
    if (wanted) void loadFiles(repo);
  }, [wanted, loadFiles, repo]);
  // By value: the task's files come as a new list each time they are read.
  const more = (also ?? []).join("\n");
  return useMemo(
    () => fileFinder([...(more ? more.split("\n") : []), ...(d?.files ?? []).map((f) => f.path)]),
    [more, d?.files],
  );
}

/** The file, and the line, that a click in a conversation names: the agent
 *  writes `shop/pricing.py:17` and that opens. */
export function clickedFile(e: React.MouseEvent, find: FindFile): FileRef | null {
  const el = (e.target as HTMLElement).closest<HTMLElement>("code, .mono");
  if (!el || window.getSelection()?.toString()) return null;
  return find(el.dataset.file ?? el.textContent ?? "");
}

const TOOL_KINDS = new Set<TaskEvent["kind"]>(["read", "edit", "run"]);

type StepItem = { tools: TaskEvent[] } | { one: TaskEvent } | { looked: TaskEvent[] };

/** Consecutive reads, edits and runs stand together, a line each; what the
 *  agent or the person says stands on its own, as in Claude Code. */
function groupSteps(events: TaskEvent[]): StepItem[] {
  const items: StepItem[] = [];
  for (const e of events) {
    const last = items[items.length - 1];
    if (e.kind === "out" || e.kind === "asked") continue; // shown with the step it belongs to
    if (e.kind === "image") {
      if (last && "looked" in last) last.looked.push(e);
      else items.push({ looked: [e] });
    } else if (TOOL_KINDS.has(e.kind)) {
      if (last && "tools" in last) last.tools.push(e);
      else items.push({ tools: [e] });
    } else if (e.kind === "wait" && last && "one" in last && last.one.kind === "wait") {
      // Each try says so again: only the latest matters.
      items[items.length - 1] = { one: e };
    } else {
      items.push({ one: e });
    }
  }
  return items;
}

/** What each command printed and each edit changed, by the step's `seq`.
 *  Codex numbers its calls anew in each turn, so a result belongs to the
 *  latest step with its call. */
function resultsOf(events: TaskEvent[]): Map<number, TaskEvent> {
  const steps = new Map<string, number>();
  const results = new Map<number, TaskEvent>();
  for (const e of events) {
    if (!e.call) continue;
    if (e.kind !== "out") steps.set(e.call, e.seq);
    else if (steps.has(e.call)) results.set(steps.get(e.call)!, e);
  }
  return results;
}

const isError = (item: StepItem | undefined) => !!item && "one" in item && item.one.kind === "error";

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** A command from where it does something: past what it exports and `cd`s. */
const pastSetup = (command: string) =>
  named(command).replace(/^\s*(?:(?:export(?:\s+\w+=(?:"[^"]*"|'[^']*'|[^\s;&"']*))+|cd\s+(?:"[^"]*"|'[^']*'|[^\s;&]+))\s*(?:;|&&|\n)\s*)+(?=\S)/, "");

/** CodeNib's own command that measures a kernel, without where it is kept. */
const named = (command: string) => command.replace(/\S+ -I \S*\/tune\/cli\.py(?=\s|$)/g, "tune");

/** A command the agent ran, coloured as in an editor. */
function Command({ text }: { text: string }) {
  const html = useMemo(() => highlightCommand(named(text)), [text]);
  return <Coloured className="mono hljs tp-command" html={html} />;
}

/** The connection dropped: said while it lasts, and in passing afterwards. One
 *  that was back at once leaves nothing to read. */
function StepWait({ e, live, ended }: { e: TaskEvent; live: boolean; ended: boolean }) {
  if (!live && !ended && passedAtOnce(e.text)) return null;
  const asleep = /was asleep/.test(e.text ?? "");
  return (
    <li className="tp-wait" data-live={live ? "yes" : "no"} role={live ? "status" : undefined}>
      {live ? <LoaderCircle className="spin" aria-hidden="true" /> : <WifiOff aria-hidden="true" />}
      <span>
        {live || ended
          ? e.text
          : asleep
            ? "This computer was asleep for a while; the agent carried on when it woke"
            : "The connection dropped for a moment; it carried on by itself"}
      </span>
    </li>
  );
}

/** Pictures the agent looked at: the person sees what it saw. */
function StepLooked({ events }: { events: TaskEvent[] }) {
  const place = useContext(TalkPlace);
  if (!place) return null;
  return (
    <li className="tp-looked">
      <span className="pics">
        {events.map((e) => (
          <Picture key={e.seq} repo={place.repo} task={place.task} name={e.picture ?? ""} label={e.path} />
        ))}
      </span>
    </li>
  );
}

function StepRow({ e, onPage }: { e: TaskEvent; onPage: (page: string) => void }) {
  const docs = (e.pages ?? []).filter((p) => isDocPage(p.id));
  // A search comes as a read: "grep needle", or its own words from an agent
  // that tells a title. What was looked for is said, and not the tool's name.
  const text = e.kind === "read" ? (e.text ?? "") : "";
  const sought = /^(?:grep|glob) ([\s\S]+)/.exec(text)?.[1];
  const verb = sought ? "Searched for" : text === "list" ? "Listed" : text && !e.path ? "" : (VERBS[e.kind] ?? e.kind);
  return (
    <li className="tp-event" data-kind={e.kind}>
      <span className="tp-icon" aria-hidden="true">
        {ICONS[e.kind] ?? <MessageSquare />}
      </span>
      <span className="tp-what">
        {verb && <span className="tp-verb">{verb} </span>}
        {sought && <span className="mono">{sought}</span>}
        {sought && e.path && <span className="tp-verb"> in </span>}
        {e.path && <span className="mono">{e.path}</span>}
        {e.command && <Command text={e.command} />}
        {e.text && !e.path && !e.command && !sought && <span className="tp-text">{e.text}</span>}
        {docs.length > 0 && (
          <span className="tp-pages">
            {docs.slice(0, 3).map((p) => (
              <button key={p.id} type="button" className="cb-chip" onClick={() => onPage(p.id)} title="A document about this file">
                <FileText aria-hidden="true" />
                {p.title}
              </button>
            ))}
          </span>
        )}
      </span>
    </li>
  );
}

/** An edit with this many lines of diff or fewer shows them at once. */
const SHORT_DIFF = 16;

function hunksOf(path: string, diff: string): { header: string; lines: string[]; path: string }[] {
  const hunks: { header: string; lines: string[]; path: string }[] = [];
  for (const line of diff.split("\n")) {
    if (line.startsWith("@@ ")) hunks.push({ header: line, lines: [], path });
    else hunks[hunks.length - 1]?.lines.push(line);
  }
  return hunks;
}

/** How long a command took, when that was long enough to notice. */
function lasted(from: string, to: string): string {
  const s = Math.round((Date.parse(to) - Date.parse(from)) / 1000);
  if (!(s >= 1)) return "";
  return secondsSay(s);
}

/** One command or edit on a line of its own; opened, it shows what the
 *  command printed or the lines the edit changed. */
function ToolStep({ e, result, live }: { e: TaskEvent; result?: TaskEvent; live: boolean }) {
  const edit = e.kind === "edit";
  const diff = result?.diff ?? e.diff ?? "";
  const hunks = useMemo(() => (diff ? hunksOf(e.path ?? "", diff) : []), [diff, e.path]);
  const lines = hunks.flatMap((h) => h.lines);
  const [chosen, setChosen] = useState<boolean | null>(null);
  const open = chosen ?? (hunks.length > 0 && lines.length <= SHORT_DIFF);
  const failed = !!result?.exit;
  const more = hunks.length > 0 || !!result;
  const added = lines.filter((l) => l[0] === "+").length;
  const removed = lines.filter((l) => l[0] === "-").length;
  const toggle = () => setChosen(!open);
  const took = !edit && result ? lasted(e.at, result.at) : "";
  return (
    <div className="tp-tool" data-seq={e.seq} data-kind={e.kind} data-open={open && more ? "yes" : "no"}>
      <div className="tp-tool-head">
        <span className="tp-icon" aria-hidden="true">
          {live && !result && e.call ? <LoaderCircle className="spin" /> : ICONS[e.kind]}
        </span>
        {edit ? (
          <span className="mono tp-tool-path">{e.path}</span>
        ) : (
          <button type="button" className="tp-tool-command" onClick={toggle} disabled={!more} aria-expanded={open}>
            <Command text={e.command ?? ""} />
          </button>
        )}
        {(added > 0 || removed > 0) && (
          <span className="tp-tool-count">
            {(added > 0 || !removed) && <span className="is-add">+{added}</span>}{" "}
            {removed > 0 && <span className="is-del">−{removed}</span>}
          </span>
        )}
        {took && <span className="tp-tool-took">{took}</span>}
        {failed && (edit ? <span className="tp-tool-bad">not made</span> : <span className="tp-tool-exit">{`exit ${result.exit}`}</span>)}
        {more && (
          <button
            type="button"
            className="tp-tool-more"
            onClick={toggle}
            aria-expanded={open}
            aria-label={edit ? "What it changed" : "What it printed"}
          >
            <ChevronRight className="tp-group-chev" aria-hidden="true" />
          </button>
        )}
      </div>
      {open && more && (
        <div className="tp-tool-body">
          {hunks.length > 0 ? (
            hunks.map((h, i) => <HunkDiff key={i} hunk={h} />)
          ) : (
            <ToolOutput output={result?.output ?? ""} />
          )}
        </div>
      )}
    </div>
  );
}

/** A command the person ran from the reply box. It is drawn as the agent's
 *  own are, with a $ in the margin for who ran it; the last one is open. */
function OwnRun({ run, last }: { run: Run; last: boolean }) {
  const [chosen, setChosen] = useState<boolean | null>(null);
  const open = chosen ?? last;
  const toggle = () => setChosen(!open);
  return (
    <div className="tp-tool tv-run" data-kind="run" data-open={open ? "yes" : "no"}>
      <div className="tp-tool-head">
        <span className="tp-icon mono" aria-hidden="true">
          $
        </span>
        <button type="button" className="tp-tool-command" onClick={toggle} aria-expanded={open}>
          <Command text={run.command} />
        </button>
        {run.seconds >= 1 && <span className="tp-tool-took">{secondsSay(Math.round(run.seconds))}</span>}
        {run.timed_out ? <span className="tp-tool-bad">stopped after 2 min</span> : !!run.exit && <span className="tp-tool-exit">{`exit ${run.exit}`}</span>}
        <button type="button" className="tp-tool-more" onClick={toggle} aria-expanded={open} aria-label="What it printed">
          <ChevronRight className="tp-group-chev" aria-hidden="true" />
        </button>
      </div>
      {open && (
        <div className="tp-tool-body">
          <ToolOutput output={(run.truncated ? "…\n" : "") + run.output} />
        </div>
      )}
    </div>
  );
}

/** "Read 4 files, searched 2 times, ran 3 commands", for steps in a row. */
function saidOf(steps: TaskEvent[], results: Map<number, TaskEvent>): string {
  const reads = steps.filter((e) => e.kind === "read");
  const files = new Set(reads.filter((e) => !e.text).map((e) => e.path)).size;
  const searches = reads.filter((e) => e.text).length;
  const flows = steps.filter(isWorkflow).length;
  const handed = steps.filter(isSubagent).length - flows;
  const runs = steps.filter((e) => e.kind === "run" && !isSubagent(e));
  const failed = runs.filter((e) => results.get(e.seq)?.exit).length;
  const said = [
    files && `read ${plural(files, "file", "files")}`,
    searches && `searched ${plural(searches, "time", "times")}`,
    runs.length && `ran ${plural(runs.length, "command", "commands")}${failed ? ` (${failed}\u00a0failed)` : ""}`,
    handed && `used ${plural(handed, "subagent", "subagents")}`,
    flows && `ran ${plural(flows, "workflow", "workflows")}`,
  ]
    .filter(Boolean)
    .join(", ");
  return said[0].toUpperCase() + said.slice(1);
}

/** "Edited 2 files, read 4 files, ran 3 commands", for a turn folded away. */
function foldedSays(steps: TaskEvent[], results: Map<number, TaskEvent>): string {
  const files = new Set(steps.filter((e) => e.kind === "edit").map((e) => e.path)).size;
  const quiet = steps.filter((e) => e.kind !== "edit");
  const rest = quiet.length ? saidOf(quiet, results) : "";
  if (!files) return rest || "What it said on the way";
  return `Edited ${plural(files, "file", "files")}${rest ? `, ${rest[0].toLowerCase()}${rest.slice(1)}` : ""}`;
}

/** Reads, searches and commands in a row: one line, opened for each of them. */
function QuietSteps({
  steps,
  results,
  live,
  onPage,
}: {
  steps: TaskEvent[];
  results: Map<number, TaskEvent>;
  live: boolean;
  onPage: (page: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const one = (e: TaskEvent) =>
    e.kind === "read" ? (
      <ol key={e.seq} className="tp-reads">
        <StepRow e={e} onPage={onPage} />
      </ol>
    ) : (
      <ToolStep key={e.seq} e={e} result={results.get(e.seq)} live={live} />
    );
  if (steps.length === 1) return one(steps[0]);
  // A command that still runs is not one it "ran": it has a line of its own.
  const under = live ? steps.filter((e) => e.kind === "run" && e.call && !results.has(e.seq)) : [];
  const over = under.length ? steps.filter((e) => !under.includes(e)) : steps;
  if (over.length < 2) return <>{steps.map(one)}</>;
  const current = steps[steps.length - 1];
  return (
    <>
    <div className="tp-group" data-open={open ? "yes" : "no"}>
      <button type="button" className="tp-group-head" onClick={() => setOpen((o) => !o)} aria-expanded={open}>
        <span className="tp-group-what">{saidOf(over, results)}</span>
        {live && !open && !under.length && <span className="tp-group-live mono">{current.command ? pastSetup(current.command) : (current.path ?? current.text)}</span>}
        <ChevronRight className="tp-group-chev" aria-hidden="true" />
      </button>
      {open && <div className="tp-group-steps">{over.map(one)}</div>}
    </div>
    {under.map(one)}
    </>
  );
}

/** What a line that stands for a subagent needs: every step of the log, where
 *  the run under way began, and the way into the subagent's own. */
const Subagents = createContext<{ all: TaskEvent[]; asks: TaskEvent[]; running: boolean; began: number; open: (call: string) => void } | null>(null);

/** How a subagent stands: at work, done, failed, or cut off with its agent. */
function subagentSays(e: TaskEvent, steps: TaskEvent[], result: TaskEvent | undefined, running: boolean) {
  const own = ownSteps(steps);
  const tools = own.filter((s) => TOOL_KINDS.has(s.kind));
  const last = tools[tools.length - 1];
  const did = tools.length ? foldedSays(tools, resultsOf(own)) : "";
  const live = running && !result;
  if (isWorkflow(e))
    return {
      live,
      now: "",
      did: workflowSays(own, live),
      took: result ? lasted(e.at, result.at) : "",
      bad: result?.exit ? "failed" : !result && !running ? "did not finish" : "",
    };
  return {
    live,
    now: live && last ? (isSubagent(last) ? subagentName(last) : last.command ? pastSetup(last.command) : (last.path ?? last.text ?? "")) : "",
    did: live ? did || "Reading the request" : did || (result ? "Answered" : ""),
    took: result ? lasted(e.at, result.at) : "",
    bad: result?.exit ? "failed" : !result && !running ? "did not finish" : "",
  };
}

/** What a row says beside its name. */
const Beside = ({ code, title, children }: { code?: boolean; title?: string; children: ReactNode }) => (
  <span className={code ? "tp-handed-did mono" : "tp-handed-did"} title={title}>
    <span>{children}</span>
  </span>
);

/** Work handed to a subagent: one line that opens all it did. */
function SubagentStep({ e, result }: { e: TaskEvent; result?: TaskEvent }) {
  const at = useContext(Subagents);
  const steps = useMemo(() => stepsWithin(at?.all ?? [], e.call), [at?.all, e.call]);
  const says = subagentSays(e, steps, result, !!at?.running && e.seq > at.began);
  const there = steps.length > 0 || !!result?.output || !!e.text;
  // One that waits for the person's word has not started.
  const waits = says.live && !steps.length && isWorkflow(e) && !!at?.asks.some((ask) => ask.command === e.command);
  const did = waits ? "Waits for your OK" : says.did;
  return (
    <button
      type="button"
      className="tp-handed"
      data-seq={e.seq}
      data-live={says.live ? "yes" : "no"}
      disabled={!there || !at || !e.call}
      onClick={() => at?.open(e.call!)}
    >
      {isWorkflow(e) ? <Workflow className="tp-handed-mark" aria-label="Workflow" /> : <Split className="tp-handed-mark" aria-label="Subagent" />}
      <span className="tp-handed-name">{subagentName(e)}</span>
      {says.bad && <span className="tp-tool-bad">{says.bad}</span>}
      {says.now ? <Beside code>{says.now}</Beside> : did && <Beside>{did}</Beside>}
      {says.took && <span className="tp-tool-took">{says.took}</span>}
      {there && <ChevronRight className="tp-group-chev" aria-hidden="true" />}
    </button>
  );
}

/** The agent a thread was handed to, by the name the call gave it. */
const handedTo = (name = "") => (/codex/i.test(name) ? "codex" : /antigravity|agy/i.test(name) ? "antigravity" : "");

/** What CodeNib did for the person in a project: the thread it is about, how
 *  that stands now, and the way into it. */
function AppStepRow({ e, result }: { e: TaskEvent; result?: TaskEvent }) {
  const { repos, data, go, refreshNotes } = useStore();
  const step = useMemo(() => appStep(e, result), [e, result]);
  const at = useContext(Subagents);
  const live = !!at?.running && e.seq > at.began && !result;
  // A thread just started in another project is not in this window yet.
  const lost = step.refs
    .filter((ref) => !threadNamed(repos, data, ref.project, ref.id))
    .flatMap((ref) => projectsNamed(repos, ref.project))
    .filter((repo) => repo.status === "ready")
    .map((repo) => repo.path)
    .join("\n");
  useEffect(() => {
    if (lost) for (const path of new Set(lost.split("\n"))) void refreshNotes(path);
  }, [lost, refreshNotes]);
  const failed = result?.exit ? step.said || "failed" : "";
  const plain = (name: string, does: ReactNode, onOpen?: () => void) => (
    <button key={name} type="button" className="tp-handed" data-seq={e.seq} data-live={live ? "yes" : "no"} disabled={!onOpen} onClick={onOpen}>
      <Waypoints className="tp-handed-mark" aria-hidden="true" />
      <span className="tp-app-verb">{step.verb}</span>
      {does}
      {failed && <Beside title={failed}>{failed}</Beside>}
      {onOpen && <ChevronRight className="tp-group-chev" aria-hidden="true" />}
    </button>
  );
  const threads = step.refs.map((ref) => ({ ref, found: threadNamed(repos, data, ref.project, ref.id) }));
  if (!threads.length) {
    const what = step.tool === "start_thread" ? step.given.request : step.tool === "open_project" ? step.given.folder : "";
    return plain(e.command!, what ? <span className="tp-handed-name">{what}</span> : null);
  }
  return (
    <>
      {threads.map(({ ref, found }) => {
        if (!found) return plain(ref.id, <span className="tp-handed-name mono">{`${ref.project}#${ref.id}`}</span>);
        const { repo, task } = found;
        const annotations = data[repo.path]?.notes?.annotations ?? [];
        return plain(
          ref.id,
          <>
            <span className="tp-handed-name">{taskTitle(task, annotations)}</span>
            <Beside>
              {agentName((step.tool === "hand_over_thread" && handedTo(step.given.agent)) || task.agent)} in {repo.name.split("/").pop()}
            </Beside>
            <StatusMark status={taskNeed(task, annotations)} />
          </>,
          () => go({ kind: "task", repo: repo.path, task: task.id }),
        );
      })}
    </>
  );
}

/** Where a task's page puts its actions: the title bar above it. */
export const TaskTools = createContext<HTMLElement | null>(null);

/** What the agent did between two things it said. Its edits show, since they
 *  are the work; what it read and ran to get there is a line in passing. The
 *  steps come in a new list with each one added: the same ones stay as drawn. */
const ToolSteps = memo(function ToolSteps({
  tools,
  results,
  live,
  onPage,
}: {
  tools: TaskEvent[];
  results: Map<number, TaskEvent>;
  live: boolean;
  onPage: (page: string) => void;
}) {
  if (tools.some((e) => e.phase))
    return (
      <li className="tp-tools">
        {byPhase(tools).map(({ phase, steps }) => (
          <section key={phase} className="tp-phase" aria-label={phase || undefined}>
            {phase && <h4>{phase}</h4>}
            {steps.map((e) => (
              <SubagentStep key={e.seq} e={e} result={results.get(e.seq)} />
            ))}
          </section>
        ))}
      </li>
    );
  const rows: TaskEvent[][] = [];
  for (const e of tools) {
    const last = rows[rows.length - 1];
    const alone = (s: TaskEvent) => s.kind === "edit" || isSubagent(s) || isAppStep(s);
    if (last && !alone(e) && !alone(last[0])) last.push(e);
    else rows.push([e]);
  }
  return (
    <li className="tp-tools">
      {rows.map((row, i) =>
        isSubagent(row[0]) ? (
          <SubagentStep key={row[0].seq} e={row[0]} result={results.get(row[0].seq)} />
        ) : isAppStep(row[0]) ? (
          <AppStepRow key={row[0].seq} e={row[0]} result={results.get(row[0].seq)} />
        ) : row[0].kind === "edit" ? (
          <ToolStep key={row[0].seq} e={row[0]} result={results.get(row[0].seq)} live={live} />
        ) : (
          <QuietSteps key={row[0].seq} steps={row} results={results} live={live && i === rows.length - 1} onPage={onPage} />
        ),
      )}
    </li>
  );
}, (was, now) =>
  was.live === now.live &&
  was.onPage === now.onPage &&
  was.tools.length === now.tools.length &&
  was.tools.every((e, i) => e === now.tools[i] && was.results.get(e.seq) === now.results.get(e.seq)));

/** What the agent said, in full: a log is read top to bottom, as in a
 *  terminal session, so nothing is folded behind "Show all". */
const StepSay = memo(function StepSay({
  e,
  findFile,
  onGoOn,
  forkAt,
  onFork,
}: {
  e: TaskEvent;
  findFile?: FindFile;
  onGoOn?: () => void;
  /** The message a fork from here starts after; without one there is none. */
  forkAt?: string;
  onFork: (message: string) => void;
}) {
  const { about, words: text } = splitAbout((e.text ?? "").trim());
  // The person's own doing, so not told as a fault.
  if (e.kind === "error" && text === STOPPED)
    return (
      <li className="tp-say" data-kind="stopped">
        <p className="tp-say-text">Stopped</p>
      </li>
    );
  return (
    <li className="tp-say" data-kind={e.kind} data-turn={e.kind === "you" ? e.seq : undefined}>
      {e.kind === "you" && <FoldMark turn={e.seq} />}
      {e.kind === "you" && <span className="tp-say-who">You</span>}
      {e.kind === "you" && e.name && <span className="tp-say-by">sent through {e.name === "codenib app" ? "CodeNib" : e.name}</span>}
      {about && <span className="ag-about mono">{about}</span>}
      {e.kind === "error" && <span className="tp-say-who">Failed</span>}
      {e.kind === "result" && <span className="tp-say-who">Done</span>}
      {e.kind === "text" || e.kind === "result" ? (
        <div className="tp-say-text note-md">
          <Markdown text={linkThreads(text)} findFile={findFile} />
        </div>
      ) : e.kind === "you" ? (
        <Said text={text} />
      ) : (
        <p className="tp-say-text">{text}</p>
      )}
      {onGoOn && (
        <Button size="sm" variant="outline" className="tp-go-on" onClick={onGoOn}>
          Go on from here
        </Button>
      )}
      {forkAt && (
        <button type="button" className="tp-fork" title="Start a new task from here; this one stays as it is" aria-label="Fork from here" onClick={() => onFork(forkAt)}>
          <GitFork />
        </button>
      )}
    </li>
  );
});

/** Unfinished Markdown with its last inline code or bold ended, so half of
 *  one does not show its marks and then change shape. */
function closed(text: string): string {
  if ((text.match(/^\s*```/gm)?.length ?? 0) % 2) return text; // inside a code block
  const last = text.slice(text.lastIndexOf("\n") + 1);
  if (/[`*]$/.test(last)) text = text.replace(/[`*]+$/, "");
  const line = text.slice(text.lastIndexOf("\n") + 1);
  if ((line.match(/`/g)?.length ?? 0) % 2) return text + "`";
  return (line.match(/\*\*/g)?.length ?? 0) % 2 ? text + "**" : text;
}

/** What the agent is saying right now. Words come in batches, a few a second;
 *  they are let out evenly, so the text runs instead of jumping. */
function StepSaying({ text, findFile, onGrow }: { text: string; findFile?: FindFile; onGrow: () => void }) {
  const [shown, setShown] = useState(() =>
    window.matchMedia("(prefers-reduced-motion: reduce)").matches ? Infinity : 0,
  );
  const target = useRef(text);
  // Another paragraph: start over.
  if (!text.startsWith(target.current.slice(0, 40)) && shown !== Infinity && shown > 0) setShown(0);
  target.current = text;
  useEffect(() => {
    const timer = window.setInterval(() => {
      setShown((n) => {
        const left = target.current.length - n;
        return left <= 0 ? n : n + Math.max(2, Math.ceil(left / 8));
      });
    }, 33);
    return () => window.clearInterval(timer);
  }, []);
  useEffect(onGrow, [shown, onGrow]);
  return (
    <li className="tp-say is-saying" data-kind="text" aria-busy="true">
      <div className="tp-say-text note-md">
        <Markdown text={closed(text.slice(0, shown))} findFile={findFile} />
      </div>
    </li>
  );
}

/** How far down each conversation was read: opening a file from it, or
 *  coming back, shows the same lines in the same place. */
interface ReadTo {
  top: number;
  end: boolean;
  width: number;
  height: number;
  /** The step at the top, and how far it stood from the edge as the person left
   *  it: read again each time it was put back, parts of a pixel added up. */
  step: number;
  off: number;
  /** What lies below the window, while the whole of the box at the end is in
   *  sight: that one stays there as the window changes its size. */
  under: number | null;
}
const readTo = new Map<string, ReadTo>();
const underBox = (el: HTMLElement) => {
  const box = el.querySelector(".tv-box")?.getBoundingClientRect();
  const { top, bottom } = el.getBoundingClientRect();
  return box && box.top >= top && box.bottom <= bottom ? el.scrollHeight - el.scrollTop - el.clientHeight : null;
};
const atTop = (el: HTMLElement) => {
  const edge = el.getBoundingClientRect().top;
  const step = Math.max(0, [...el.children].findIndex((x) => x.getBoundingClientRect().bottom > edge));
  return { step, off: (el.children[step]?.getBoundingClientRect().top ?? edge) - edge };
};

export function StepList({
  events: all,
  saying = "",
  doing = null,
  missing,
  running,
  onPage,
  className,
  waiting,
  since,
  lead,
  first,
  reading = false,
  findFile,
  onGoOn,
  turns,
  onForkAt,
  tail,
  acted,
  taskId = "",
  agent,
  onAnswer,
  onStop,
  ofSubagent,
  seekIn = taskId,
  inside: opened,
  onInside,
}: {
  /** Its subagents' steps among them: each opens as a list of its own. */
  events: TaskEvent[];
  /** What the agent is in the middle of saying. */
  saying?: string;
  /** What it does at this moment, where CodeNib tells. */
  doing?: DoingNow | null;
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
  /** The words the task began with. */
  first?: string;
  /** The steps are being asked for: there may well be some. */
  reading?: boolean;
  /** Finds the files its words name, so they show as links. */
  findFile?: FindFile;
  /** Have a run that failed go on where it stopped. */
  onGoOn?: () => void;
  /** Where each turn ended, for a fork to start there. */
  turns?: Task["turns"];
  onForkAt?: (message: string) => void;
  /** What comes after the last step, such as the line to write on. */
  tail?: React.ReactNode;
  /** The last that the person did there themselves, such as a command: the
   *  list goes to its end for it, as for words they send. */
  acted?: unknown;
  /** The task shown, for a page opened at one of its steps. */
  taskId?: string;
  agent?: string;
  /** Tells a waiting agent whether it may. */
  onAnswer?: Answer;
  /** Stops the agent, from where it asks. */
  onStop?: () => void;
  /** These are one subagent's own steps. */
  ofSubagent?: boolean;
  /** The task whose steps these are, for a subagent's list. */
  seekIn?: string;
  /** The subagent whose steps show instead, where the screen keeps that; else
   *  the list does. */
  inside?: string | null;
  onInside?: (call: string | null) => void;
}) {
  const events = useMemo(() => ownSteps(all), [all]);
  const [entered, setEntered] = useState<string | null>(null);
  useEffect(() => setEntered(null), [taskId, seekIn]);
  const inside = onInside ? (opened ?? null) : entered;
  const enter = useRef(onInside);
  enter.current = onInside;
  const setInside = useCallback((call: string | null) => (enter.current ?? setEntered)(call), []);
  const listRef = useRef<HTMLOListElement>(null);
  const stick = useRef(true);
  /** Where it was put back to, until the person moves it. Close to the end there,
   *  it does not go on to the end: that may not all have come yet. */
  const held = useRef(NaN);
  const isHeld = (el: HTMLElement) => Math.abs(el.scrollTop - held.current) < 1;
  const atEnd = (el: HTMLElement) => !isHeld(el) && el.scrollHeight - el.scrollTop - el.clientHeight < 24;
  const back = useRef(readTo.get(taskId));
  useLayoutEffect(() => {
    if (!back.current || !listRef.current) return;
    listRef.current.scrollTop = back.current.top;
    // The page and the panel beside a file end differently. If the reply box
    // takes focus before the first resize, keep the step being read, not the
    // other view's distance to the bottom. The size observer measures this
    // box for subsequent resizes.
    back.current.under = null;
    // One that fit whole, and is at rest, stays at its top.
    stick.current = back.current.end && (running || back.current.top > 0);
    if (!stick.current) held.current = listRef.current.scrollTop;
  }, []);
  /** How high the steps stood when they were last looked at. */
  const high = useRef(0);
  /** Where it was last put, and when the person last moved it themselves: by
   *  wheel, touch, key or its scrollbar. Their scroll is told a frame late, and
   *  what is drawn before that must not take them back. */
  const put = useRef(0);
  const moved = useRef(-Infinity);
  /** The same, but for a wheel that turns down: that one leaves no end. */
  const movedUp = useRef(-Infinity);
  const byHand = (up = true) => {
    moved.current = performance.now();
    held.current = NaN;
    if (up) movedUp.current = moved.current;
  };
  const justMoved = useCallback(() => performance.now() - moved.current < 400, []);
  const justLeft = useCallback(() => performance.now() - movedUp.current < 400, []);
  const works = useRef(running);
  works.current = running;
  /** Nothing of one at rest is out of sight but the room below its last line.
   *  What comes late there, or lines that break elsewhere beside a file, must
   *  not push up the words being read. */
  const inSight = (el: HTMLElement) =>
    !works.current && el.scrollTop < 1 && (el.lastElementChild?.getBoundingClientRect().bottom ?? 0) <= el.getBoundingClientRect().bottom;
  const toEnd = useCallback(() => {
    const el = listRef.current;
    if (!el) return;
    if (justLeft() && el.scrollTop < put.current - 1 && el.scrollHeight >= high.current) {
      stick.current = false;
      return;
    }
    high.current = el.scrollHeight;
    if (!inSight(el)) el.scrollTop = el.scrollHeight;
    put.current = el.scrollTop;
    held.current = NaN;
  }, []);
  const bare = missing && events.length === 0;
  const settle = useLongList(listRef, justMoved, bare);
  // Where a file beside it changes its width, its lines break elsewhere; the
  // step that was at the top stays there. The box that is written in stays in
  // sight instead, also in a window that is made less tall. This comes before
  // anything asks whether the list stands at its end: a shorter one is cut to
  // its end by the browser, and would be taken there for good.
  useLayoutEffect(() => {
    const el = listRef.current;
    if (!el || !taskId) return;
    const inBox = (was: ReadTo) => was.under !== null && !!el.querySelector(".tv-box")?.contains(document.activeElement);
    const keep = (was: ReadTo) => {
      const step = el.children[was.step] as HTMLElement | undefined;
      if (stick.current) {
        if (!inSight(el)) el.scrollTop = el.scrollHeight;
        return;
      }
      if (inBox(was)) {
        el.scrollTop = el.scrollHeight - el.clientHeight - was.under!;
        Object.assign(was, atTop(el));
      } else if (step) scrollOn(el, step.getBoundingClientRect().top - el.getBoundingClientRect().top - was.off);
      held.current = el.scrollTop;
    };
    // While an edge is dragged only the steps near the window break their lines
    // anew; the others keep their height until it is let go.
    let resting: HTMLElement[] = [];
    const rest = () => {
      if (el.dataset.long) return; // those are left out as it is
      const view = el.getBoundingClientRect();
      const far = ([...el.children] as HTMLElement[])
        .map((step) => ({ step, at: step.getBoundingClientRect() }))
        .filter(({ at }) => at.bottom < view.top - view.height || at.top > view.bottom + view.height);
      for (const { step, at } of far) {
        step.style.contentVisibility = "hidden";
        step.style.containIntrinsicSize = `auto ${at.height}px`;
      }
      resting = far.map(({ step }) => step);
    };
    const wake = () => {
      if (!resting.length) return;
      for (const step of resting) step.style.contentVisibility = step.style.containIntrinsicSize = "";
      resting = [];
      const was = readTo.get(taskId);
      if (was) keep(was);
    };
    const watch = new ResizeObserver(() => {
      const was = readTo.get(taskId);
      if (!was || (was.width === el.clientWidth && was.height === el.clientHeight)) return;
      const rewrapped = was.width !== el.clientWidth;
      [was.width, was.height] = [el.clientWidth, el.clientHeight];
      if (!resting.length && document.documentElement.classList.contains("is-resizing")) rest();
      if (rewrapped || inBox(was)) keep(was);
    });
    watch.observe(el);
    window.addEventListener("pointerup", wake);
    window.addEventListener("pointercancel", wake);
    return () => {
      watch.disconnect();
      window.removeEventListener("pointerup", wake);
      window.removeEventListener("pointercancel", wake);
    };
  }, [bare, taskId]);
  // At the end it stays at the end, whatever there folds, grows or comes late:
  // the box the person writes in does not slip out of the window.
  useLayoutEffect(() => {
    if (stick.current) toEnd();
  });
  useLayoutEffect(() => {
    const el = listRef.current;
    if (!el) return;
    const sizes = new ResizeObserver(() => {
      if (stick.current) return toEnd();
      high.current = el.scrollHeight;
      stick.current = el.scrollTop > 0 && atEnd(el);
      // No scroll tells of these: a step that grew may have pushed the box out of
      // the window, and a conversation that fits whole has it in sight, which one
      // beside a file, where it was seen last, had not.
      const was = readTo.get(taskId);
      if (was) was.under = underBox(el);
    });
    // By its border box, so that a step's own padding counts as it growing.
    const watch = (step: Element) => sizes.observe(step, { box: "border-box" });
    const steps = new MutationObserver((changes) => {
      for (const change of changes) {
        for (const gone of change.removedNodes) if (gone instanceof Element) sizes.unobserve(gone);
        for (const come of change.addedNodes) if (come instanceof Element) watch(come);
      }
    });
    sizes.observe(el);
    for (const step of el.children) watch(step);
    steps.observe(el, { childList: true });
    return () => {
      sizes.disconnect();
      steps.disconnect();
    };
  }, [bare, toEnd, taskId]);
  const { folded } = useTalkPlan(taskId);
  const said = useMemo(() => [0, ...events.filter((e) => e.kind === "you").map((e) => e.seq)], [events]);
  const turnOf = (seq: number) => said.filter((s) => s <= seq).pop() ?? 0;
  /** The turns folded away. One still going on shows its steps. */
  const away = useMemo(() => new Set([...folded].filter((t) => taskId && !(running && t === said[said.length - 1]))), [folded, running, said, taskId]);
  const mine = (turn: number) => listRef.current?.querySelector<HTMLElement>(`:scope > [data-turn="${turn}"]`);
  // The message at the pointer stays there while what followed it goes.
  const anchor = useRef<{ turn: number; top: number } | null>(null);
  useLayoutEffect(() => {
    const was = anchor.current;
    const el = listRef.current;
    anchor.current = null;
    if (!was || !el) return;
    scrollOn(el, (mine(was.turn)?.getBoundingClientRect().top ?? was.top) - was.top);
  }, [away]);
  /** Where a jump scrolled to: while it stays there its message is the one
   *  being read, however late the browser says that it scrolled. */
  const jumped = useRef<number | null>(null);
  const jump = (turn: number) => {
    const el = listRef.current;
    const to = mine(turn);
    if (!el || !to) return;
    stick.current = false;
    const there = () => void (el.scrollTop += to.getBoundingClientRect().top - el.getBoundingClientRect().top - 16);
    there();
    settle();
    there();
    jumped.current = el.scrollTop;
    readingAt(taskId, turn);
    to.animate?.([{ backgroundColor: "color-mix(in oklab, var(--nib) 16%, transparent)" }, { backgroundColor: "transparent" }], 700);
  };
  const tellHead = useRef(() => {});
  /** Which message is being read, once its steps have moved. */
  const mark = () => {
    const el = listRef.current;
    if (!el || !taskId) return;
    if (jumped.current !== null && Math.abs(el.scrollTop - jumped.current) < 1) return;
    jumped.current = null;
    const { top, height } = el.getBoundingClientRect();
    if (el.scrollHeight - el.scrollTop - el.clientHeight < 4 && el.scrollTop > 0) return readingAt(taskId, said[said.length - 1]);
    let at = 0;
    for (const step of el.querySelectorAll<HTMLElement>(":scope > [data-turn]")) {
      if (step.getBoundingClientRect().top > top + height * 0.3) break;
      at = Number(step.dataset.turn);
    }
    readingAt(taskId, at);
  };
  const keys = useRef({ jump, mark, said });
  keys.current = { jump, mark, said };
  useEffect(() => keys.current.mark(), [events, away, taskId]);
  useEffect(() => {
    if (!taskId) return;
    const go = (e: Event) => {
      const { task, turn } = (e as CustomEvent<{ task: string; turn: number }>).detail;
      if (task === taskId) keys.current.jump(turn);
    };
    const unfold = () => foldTurns(taskId, []);
    // ⇧⌘↑ and ⇧⌘↓: the message before and after. In a line with words the
    // same keys choose text.
    const press = (e: KeyboardEvent) => {
      if (!e.metaKey || !e.shiftKey || e.altKey || !["ArrowUp", "ArrowDown"].includes(e.key)) return;
      const box = e.target as HTMLInputElement;
      if ((box.matches?.("input, textarea") && box.value) || box.closest?.(".cm-editor, [role=dialog]")) return;
      const el = listRef.current;
      if (!el) return;
      e.preventDefault();
      const edge = el.getBoundingClientRect().top + 16;
      const tops = keys.current.said.map((t) => ({ t, top: el.querySelector(`:scope > [data-turn="${t}"]`)?.getBoundingClientRect().top ?? NaN }));
      const to = e.key === "ArrowUp" ? tops.filter((x) => x.top < edge - 4).pop() : tops.find((x) => x.top > edge + 4);
      if (to) keys.current.jump(to.t);
    };
    window.addEventListener("codenib:go-turn", go);
    window.addEventListener("codenib:unfold", unfold);
    window.addEventListener("keydown", press);
    return () => {
      window.removeEventListener("codenib:go-turn", go);
      window.removeEventListener("codenib:unfold", unfold);
      window.removeEventListener("keydown", press);
    };
  }, [taskId]);
  // Opened from a part of the change: show the step that wrote it.
  useEffect(() => {
    const asked = seekIn ? soughtIn(seekIn) : null;
    if (!asked || reading || !events.length) return;
    const seq = stepThatWrote(all, asked);
    // One of a subagent's: its own list goes on looking.
    const wrote = all.find((e) => e.seq === seq);
    const sub = wrote?.within ? startedBy(all, wrote) : null;
    if (sub) return setInside(sub);
    setInside(null);
    // Folded away: unfold it, and look again once it is there.
    const turn = seq === null ? 0 : turnOf(seq);
    if (seq !== null && away.has(turn)) return foldTurn(taskId, turn, false);
    const step = seq === null ? null : listRef.current?.querySelector<HTMLElement>(`[data-seq="${seq}"]`);
    soughtDone();
    if (!step) {
      toast("No single edit wrote this", { description: "A command may have, or later edits replaced it." });
      return;
    }
    stick.current = false;
    step.scrollIntoView({ block: "center" });
    settle();
    step.scrollIntoView({ block: "center" });
    step.dataset.sought = "yes";
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [taskId, seekIn, all, events, reading, away]);
  useEffect(() => {
    // The steps it came back to are where they were; only later ones move it.
    if (back.current && events.length) return void (back.current = undefined);
    // Follow new steps unless the person scrolled up to read.
    if (events[events.length - 1]?.kind === "you") {
      stick.current = true;
      moved.current = -Infinity;
    }
    if (stick.current) toEnd();
  }, [events, toEnd]);
  useEffect(() => {
    if (!acted) return;
    stick.current = true;
    moved.current = -Infinity;
    toEnd();
  }, [acted, toEnd]);
  const follow = useCallback(() => {
    if (stick.current) toEnd();
  }, [toEnd]);
  const items = useMemo(() => groupSteps(events), [events]);
  const offline = stillAway(doing);
  const results = useMemo(() => resultsOf(events), [events]);
  const answers = useMemo(() => answersOf(events), [events]);
  // What a folded turn keeps in sight: its answer, and what went wrong or
  // still waits. The rest is counted.
  const plan = useMemo(() => {
    const kept = new Set<StepItem>();
    const hidden = new Map<number, TaskEvent[]>();
    let turn = 0;
    let answer: StepItem | null = null;
    const steps = new Map<number, number>();
    for (const item of items) {
      const one = "one" in item ? item.one : null;
      if (one?.kind === "you") {
        if (answer) kept.add(answer);
        [turn, answer] = [one.seq, null];
        kept.add(item);
        continue;
      }
      if (one && (one.kind === "text" || one.kind === "result")) answer = item;
      if (one && (one.kind === "error" || (one.kind === "ask" && !answers.has(one.call ?? "")))) kept.add(item);
      const tools = "tools" in item ? item.tools : [];
      hidden.set(turn, [...(hidden.get(turn) ?? []), ...tools]);
      steps.set(turn, (steps.get(turn) ?? 0) + 1);
    }
    if (answer) kept.add(answer);
    return { kept, hidden, steps };
  }, [items, answers]);
  const folding = useMemo(
    () =>
      taskId
        ? {
            folded: away,
            can: (t: number) => (plan.steps.get(t) ?? 0) > 1 && !(running && t === said[said.length - 1]),
            fold: (t: number, m: Element) => {
              anchor.current = { turn: t, top: m.closest("[data-turn]")!.getBoundingClientRect().top };
              stick.current = false;
              foldTurn(taskId, t, !away.has(t));
            },
          }
        : null,
    [away, plan, running, said, taskId],
  );
  // Each message in a line, with what came of it, for the head and its list.
  const heads = useMemo(() => {
      const stops = new Set(events.filter((e) => e.kind === "error" && e.text === STOPPED).map((e) => said.filter((s) => s <= e.seq).pop()));
      return said.map((turn) => {
        const words = turn ? (events.find((e) => e.seq === turn)?.text ?? "") : (first ?? "");
        const steps = plan.hidden.get(turn) ?? [];
        return { turn, text: firstLine(words), did: running && turn === said[said.length - 1] ? "Working on it" : steps.length ? foldedSays(steps, results) : stops.has(turn) ? "Stopped" : "Answered" };
      });
    },
    [said, events, first, plan, results, running],
  );
  const rest = (turn: number) =>
    away.has(turn) && folding?.can(turn) ? (
      <li key={`rest-${turn}`} className="tp-rest">
        <button type="button" onClick={(e) => folding.fold(turn, mine(turn) ?? e.currentTarget)}>
          {foldedSays(plan.hidden.get(turn) ?? [], results)}
        </button>
      </li>
    ) : null;
  // The last thing said in each turn -> the message to fork after.
  const ends = useMemo(() => {
    const found = new Map<number, string>();
    let from = 0;
    for (const turn of turns ?? []) {
      const said = items.filter(
        (i) => "one" in i && (i.one.kind === "result" || i.one.kind === "text") && i.one.seq > from && i.one.seq <= turn.seq,
      );
      const last = said[said.length - 1];
      if (last && "one" in last) found.set(last.one.seq, turn.message);
      from = turn.seq;
    }
    return found;
  }, [items, turns]);
  // The steps are drawn again when one of them changes, not at each key in the
  // box under them: what they call is the same for the life of the list.
  const calls = useRef({ onPage, onGoOn, onForkAt, onAnswer });
  calls.current = { onPage, onGoOn, onForkAt, onAnswer };
  const told = useMemo(
    () => ({
      onPage: (page: string) => calls.current.onPage(page),
      onGoOn: () => calls.current.onGoOn?.(),
      onForkAt: (message: string) => calls.current.onForkAt?.(message),
      onAnswer: (async (...said) => calls.current.onAnswer?.(...said)) as Answer,
    }),
    [],
  );
  const began = useMemo(() => runBegan(events), [events]);
  // What waits for the person's word stands at the end, in the reply box's
  // place; a list that only tells of the task says it on a line.
  const open = useMemo(
    () => (running ? events.filter((e) => e.kind === "ask" && e.call && e.seq > began && !answers.has(e.call)) : []),
    [running, events, began, answers],
  );
  const nameOf = useMemo(() => new Map(all.filter((e) => e.call && isSubagent(e)).map((e) => [e.call!, subagentName(e)])), [all]);
  const handedOut = useMemo(() => ({ all, asks: open, running, began, open: setInside }), [all, open, running, began]);
  const [goesOn, forks, answerable] = [!!onGoOn, !!onForkAt, !!onAnswer];
  const rows = useMemo(() => {
    let within = 0;
    return items.map((item, i) => {
      if ("one" in item && item.one.kind === "you") within = item.one.seq;
      if (away.has(within) && folding?.can(within) && !plan.kept.has(item)) return null;
      const row = "tools" in item ? (
        <ToolSteps
          key={item.tools[0].seq}
          tools={item.tools}
          results={results}
          live={running && i === items.length - 1}
          onPage={told.onPage}
        />
      ) : "looked" in item ? (
        <StepLooked key={item.looked[0].seq} events={item.looked} />
      ) : item.one.kind === "ask" ? (
        answerable && open.includes(item.one) ? null : (
          <AskedLine key={item.one.seq} e={item.one} said={open.includes(item.one) ? "waits" : answers.get(item.one.call ?? "")} />
        )
      ) : item.one.kind === "wait" ? (
        <StepWait
          key={item.one.seq}
          e={item.one}
          live={running && offline && i === items.length - 1}
          ended={(!running && i === items.length - 1) || isError(items[i + 1])}
        />
      ) : item.one.kind === "agent" ? (
        <li key={item.one.seq} className="tp-took-over">
          <Bot aria-hidden="true" />
          {item.one.text} goes on from here
        </li>
      ) : item.one.kind === "letter" || item.one.kind === "sent" ? (
        <StepLetter key={item.one.seq} e={item.one} findFile={findFile} />
      ) : ["text", "you", "error", "result"].includes(item.one.kind) ? (
        <StepSay
          key={item.one.seq}
          e={item.one}
          findFile={findFile}
          forkAt={forks ? ends.get(item.one.seq) : undefined}
          onFork={told.onForkAt}
          onGoOn={goesOn && !running && i === items.length - 1 && item.one.kind === "error" && item.one.text !== STOPPED ? told.onGoOn : undefined}
        />
      ) : (
        <StepRow key={item.one.seq} e={item.one} onPage={told.onPage} />
      );
      return "one" in item && item.one.kind === "you" ? [row, rest(within)] : row;
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [items, results, answers, away, folding, plan, ends, running, offline, findFile, agent, told, goesOn, forks, answerable, open]);
  if (bare) {
    const none = "This CodeNib keeps no step-by-step record for tasks.";
    if (!tail) return <p className="tp-empty">{none}</p>;
    return (
      <ol className={cn("tp-events", className)}>
        <li className="tp-empty">{none}</li>
        <li className="tv-tail">{tail}</li>
      </ol>
    );
  }
  // A command still running says so on its own line.
  const asks = open.length > 0;
  const lastStep = events[events.length - 1];
  const atWork = events.some((e) => isSubagent(e) && e.seq > began && !results.has(e.seq));
  const busyStep = (!!lastStep?.call && lastStep.kind !== "out") || atWork;
  // One line at the end says what goes on, for as long as something does; a
  // question, or a connection that is still away, has a line of its own there.
  const waits = lastStep?.kind === "wait" && offline;
  const now = running && !asks && !waits ? doing : null;
  // One that another subagent started is opened inside that one's steps.
  const isOwn = (call: string | null) => (call ? events.find((e) => e.call === call && isSubagent(e)) : undefined);
  const sub = isOwn(inside) ?? (inside ? isOwn(startedBy(all, { within: inside } as TaskEvent)) : undefined);
  // What was sent along with the request is not yet a step of the agent's.
  const started = !!saying || events.some((e) => e.kind !== "given");
  return (
    <Subagents.Provider value={handedOut}>
    <Folding.Provider value={folding}>
    {taskId && !sub && <RunningHead list={listRef} tell={tellHead} turns={heads} onGo={jump} />}
    <ol
      className={cn("tp-events", className)}
      data-live={running ? "yes" : "no"}
      data-long={items.length >= LONG ? "yes" : undefined}
      ref={listRef}
      inert={!!sub}
      // Focused by Esc in the box, so the arrows and Page Up read on.
      tabIndex={-1}
      // What the person unfolds is read from its first line.
      onClickCapture={(ev) => {
        const at = ev.target as Element;
        if (ev.currentTarget.contains(at) && at.closest("[aria-expanded], summary") && !at.closest(".tv-box")) stick.current = false;
      }}
      onWheel={(ev) => byHand(ev.deltaY < 0)}
      onTouchMove={() => byHand()}
      onKeyDown={(ev) => {
        if (["ArrowUp", "PageUp", "Home"].includes(ev.key) && !(ev.target as Element).matches("textarea, input")) byHand();
      }}
      onPointerDown={(ev) => {
        if (ev.target === ev.currentTarget) byHand();
      }}
      onPointerMove={(ev) => {
        if (ev.buttons && ev.target === ev.currentTarget) byHand();
      }}
      onScroll={(ev) => {
        const el = ev.currentTarget;
        // A scroll the browser made for another size is not the person's.
        const was = readTo.get(taskId);
        const { width, height } = was ?? { width: el.clientWidth, height: el.clientHeight };
        if (width !== el.clientWidth || height !== el.clientHeight) return;
        const end = atEnd(el);
        // Steps that fold pull the list up before what follows them has grown:
        // that scroll is not the person's. Theirs counts even as steps grow.
        if (!end && stick.current && el.scrollHeight !== high.current && !justLeft()) return toEnd();
        high.current = el.scrollHeight;
        stick.current = end;
        if (!taskId) return;
        mark();
        tellHead.current();
        const { step, off } = was && isHeld(el) ? was : atTop(el);
        readTo.set(taskId, { top: el.scrollTop, end: stick.current, width, height, step, off, under: underBox(el) });
      }}
    >
      {lead}
      {rest(0)}
      {rows}
      {saying && <StepSaying text={saying} findFile={findFile} onGrow={follow} />}
      {!started && !now && reading && <li className="tp-empty late-in">Reading its steps…</li>}
      {!started && !now && !reading && (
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
            </>
          ) : (
            "No steps recorded."
          )}
        </li>
      )}
      {now && <DoingLine now={now} />}
      {running && started && !now && !saying && !busyStep && !asks && !waits && (
        <li className="tp-thinking">
          Working
          {runSince(events, events[0]?.at) && <Quiet since={events[events.length - 1].at} />}
        </li>
      )}
      {answerable && asks && (
        <AskBox
          asks={open}
          agent={agent}
          nameOf={(e) => (e.within ? nameOf.get(e.within) : ofSubagent ? "" : undefined)}
          answer={told.onAnswer}
          onStop={onStop}
        >
          {(e) =>
            e.diff ? (
              hunksOf(e.path ?? "", e.diff).map((h, n, all) => <HunkDiff key={n} hunk={h} bare={all.length === 1} />)
            ) : isWorkflow(e) ? (
              <pre className="tp-output">{e.text}</pre>
            ) : (
              <pre className="tp-output">
                <Command text={e.command ?? ""} />
              </pre>
            )
          }
        </AskBox>
      )}
      {tail && <li className="tv-tail">{tail}</li>}
    </ol>
    {/* After the steps it lies over: it is placed by where they are. */}
    {sub && (
      <SubagentWork
        key={sub.call}
        over={listRef}
        e={sub}
        all={all}
        result={results.get(sub.seq)}
        running={running && sub.seq > began}
        waits={asks}
        agent={agent}
        onAnswer={onAnswer}
        className={className}
        findFile={findFile}
        seekIn={seekIn}
        inside={inside === sub.call ? null : inside}
        onInside={(call) => setInside(call ?? sub.call!)}
        onPage={onPage}
        onBack={() => {
          setInside(null);
          window.setTimeout(() => listRef.current?.querySelector<HTMLElement>(`.tp-handed[data-seq="${sub.seq}"]`)?.focus({ preventScroll: true }));
        }}
      />
    )}
    </Folding.Provider>
    </Subagents.Provider>
  );
}

/** All a subagent did: what it was asked, its steps, and its answer. */
function SubagentWork({
  over,
  e,
  all,
  result,
  running,
  waits,
  agent,
  onAnswer,
  className,
  findFile,
  seekIn,
  inside,
  onInside,
  onPage,
  onBack,
}: {
  over: React.RefObject<HTMLOListElement | null>;
  e: TaskEvent;
  all: TaskEvent[];
  result?: TaskEvent;
  running: boolean;
  waits: boolean;
  agent?: string;
  onAnswer?: Answer;
  className?: string;
  findFile?: FindFile;
  seekIn: string;
  inside: string | null;
  onInside: (call: string | null) => void;
  onPage: (page: string) => void;
  onBack: () => void;
}) {
  const steps = useMemo(() => {
    const own = stepsWithin(all, e.call);
    const answer = result?.output?.trim();
    // Its last words are its answer, where the agent passes them on.
    const said = own.filter((s) => s.kind === "text" && !s.within).pop()?.text?.trim();
    return answer && answer !== said ? [...own, { ...result!, kind: result!.exit ? ("error" as const) : ("result" as const), text: answer, call: undefined, within: undefined }] : own;
  }, [all, e.call, result]);
  const says = subagentSays(e, steps, result, running);
  const heard = useMemo(() => answersOf(steps), [steps]);
  const here = steps.some((s) => s.kind === "ask" && !heard.has(s.call ?? ""));
  return (
    <SubagentView
      over={over}
      name={subagentName(e)}
      what={isWorkflow(e) ? "Workflow" : "Subagent"}
      waits={waits && !here}
      front={!inside}
      onBack={onBack}
      about={
        <>
          {says.live && here ? "Waits for your OK" : says.live && !isWorkflow(e) ? "Working" : says.did}
          {says.took && ` · ${says.took}`}
          {says.bad && <em> · {says.bad}</em>}
        </>
      }
    >
      <StepList
        className={className}
        events={steps}
        missing={false}
        running={says.live}
        waiting={isWorkflow(e) ? "Its script is starting" : "The subagent is reading the request"}
        since={e.at}
        lead={e.text ? isWorkflow(e) ? <WorkflowScript text={e.text} /> : <SubagentAsked text={e.text} /> : undefined}
        findFile={findFile}
        seekIn={seekIn}
        inside={inside}
        onInside={onInside}
        onPage={onPage}
        agent={agent}
        ofSubagent
        onAnswer={onAnswer}
      />
    </SubagentView>
  );
}

/** What CodeNib does before the agent hears the request, as its service says. */
const preparing = (task: Task) =>
  /^(Copying|Resuming)/.test(task.progress) ? task.progress : /^Starting/.test(task.progress) ? "Making its worktree" : null;

/** What the agent does now, for how long, and how much it has written: always
 *  the last line while it works, as in a terminal session. */
function DoingLine({ now }: { now: DoingNow }) {
  const [clock, setClock] = useState(() => Date.now());
  useEffect(() => {
    setClock(Date.now());
    const timer = window.setInterval(() => setClock(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [now.since]);
  const { does, on, mono } = doingLine(now);
  const s = Math.max(0, Math.floor((clock - now.since) / 1000));
  const count = [s >= 1 && secondsSay(s), tokensSay(now.tokens)].filter(Boolean).join(" · ");
  return (
    <li className="tp-thinking" data-doing={now.what}>
      <span className="tp-does">{does}</span>
      {on && (
        <span className={cn("tp-does-on", mono && "mono")} title={on}>
          {on}
        </span>
      )}
      {count && <span className="tp-does-for">{count}</span>}
    </li>
  );
}

/** Seconds without a step after which the wait is counted. */
const QUIET_AFTER = 20;

/** How long the agent has said nothing: thinking can take minutes, and a still
 *  line reads as a stuck one. */
function Quiet({ since }: { since?: string }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  const s = since ? Math.floor((now - Date.parse(since)) / 1000) : 0;
  if (!(s >= QUIET_AFTER)) return null;
  return (
    <span className="tp-quiet-for">
      no new step for <Elapsed since={since} />
    </span>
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
/** Tasks whose tests were run again since the window opened. */
const rerun = new Set<string>();

/** Whether tests did not run for want of an environment, as an older CodeNib
 *  put it. */
const isUnrun = (checks: Task["checks"]) =>
  checks?.status === "error" && /pytest is not installed for this Python/.test(checks.summary ?? "");

export function Checks({ checks, onAgain, repo }: { checks: NonNullable<Task["checks"]>; onAgain?: () => Promise<void>; repo?: string }) {
  const [open, setOpen] = useState(false);
  const [again, setAgain] = useState(false);
  if (!checks.status || checks.status === "none") return null;
  const ok = checks.status === "passed";
  // Tests that never ran say nothing about the change.
  const off = checks.status === "error";
  if (again)
    return (
      <div className="tp-checks is-off">
        <span className="tp-checks-head">
          <LoaderCircle className="status-spin" />
          <span>Running the tests</span>
        </span>
      </div>
    );
  const result = (
    <>
      {ok ? <CircleCheck /> : off ? <CircleDashed /> : <AlertTriangle />}
      <span>
        {checks.command ? <span className="mono">{checks.command}</span> : "Tests"}: {checks.summary || checks.status}
      </span>
    </>
  );
  return (
    <div className={cn("tp-checks", ok ? "is-ok" : off ? "is-off" : "is-bad")}>
      <div className="tp-checks-line">
        {checks.output ? (
          <button type="button" className="tp-checks-head" onClick={() => setOpen((o) => !o)} aria-expanded={open}>
            {result}
            <ChevronRight className="tp-group-chev" aria-hidden="true" />
          </button>
        ) : (
          <span className="tp-checks-head">{result}</span>
        )}
        {!ok && onAgain && (
          <button
            type="button"
            className="tp-checks-again"
            onClick={() => {
              setAgain(true);
              void onAgain().finally(() => setAgain(false));
            }}
          >
            Run again
          </button>
        )}
        {!ok && repo && wantsPython(checks) && (
          <button type="button" className="tp-checks-again" onClick={() => choosePython(repo)}>
            Choose Python
          </button>
        )}
      </div>
      {open && checks.output && (
        <div className="tp-tool-body">
          <ToolOutput output={checks.output} />
        </div>
      )}
    </div>
  );
}

type DiffHunk = Hunk;

/** The change of each task as it was last read: going back to one opens with it.
 *  What is said at the end of its conversation hangs on the change, and came in a
 *  moment later, over the box one had begun to write in. */
const lastRead = new Map<string, { files: Changed[]; hunks: DiffHunk[]; pulled: Pulled | null }>();

/** The files a task changed so far, from its worktree's diff: asked again
 *  after each edit, and now and then for what its commands changed. One that
 *  ended with `nothing` changed says so itself, whatever was read before. */
function useChangedFiles(repo: string, base: string | null, running: boolean, nothing: boolean, turn = false, edits = 0) {
  const { call } = useStore();
  const asked = `${base}/diff${turn ? "?turn=1" : ""}`;
  const key = `${repo} ${asked}`;
  const [files, setFiles] = useState<Changed[] | null>(() => lastRead.get(key)?.files ?? null);
  const [pulled, setPulled] = useState<Pulled | null>(() => lastRead.get(key)?.pulled ?? null);
  const [hunks, setHunks] = useState<DiffHunk[]>(() => lastRead.get(key)?.hunks ?? []);
  useEffect(() => {
    if (!base) return;
    if (nothing) {
      setFiles([]);
      setHunks([]);
      setPulled(null);
      return;
    }
    let alive = true;
    // An empty list from before is asked for again, not shown as the answer.
    setFiles((was) => (was?.length ? was : null));
    const load = () =>
      call<{ hunks: DiffHunk[]; pulled?: Pulled }>(repo, "GET", asked)
        .then((r) => {
          const by = new Map<string, Changed>();
          for (const h of r.hunks ?? []) {
            const f = by.get(h.path) ?? { path: h.path, added: 0, deleted: 0, pulled: h.pulled };
            f.added += h.added;
            f.deleted += h.deleted;
            by.set(h.path, f);
          }
          const now = { files: [...by.values()], hunks: r.hunks ?? [], pulled: r.pulled ?? null };
          keepLatest(lastRead, key, now);
          if (!alive) return;
          setFiles(now.files);
          setHunks(now.hunks);
          setPulled(now.pulled);
        })
        .catch(() => alive && setFiles((was) => was ?? []));
    void load();
    if (!running) return () => void (alive = false);
    const timer = window.setInterval(load, 5000);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
    // An edit just made shows at once, not at the next look.
  }, [repo, base, asked, key, running, nothing, edits, call]);
  return { files, hunks, pulled };
}

/** A document that shows something this change took away, and where. */
interface LeftBehind {
  path: string;
  title: string;
  broken: { text: string; line: number; reason?: string }[];
}

/** The documents the change made wrong, checked once the agent rests. */
const useLeftBehind = (repo: string, base: string | null, edits: number): LeftBehind[] =>
  useLookup<{ docs: LeftBehind[] }>(repo, base && `${base}/docs`, edits)?.docs ?? [];

/** The code the change did not touch and may still affect, looked up again
 *  as it edits. */
export const useReach = (repo: string, base: string | null, edits: number): Reached[] =>
  useLookup<{ places: Reached[] }>(repo, base && `${base}/reach`, edits, true)?.places ?? [];

/** Where the agent has been, for the tree beside its conversation. */
function trailOf(events: TaskEvent[], files: { path: string }[] | null, running: boolean): Trail {
  const read = new Set<string>();
  const edited = new Set((files ?? []).map((f) => f.path));
  let now: string | undefined;
  for (const e of events) {
    if (!e.path || (e.kind !== "read" && e.kind !== "edit")) continue;
    (e.kind === "edit" ? edited : read).add(e.path);
    now = e.path;
  }
  return { read, edited, now: running ? now : undefined };
}

/** One line for a task on the page it was started from: what it is doing
 *  now, and the way into its own view. The steps themselves are shown only
 *  there and on the board, so no other page carries them. */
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
        {running && need !== "needs"
          ? task.progress || `${agentName(task.agent)} is working`
          : need === "needs"
            ? isAnswer(task, annotations)
              ? `New answer from ${agentName(task.agent)}`
              : running
                ? `${agentName(task.agent)} asks for your OK`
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

/** A task as its own screen, as an agent IDE shows a session: the steps the
 *  agent took fill the left, with the follow-up box and Stop beneath them;
 *  the files it changed so far and the ways to end the task sit on the right. */
export function TaskView({
  repo,
  taskId,
  inside,
  switcher,
}: {
  repo: string;
  taskId: string;
  /** The subagent whose steps are open, or null, where the view says so. */
  inside?: string | null;
  /** Another way to see this task, chosen at the end of its first line. */
  switcher?: React.ReactNode;
}) {
  const { data, repos, call, go, refreshNotes, refreshCheckouts, checkouts, setFork } = useStore();
  const tools = useContext(TaskTools);
  const d = data[repo];
  const annotations = d?.notes?.annotations ?? [];
  const { task, events, missing, running, asks, reading, saying, doing } = useTaskEvents(repo, taskId);
  const session = useSession(repo, task, events.length);
  const talkAt = checkouts[repo]?.find((c) => c.task === taskId)?.key;
  const talkPlace = useMemo(() => ({ repo, task: taskId, worktree: task?.worktree, at: talkAt }), [repo, taskId, task?.worktree, talkAt]);
  const first = task ? taskInput(task, annotations) : undefined;
  const waiting = useWaiting(repo, taskId);
  const box = useRef<HTMLTextAreaElement>(null);
  const answerDone = useAnswerDone(repo, task);
  const parentTask = task?.parent ? d?.notes?.tasks.find((t) => t.id === task.parent) : undefined;
  const base = task ? repoPath(d, `/tasks/${task.id}`) : null;
  const [text, setText] = useState(() => draftOf(taskId).text);
  const [busy, setBusy] = useState(false);
  const [pulling, setPulling] = useState(false);
  // A message just sent shows at once, before the service records it.
  const [pending, setPending] = useState<string | null>(null);
  const shownEvents = useMemo(
    () =>
      pending && !events.some((e) => e.kind === "you" && e.text === pending)
        ? [...events, { seq: Number.MAX_SAFE_INTEGER, at: new Date().toISOString(), kind: "you" as const, text: pending }]
        : events,
    [pending, events],
  );
  // Merging changes the person's own checkout: the button asks once more,
  // in place, instead of a dialog.
  const [armed, setArmed] = useState(false);
  // Until the change has been looked at, reviewing it is the main action,
  // not merging it.
  const reviewed = wasReviewed(changeKey(task, taskId));
  useEffect(() => {
    if (!armed) return;
    const t = setTimeout(() => setArmed(false), 4000);
    return () => clearTimeout(t);
  }, [armed]);
  const checkout = checkouts[repo]?.find((c) => c.task === taskId)?.key;
  // Its worktree is made after it starts: the list of checkouts learns of it
  // here, so its files open to edit from the first one it names.
  const parked = !!task?.parked && !!task.worktree;
  useEffect(() => {
    // Put away while it was idle: opening it makes its folder again. The
    // service does so for whatever asks first; the list of checkouts is here.
    if (!parked || !base) return;
    void call<Task>(repo, "POST", `${base}/wake`)
      .then(async () => {
        await refreshNotes(repo);
        await refreshCheckouts(repo);
      })
      .catch((e) => toast.error(`Could not make this thread's worktree again: ${message(e)}`));
  }, [parked, base, repo, call, refreshNotes, refreshCheckouts]);
  const unlisted = !checkout && !!task?.worktree && !parked;
  useEffect(() => {
    if (unlisted) void refreshCheckouts(repo);
  }, [unlisted, refreshCheckouts, repo]);
  // Like a changes panel: everything the task changed, or only its last turn.
  const hasTurn = !running && !!task?.diff?.turn;
  const [lastTurn, setLastTurn] = useState(false);
  const { files, hunks, pulled } = useChangedFiles(
    repo,
    task?.kind === "change" ? base : null,
    running,
    !running && !task?.worktree && !Object.keys(task?.diff ?? {}).length,
    hasTurn && lastTurn,
    // An edit is told when it starts and, by its result, when it is made.
    events.filter((e) => e.kind === "edit" || e.kind === "out").length,
  );
  const notes = useLineNotes({ repo, task, hunks, beside: true });
  const findFile = useFindFile(repo, files?.map((f) => f.path));
  const trail = useMemo(() => trailOf(events, files?.filter((f) => !f.pulled) ?? null, running), [events, files, running]);
  const reach = useReach(
    repo,
    task?.kind === "change" && task.worktree && files?.length ? base : null,
    events.filter((e) => e.kind === "edit").length + (running ? 0 : 1),
  );
  const kernels = useKernels(
    repo,
    task?.kind === "change" && task.worktree && files?.length && !running ? base : null,
    events.filter((e) => e.kind === "edit").length,
  );
  const paths = useDataPaths(
    repo,
    task?.kind === "change" && task.worktree && !running && files?.some((f) => isKernelCode(f.path)) ? base : null,
    task?.finished,
  );
  const trials = trialsOf(task);
  const measured = useMeasured(
    repo,
    task?.kind === "change" && task.worktree && !running && files?.length && !trials?.source ? base : null,
    `${task?.finished} ${trials?.now}`,
  );
  // A search that a measuring service holds goes on without this window: it is
  // read again while this thread is looked at, every few seconds while it runs
  // and now and then once it has ended, since one may be taken up again. A read
  // that fails leaves what was read before, and the sheet says since when.
  const follows = !!base && !!trials?.source;
  const every = trials?.state === "ended" ? 60000 : 5000;
  const [unread, setUnread] = useState("");
  useEffect(() => {
    if (!follows) return;
    let over = false;
    // One read at a time: a service reached over ssh can take longer to answer
    // than the wait between two reads.
    let reading = false;
    const read = () => {
      if (document.hidden || reading) return;
      reading = true;
      void call(repo, "POST", `${base}/search`)
        .then(() => {
          if (!over) setUnread("");
          return refreshNotes(repo);
        })
        .catch((e) => {
          if (!over) setUnread(message(e));
        })
        .finally(() => {
          reading = false;
        });
    };
    const timer = window.setInterval(read, every);
    return () => {
      over = true;
      window.clearInterval(timer);
    };
  }, [follows, every, base, call, repo, refreshNotes]);
  const wrongDocs = useLeftBehind(
    repo,
    task?.kind === "change" && task.worktree && files?.length && !running ? base : null,
    events.filter((e) => e.kind === "edit").length,
  );
  const own = !!repos.find((r) => r.path === repo)?.home;
  const context = useContextShown() && !own;
  // What changed in a file shows beside the steps, so the work stays in view.
  const [shown, setShown] = useState<string | null>(() => openChanges(taskId)?.shown ?? null);
  // Files opened stay open as tabs over the pane, as in an editor.
  const [tabs, setTabs] = useState<string[]>(() => openChanges(taskId)?.tabs ?? []);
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
  useEffect(() => keepChanges(taskId, { tabs, shown }), [taskId, tabs, shown]);
  // Words selected in the steps can go with the next message, quoted, so a
  // reply can point at what the agent said or did. Selecting only offers it
  // (a small button by the words): selecting to copy changes nothing.
  const [quote, setQuote] = useState(() => draftOf(taskId).quote);
  const [version, setVersion] = useState<string>();
  // What is written goes to a new fork that starts after this message.
  const [forkAt, setForkAt] = useState("");
  useEffect(() => {
    keepDraft(taskId, { text, quote });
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
  const paneOpen = !!shown;
  useLayoutEffect(() => {
    setChangesOpen(paneOpen);
    return () => setChangesOpen(false);
  }, [paneOpen]);
  // Its column stays where it was when they opened, whatever is shown or put
  // away on the right meanwhile.
  const sideAsked = useContextPane(true);
  const aside = useRef(sideAsked);
  if (!paneOpen) aside.current = sideAsked;
  useEffect(() => {
    if (!paneOpen) return;
    const close = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || e.defaultPrevented) return;
      if (document.querySelector("[role=dialog], [role=menu]")) return;
      e.preventDefault();
      setShown(null);
      setTabs([]);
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
  // Opened, a task takes what is typed next, unless the person is typing
  // somewhere else or a dialog is up.
  const here = !!task;
  useEffect(() => {
    if (!here) return;
    const timer = window.setTimeout(() => {
      const at = document.activeElement;
      if (at?.matches("input, textarea, [contenteditable=true], .tp-ask")) return;
      if (document.querySelector("[role=dialog], [role=menu]")) return;
      box.current?.focus({ preventScroll: true });
    }, 0);
    return () => window.clearTimeout(timer);
  }, [taskId, here]);
  // ⌘L comes back to the box from anywhere on this screen.
  useEffect(() => {
    const focus = () => writeIn(box.current);
    window.addEventListener("codenib:focus-box", focus);
    return () => window.removeEventListener("codenib:focus-box", focus);
  }, []);

  const onAnswer = useAnswer(repo, task);
  const settings = useTaskSettings(repo, task, useNextSettings((task?.agent ?? "claude-code") as WriterId));

  // An older CodeNib left tests unrun for want of an environment it now makes
  // itself: they run once, instead of saying so still.
  const unrun =
    !!base && !!task?.worktree && !running && task.status === "needs_review" && isUnrun(task.checks);
  useEffect(() => {
    if (!unrun || !base || rerun.has(taskId)) return;
    rerun.add(taskId);
    void call(repo, "POST", `${base}/checks`)
      .then(() => refreshNotes(repo))
      .catch(() => undefined);
  }, [unrun, base, taskId, call, repo, refreshNotes]);

  // The same parts stand beside a file opened from here.
  const sideNow = useRef<TaskSide | null>(null);
  useLayoutEffect(() => {
    if (sideNow.current) keepSide(taskId, sideNow.current);
  });
  const sideScroll = useSideScroll(repo);
  if (!task) return null; // its screen looks for it again, or leaves
  const need = taskNeed(task, annotations);
  // Where a question was asked, to go back to it.
  const place = taskPlace(task, annotations);
  const entry = repos.find((r) => r.path === repo);
  const where = taskEnv(task, annotations, checkouts[repo] ?? [], repos.find((r) => r.path === repo)?.alias ?? null);
  const target = mergeTarget(repo, taskInput(task, annotations)?.on.at, checkouts[repo]);
  const pageTitle =
    place.kind === "page" ? (d?.tree?.docs?.find((p) => p.id === place.page)?.title ?? place.page) : "The project";
  const placeLabel =
    place.kind === "file"
      ? linesIn(place.file, place.line, place.end)
      : pageTitle;
  const openPlace = () => {
    if (place.kind === "file")
      go({ kind: "files", repo, page: "", file: place.file, line: place.line, checkout: checkoutOf(repo, place.at) });
    else if (place.kind === "page") go({ kind: "page", repo, page: place.page });
  };
  /** A file in the editor, with this conversation still on its left. */
  const readFile = (file: string, line?: number) => {
    toFile(task.id);
    go({ kind: "files", repo, page: "", file, line, checkout: task.worktree ? checkout : undefined });
  };
  /** A changed file, as such files were last looked at. A line named is a
   *  line of the file. */
  const openAny = (file: string, line?: number) =>
    changedPaths.has(file) && ((!line && seesChanges()) || !checkout) ? openFile(file) : readFile(file, line);
  /** One of the versions tried becomes the change, measured again first. */
  const keepVersion = async (v: string) => {
    setVersion(v);
    try {
      await call(repo, "POST", `${base}/versions/${v}/keep`);
    } catch (e) {
      toast.error(message(e));
    }
    await refreshNotes(repo);
  };
  // The repository's docs that link to lines this change edited: each may
  // now say something wrong, and can be updated in the same change.
  const repoDocs = d?.tree?.docs ?? [];
  const commits = task.diff?.commits ?? [];
  const theirs = new Set(pulled?.commits);
  const ownCommits = commits.filter((c) => !theirs.has(c.commit));
  const ownFiles = (files ?? []).filter((f) => !f.pulled);
  // Their own edits, committed as asked: there is nothing new to review.
  const onlyCommits = commits.length > 0 && !task.diff?.files?.length;
  const reached = (task.diff?.pages ?? [])
    .filter((p) => p.doc)
    .map((p) => ({ ...p, path: repoDocs.find((doc) => doc.id === p.id)?.path ?? "" }))
    .filter((p) => p.path);
  const changedPaths = new Set((files ?? []).map((f) => f.path));
  const wrong = new Map(wrongDocs.map((doc) => [doc.path, doc]));
  const staleDocs = [
    ...wrongDocs.map(({ path }) => reached.find((p) => p.path === path) ?? { id: path, path, files: [], sections: [] }),
    ...reached.filter((p) => !changedPaths.has(p.path) && !wrong.has(p.path)),
  ];
  // Docs that speak of what it read, beside those its change reaches.
  const about = new Map(
    [...staleDocs, ...reached].map((p) => {
      const names = wrong.get(p.path)?.broken.map((b) => b.text);
      const id = repoDocs.find((doc) => doc.path === p.path)?.id ?? p.id;
      const tag = names ? <>still says <code>{names[0]}</code></> : changedPaths.has(p.path) ? "updated" : "may be stale";
      return [id, { ...p, id, tag }];
    }),
  );
  for (const e of events)
    for (const p of e.pages ?? []) {
      const path = repoDocs.find((doc) => doc.id === p.id)?.path;
      if (path && path !== e.path && !about.has(p.id)) about.set(p.id, { id: p.id, path, files: e.path ? [e.path] : [], tag: "" });
    }
  // Notes people left on the code it works on, apart from its own request.
  const nearby = annotations.filter(
    (a) =>
      !a.reply_to &&
      a.on.path &&
      a.status !== "resolved" &&
      ["note", "question", "request", "change"].includes(a.kind) &&
      !task.inputs.includes(a.id) &&
      a.task !== task.id &&
      (trail.edited.has(a.on.path) || trail.read.has(a.on.path)),
  );
  const updateDocs = () =>
    act(
      () =>
        call(repo, "POST", `${base}/messages`, {
          text:
            "Also bring these docs in line with your change, in this worktree: " +
            staleDocs
              .map((p) => {
                const names = wrong.get(p.path)?.broken;
                if (names)
                  return `${p.path} (${names.map((b) => `line ${b.line} ${b.reason ?? `still names \`${b.text}\`, which your change took away`}`).join("; ")})`;
                return p.sections?.length
                  ? `${p.path} (its ${p.sections.map((s) => `"${s}"`).join(", ")} ${p.sections.length === 1 ? "section links" : "sections link"} to ${(p.files ?? []).join(", ")})`
                  : `${p.path} (it links to ${(p.files ?? []).join(", ")})`;
              })
              .join("; ") +
            ". Change only what your change made wrong; keep the rest as it is written.",
        }),
      `${agentName(task.agent)} is updating the docs`,
    );
  const after = async () => {
    await Promise.all([refreshNotes(repo), refreshCheckouts(repo)]);
  };
  const act = async (work: () => Promise<unknown>, done = ""): Promise<boolean> => {
    if (busy) return false;
    setBusy(true);
    try {
      await work();
      if (done) toast(done);
      await after();
      return true;
    } catch (e) {
      toast.error(message(e));
      return false;
    } finally {
      setBusy(false);
    }
  };
  // It ended in words, not a change: a question, or a request with no edit.
  const answer = isAnswer(task, annotations) && !running;
  const origin = originOf(repos, data, repo, task);
  const parentOpen = !!parentTask?.worktree && ["queued", "running", "needs_review"].includes(parentTask.status);
  const checkAgain = async () => {
    try {
      await call(repo, "POST", `${base}/checks`);
    } catch (e) {
      toast.error(message(e));
    }
    await refreshNotes(repo);
  };
  const canRun = task.kind === "change" && !running && !forkAt && !!task.worktree;
  const endOfLast = task.turns?.[task.turns.length - 1]?.message ?? "";
  const command = canRun && text.trimStart().startsWith("!") ? text.trimStart().slice(1).trim() : "";
  const runCommand = async () => {
    if (!command || busy) return;
    setBusy(true);
    try {
      const ran = await call<Run>(repo, "POST", `${base}/run`, { command });
      setRuns((was) => [...was.slice(-4), ran]);
      setText("");
      const tail = ran.output.replace(/^(?:[ \t]*\n)+|\s+$/g, "").split("\n").slice(-RUN_QUOTE_LINES).join("\n");
      const said = `$ ${ran.command}${tail ? `\n${tail}` : ""}${ran.exit ? `\n(exit ${ran.exit})` : ""}`;
      setQuote((was) => (was ? `${was}\n${said}` : said));
    } catch (e) {
      toast.error(message(e));
    } finally {
      setBusy(false);
    }
  };
  const canGoOn = task.kind === "change" && !busy;
  const say = async (words: string) => {
    setPending(words);
    const ok = await act(async () => {
      const next = await followUp(call, d, repo, task, words);
      if (next === task.id) return;
      await refreshNotes(repo);
      go({ kind: "task", repo, task: next });
    });
    setPending(null);
    return ok;
  };
  const send = async (now = false) => {
    if (forkAt) return void forkWith(forkAt);
    if (command) return void runCommand();
    const quoted = quote ? `${quote.split("\n").map((l) => `> ${l}`).join("\n")}\n\n` : "";
    const words = quoted + text.trim();
    const was = { text, quote };
    setText("");
    setQuote("");
    if (running) {
      if (words) sendLater(repo, task.id, words);
      if (now) await act(() => sendNow(call, d, repo, task.id));
      return;
    }
    if (await say(words)) return;
    // Give the words back to edit and send again.
    setText(was.text);
    setQuote(was.quote);
  };
  // The same words to a new task: it has this one's code and conversation,
  // and this one stays as it is.
  const forkWith = async (after = "") => {
    const quoted = quote ? `${quote.split("\n").map((l) => `> ${l}`).join("\n")}\n\n` : "";
    const words = quoted + text.trim();
    await act(async () => {
      const all = repoPath(d, "");
      const note = await call<{ id: string }>(repo, "POST", `${all}/annotations`, { kind: "change", text: words, on: {} });
      const made = await call<{ id: string }>(repo, "POST", `${all}/tasks`, {
        annotations: [note.id],
        agent: task.agent,
        model: task.model,
        effort: task.effort,
        separate: true,
        parent: task.id,
        parent_turn: after,
      });
      setText("");
      setQuote("");
      setForkAt("");
      await refreshNotes(repo);
      go({ kind: "task", repo, task: made.id });
    });
  };
  const takeWaiting = async () => {
    const back = await takeBack(call, d, repo, task.id);
    if (back) setText((t) => [back, t].filter(Boolean).join("\n\n"));
  };
  const stop = () => {
    // What waited was for later; stopping comes first, so it is in the box again.
    void act(() => call(repo, "POST", `${base}/stop`));
    if (waiting) void takeWaiting();
  };
  // A path in the conversation opens beside it, at the line named.
  const openNamed = (e: React.MouseEvent) => {
    const named = clickedFile(e, findFile);
    if (!named) return;
    openAny(named.file, named.line);
  };

  const goalPart = session?.goal && (
            <GoalPart
              goal={session.goal}
              running={running}
              busy={busy}
              onEdit={() => {
                const { paths } = splitPictures(text);
                setText(joinPictures(`/goal ${session.goal!.text}`, paths));
                writeIn(box.current);
              }}
              onClear={() => {
                if (!running) return void say("/goal clear");
                sendLater(repo, task.id, "/goal clear");
                void act(() => sendNow(call, d, repo, task.id));
              }}
            />
          );
  const sideParts = (pick: (path: string) => void, at: string | null, open: string[] = []) => (
    <>
          {(task.kind === "question" || answer) && (
            <section className="tv-files tv-asked">
              <h3>Asked</h3>
              <dl className="tv-facts">
                <dt>Where</dt>
                <dd>
                  {place.kind === "none" ? placeLabel : <button
                    type="button"
                    className={cn("sb-link tv-where", place.kind === "file" && "mono")}
                    onClick={openPlace}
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
                  {place.kind === "file" && place.at && ` in ${placeName(place.at)}`}
                </dd>
                <dt>Agent</dt>
                <dd>
                  {agentName(task.agent)}
                  {modelLabel(task.model, task.effort) ? ` · ${modelLabel(task.model, task.effort)}` : ""}
                </dd>
                <dt>Asked</dt>
                <dd>{agoSaid(task.created)}</dd>
                {task.finished && task.status === "done" && (
                  <>
                    <dt>Answered</dt>
                    <dd>{agoSaid(task.finished)}</dd>
                  </>
                )}
              </dl>
            </section>
          )}
          {/* Until something changed, the docs and files keep the place they had. */}
          {task.kind === "change" && !answer && (!running || !!files?.length || commits.length > 0) && (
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
              ) : ownFiles.length === 0 && pulled ? (
                <p className="tv-quiet">Nothing of its own: only what it pulled in.</p>
              ) : files.length === 0 && commits.length ? (
                <p className="tv-quiet">Nothing beyond your own edits, now committed.</p>
              ) : files.length === 0 ? (
                <p className="tv-quiet">No files changed yet.</p>
              ) : (
                <FileRows
                  files={ownFiles}
                  shown={at}
                  open={open}
                  onPick={pick}
                />
              )}
            </section>
          )}
          {pulled && !!files && files.length > ownFiles.length && (
            <PulledFiles
              pulled={pulled}
              files={files.filter((f) => f.pulled)}
              shown={at}
              open={open}
              onPick={pick}
            />
          )}
          {ownCommits.length > 0 && (
            <section className="tv-files tv-commits">
              <h3>{ownCommits.length === 1 ? "Its commit" : "Its commits"}</h3>
              <ul>
                {ownCommits.map((c) => (
                  <li key={c.commit} className="tv-commit">
                    <span className="mono tv-sha">{c.commit.slice(0, 7)}</span> {c.subject}
                  </li>
                ))}
              </ul>
            </section>
          )}
          {/* Once it rests, the conversation ends with these, each with its line. */}
          {reach.length > 0 && (running || task.status !== "needs_review") && (
            <section className="tv-files tv-reach">
              <h3>Uses what it changed</h3>
              <ul>
                {reach.slice(0, 6).map((p) => (
                  <li key={`${p.path}:${p.line}`}>
                    <button
                      type="button"
                      className="tv-file"
                      onClick={() => readFile(p.path, p.line)}
                      title={`${p.path}:${p.line} uses ${p.uses.join(", ")}, which this change edits`}
                    >
                      <span className="mono tv-path">{p.in || p.path.split("/").pop()}</span>
                      <span className="tv-count">
                        {p.path.split("/").pop()}:{p.line}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
              {reach.length > 6 && <p className="tv-quiet">{reach.length - 6} more</p>}
            </section>
          )}
          {about.size > 0 && (
            <section className="tv-files tv-docs">
              <h3>Docs about this code</h3>
              <ul>
                {[...about.values()].slice(0, 6).map((p) => (
                  <li key={p.id}>
                    <button
                      type="button"
                      className="tv-file"
                      data-wrong={wrong.has(p.path) ? "yes" : undefined}
                      // One that is wrong opens where it is, to put right.
                      onClick={() => (wrong.has(p.path) ? readFile(p.path, wrong.get(p.path)!.broken[0].line) : go({ kind: "page", repo, page: p.id }))}
                      title={wrong.has(p.path) ? wrong.get(p.path)!.broken.map((b) => `${p.path}:${b.line} ${b.reason ?? `still names ${b.text}`}`).join("\n") : `${p.path}${p.sections?.length ? ` (${p.sections.join(", ")})` : ""} links to ${(p.files ?? []).join(", ")}${p.tag ? ", which this change edits" : ""}`}
                    >
                      <FileLabel path={p.path} />
                      {p.tag && <span className="tv-count">{p.tag}</span>}
                    </button>
                  </li>
                ))}
              </ul>
            </section>
          )}
          {nearby.length > 0 && (
            <section className="tv-files tv-nearby">
              <h3>Notes on this code</h3>
              <ul>
                {nearby.slice(-4).map((a) => (
                  <li key={a.id}>
                    <button
                      type="button"
                      className="tv-file"
                      onClick={() => readFile(a.on.path!, a.on.start_line ?? undefined)}
                      title={a.text}
                    >
                      <span className="tv-note">{a.text}</span>
                    </button>
                  </li>
                ))}
              </ul>
            </section>
          )}
    </>
  );
  sideNow.current = { run: runOf(task), first, events: shownEvents, goal: goalPart, parts: sideParts };
  const failed = useMemo(() => whatFailed(task, events), [task, events]);
  return (
    <section
      className="task-view"
      data-live={task.status === "running" ? "yes" : undefined}
      aria-label="The task"
      onKeyDown={(e) => {
        // The page is a document: typing writes on its last line.
        if (
          e.key.length === 1 &&
          e.key !== " " &&
          !e.metaKey &&
          !e.ctrlKey &&
          !e.altKey &&
          (e.target as HTMLElement).matches(".task-view, .tv-events")
        ) {
          writeIn(box.current);
          return;
        }
        // A menu opened from this page bubbles its keys here though it is drawn
        // elsewhere: the Esc that closes it is not one that stops the agent.
        if (e.defaultPrevented || !e.currentTarget.contains(e.target as Node)) return;
        // Nor is one that ends a word typed with an input method.
        if (e.nativeEvent.isComposing || e.keyCode === 229) return;
        // Esc stops the agent, as in a terminal.
        if (e.key === "Escape" && shown) {
          e.preventDefault();
          closeFiles();
          return;
        }
        // While it asks for something, Esc says no to that instead.
        if (e.key === "Escape" && task.status === "running" && (asks || task.kind === "change")) {
          e.preventDefault();
          if (!e.repeat && !refuse(e.currentTarget)) stop();
          return;
        }
        // Otherwise Esc leaves the box for the words above it (⌘L comes back).
        if (e.key === "Escape" && !e.defaultPrevented && e.target === box.current) {
          e.preventDefault();
          e.currentTarget.querySelector<HTMLElement>(".tv-events")?.focus({ preventScroll: true });
        }
      }}
    >
      <header className="tv-head">
        <StatusMark status={need} />
        <span className="tp-sub">
          <TakeLink repo={repo} task={task} />
          {task.asking?.length && running
            ? `${agentName(task.agent)} asks for your OK`
            : running
            ? workingOn(task, doing)
            : task.take?.picked === false
              ? "Not picked"
            : task.error === STOPPED
              ? "Stopped"
              : task.joining === "waiting"
                ? "Merges into its parent when that rests"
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
                    : task.status.replace("_", " ")}
          {task.status === "running" && runSince(events, task.started) && (
            <>
              {" · "}
              <Elapsed since={runSince(events, task.started)} />
            </>
          )}
        </span>
        {/* What failed is said where the eye rests, not only where it happened.
            It stands beside the state and not in it: a narrow bar cuts the
            state's words, never these. */}
        {!running && task.status === "needs_review" && failed && (
          <span className="tv-failed" title={`${failed.command}${failed.ended}`}>
            {failed.words}
          </span>
        )}
        {ownFiles.length > 0 && (
          <span className="tv-sum" title={`${plural(ownFiles.length, "file", "files")} changed`}>
            <span className="is-add">+{ownFiles.reduce((n, f) => n + f.added, 0)}</span>{" "}
            {ownFiles.some((f) => f.deleted) && <span className="is-del">−{ownFiles.reduce((n, f) => n + f.deleted, 0)}</span>}
          </span>
        )}
        {parentTask && (
          <span className="tv-forked">
            <span>
              forked from
              <button
                type="button"
                className="sb-link tv-parent"
                title={taskTitle(parentTask, annotations)}
                onClick={() => go({ kind: "task", repo, task: parentTask.id })}
              >
                {taskTitle(parentTask, annotations)}
              </button>
            </span>
          </span>
        )}
        <span className="tv-by">
          {settings.setAgent ? null : (
            <span className="tv-by-agent">
              <AgentLogo id={task.agent} />
              {agentName(task.agent)}
            </span>
          )}
          <SettingPicks repo={repo} settings={settings} plain />
        </span>
        {where && (
          <span className="tv-where-runs">
            <TaskWhere place={{ ...where, host: null }} />
          </span>
        )}
        <SessionBar repo={repo} task={task} where={where} events={events} session={session} />
        {switcher}
      </header>
      <div className={cn("tv-body", shown && (aside.current ? "has-file from-side" : "has-file"), !context && "no-side")}>
        <div
          className="tv-log"
          onClick={(ev) => {
            // The empty page under the last line is the line's own.
            const blank = (ev.target as HTMLElement).matches(".tv-events, .tv-tail");
            if (blank && !window.getSelection()?.toString()) box.current?.focus({ preventScroll: true });
            else openNamed(ev);
          }}
          onMouseUp={(ev) => {
            if ((ev.target as HTMLElement).closest(".tv-quote-offer")) return;
            const selection = window.getSelection();
            const picked = selection?.toString().trim() ?? "";
            if (!picked || !selection?.rangeCount) return setOffer(null);
            if ((ev.target as HTMLElement).closest(".ag-box")) return setOffer(null);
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
                box.current?.focus({ preventScroll: true });
              }}
            >
              <Quote /> Quote in reply
            </button>
          )}
          <TalkPlace.Provider value={talkPlace}>
          <StepList
            className="tv-events ag-steps"
            taskId={taskId}
            acted={runs[runs.length - 1]}
            inside={inside}
            onInside={inside === undefined ? undefined : (call) => go({ kind: "task", repo, task: taskId, ...(call ? { inside: call } : {}) })}
            events={shownEvents} saying={saying} doing={doing}
            missing={missing}
            running={running}
            waiting={preparing(task) ?? `${agentName(task.agent)} is reading the request`}
            since={task.started}
            reading={reading}
            findFile={findFile}
            agent={task.agent}
            onAnswer={onAnswer}
            onStop={task.kind === "change" ? stop : undefined}
            onGoOn={canGoOn ? () => void say(GO_ON) : undefined}
            turns={task.turns}
            onForkAt={
              task.kind === "change" && task.branch
                ? (message) => {
                    setForkAt(message);
                    writeIn(box.current);
                  }
                : undefined
            }
            first={first?.text}
            lead={<FirstWords first={first} />}
            onPage={(page) => go({ kind: "page", repo, page, checkout })}
            tail={
              <>
                {trials && (
                  <Versions
                    trials={trials}
                    picked={version}
                    onPick={setVersion}
                    onOpen={(v) => {
                      choose(changeKey(task, task.id), v);
                      go({ kind: "review", repo, task: task.id });
                    }}
                    onLine={readFile}
                    onPoint={(held) => {
                      const said = `${held.path}:${held.line}, ${Math.round(held.share * 100)}% of the time\n${held.text}`;
                      setQuote((was) => (was ? `${was}\n${said}` : said));
                      writeIn(box.current);
                    }}
                    onKeep={task.worktree ? keepVersion : undefined}
                    working={running}
                    unread={follows ? unread : ""}
                  />
                )}
                {!running && task.status === "needs_review" && base && !trials?.source && (
                  <Measure
                    {...measured}
                    repo={repo}
                    base={base}
                    title={events.reduce((said, e) => (e.kind === "you" && e.text ? e.text : said), first?.text ?? "")}
                  />
                )}
                {task.checks && !running && <Checks checks={task.checks} onAgain={task.worktree ? checkAgain : undefined} repo={repo} />}
                {!running && task.status === "needs_review" && <Kernels reach={kernels} onOpen={readFile} />}
                {!running && task.status === "needs_review" && <FarReads paths={paths} onOpen={readFile} />}
                {!running && task.status === "needs_review" && (
                  <Impact
                    places={reach}
                    docs={staleDocs.map((p) => ({
                      path: p.path,
                      line: wrong.get(p.path)?.broken[0]?.line,
                      says: wrong.get(p.path)?.broken[0]?.text,
                      why: wrong.get(p.path)?.broken[0]?.reason,
                      sections: p.sections,
                    }))}
                    onOpen={readFile}
                    onUpdateDocs={busy ? undefined : () => void updateDocs()}
                  />
                )}
                {runs.length > 0 && (
                  <div className="tp-tools tv-runs" role="group" aria-label="Commands you ran">
                    {runs.map((r, i) => (
                      <OwnRun key={i} run={r} last={i === runs.length - 1} />
                    ))}
                  </div>
                )}
                <Composer
                  className="tv-box"
                  repo={repo}
                  settings={settings}
                  agent={(task.agent as WriterId | undefined) ?? "claude-code"}
                  text={text}
                  setText={setText}
                  box={box}
                  placeholder={
                    forkAt
                      ? "What should the fork do?"
                      : task.take?.picked === false
                      ? "Bring this version back to go on with it"
                      : running
                      ? workingHint(task, agentName(task.agent))
                      : planWaits(task)
                        ? ["Go ahead, or say what to change", "Go ahead, or change it"]
                        : [`Follow up · @ file, / command${canRun ? ", ! shell" : ""}`, "Follow up"]
                  }
                  canSend={!busy && !(canRun && text.trim() === "!")}
                  sendLabel={command ? "Run" : "Send"}
                  running={running}
                  hears={hearsAtOnce(task)}
                  onSend={() => void send()}
                  onSendNow={task.kind === "change" && !command && !forkAt ? () => void send(true) : undefined}
                  onFork={
                    // While it works, a fork starts from its last whole turn.
                    task.kind === "change" && task.branch && !command && (!running || endOfLast)
                      ? () => void forkWith(forkAt || (running ? endOfLast : ""))
                      : undefined
                  }
                  onStop={task.status === "running" && task.kind === "change" ? stop : undefined}
                  asks={asks}
                  waiting={waiting}
                  onTakeBack={takeWaiting}
                  chips={
                    <>
                    {forkAt && (
                      <div className="tv-quote tv-fork">
                        <GitFork aria-hidden="true" />
                        <span className="tv-quote-text">
                          {forkAt === endOfLast ? "To a new fork of this task" : "To a new fork that starts from the earlier reply"}
                        </span>
                        <button type="button" className="tv-quote-x" aria-label="Don't fork" onClick={() => setForkAt("")}>
                          <X />
                        </button>
                      </div>
                    )}
                    {quote && (
                      <div className="tv-quote">
                        <Quote aria-hidden="true" />
                        <span className="tv-quote-text" title={quote}>
                          {quote}
                        </span>
                        <button type="button" className="tv-quote-x" aria-label="Don't quote it" onClick={() => setQuote("")}>
                          <X />
                        </button>
                      </div>
                    )}
                    </>
                  }
                />
              </>
            }
          />
          </TalkPlace.Provider>
        </div>
        {shown && (
          <section className={cn("tv-file-pane", tabs.length > 0 && "has-tabs")} aria-label={`What changed in ${shown}`}>
            <PaneEdge pane="file" />
            {tabs.length > 0 && (
              <div className="tv-tabs" role="tablist" aria-label="Open files">
                {tabs.map((path) => (
                  <div key={path} className={cn("tv-tab", path === shown && "is-on")}>
                    <button
                      type="button"
                      role="tab"
                      aria-selected={path === shown}
                      className="tv-tab-name"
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
              {files && files.length > 1 && (
                <span className="tv-file-steps">
                  {[-1, 1].map((step) => {
                    const next = files[files.findIndex((f) => f.path === shown) + step];
                    return (
                      <Button
                        key={step}
                        size="icon-xs"
                        variant="ghost"
                        disabled={!next}
                        aria-label={step < 0 ? "Previous changed file" : "Next changed file"}
                        title={next?.path}
                        onClick={() => {
                          setTabs((open) => open.map((p) => (p === shown ? next.path : p)).filter((p, i, a) => a.indexOf(p) === i));
                          setShown(next.path);
                        }}
                      >
                        {step < 0 ? <ChevronLeft /> : <ChevronRight />}
                      </Button>
                    );
                  })}
                </span>
              )}
              <span className="mono tv-file-path" title={shown}>
                {shown}
              </span>
              {checkout && (
                <div className="seg tv-file-mode" role="radiogroup" aria-label="Show">
                  <button type="button" role="radio" aria-checked className="seg-option is-on" title="What the change did to this file">
                    Changes
                  </button>
                  <button
                    type="button"
                    role="radio"
                    aria-checked={false}
                    className="seg-option"
                    onClick={() => readFile(shown)}
                    title="The whole file, to read and edit"
                  >
                    File
                  </button>
                </div>
              )}
              <Button
                size="icon-xs"
                variant="ghost"
                onClick={closeFiles}
                aria-label={tabs.length > 1 ? "Close every file" : "Close"}
                title={tabs.length > 1 ? "Close every file (Esc)" : "Close (Esc)"}
              >
                <X />
              </Button>
            </header>
            <div className="tv-file-body">
                  {hunks.filter((h) => h.path === shown).map((h) => (
                    <HunkDiff key={h.id} hunk={h} {...notes.on(h)} />
                  ))}
                  {!hunks.some((h) => h.path === shown) && <p className="tv-quiet">No changes left in this file.</p>}
                  {notes.loose(shown)}
                  {notes.bar}
            </div>
          </section>
        )}
        {tools &&
          createPortal(
            <div className="tv-actions">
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
              {answerDone && (
                <Button size="sm" onClick={answerDone} title="You are done with this answer: it moves to Done">
                  <Check />
                  Done
                </Button>
              )}
              {answer && place.kind !== "none" && (
                <Button size="sm" variant="outline" onClick={openPlace}>
                  {place.kind === "file" ? <FileText /> : <BookOpen />}
                  {place.kind === "file" ? "Open the file" : "Open the page"}
                </Button>
              )}
              {task.status === "needs_review" && (
                <>
                  {!onlyCommits && (
                    <Button
                      size="sm"
                      variant={reviewed ? "outline" : "default"}
                      title="Read the change and decide on each part"
                      onClick={() => go({ kind: "review", repo, task: task.id })}
                    >
                      Review
                    </Button>
                  )}
                  {origin && !parentOpen && (
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={busy}
                      title={`Bring this back to “${task.away?.title}” on ${origin.host} and merge it there. This copy is then finished.`}
                      onClick={() =>
                        void act(async () => {
                          const now = await bring(data, repo, task, origin.repo, { parent: origin.task });
                          await call(repo, "POST", `${base}/went`, { to: origin.host });
                          void refreshNotes(origin.repo);
                          toast(
                            now.status === "done"
                              ? `Merged into its thread on ${origin.host}`
                              : now.joining === "waiting"
                                ? `It is on ${origin.host} and is merged once that thread rests`
                                : `The two conflict: an agent on ${origin.host} settles it, then it is merged`,
                          );
                          go({ kind: "task", repo: origin.repo, task: now.status === "done" ? origin.task : now.id });
                        })
                      }
                    >
                      <GitMerge />
                      Merge on {origin.host}
                    </Button>
                  )}
                  {parentOpen && !task.joining && (
                    <Button
                      size="sm"
                      disabled={busy}
                      title={`Merge this into “${taskTitle(parentTask!, annotations)}”, which then holds both. If the two conflict, this thread's agent settles it first.`}
                      onClick={() =>
                        void act(async () => {
                          const now = await call<Task>(repo, "POST", `${base}/accept`, { mode: "parent" });
                          if (now.status === "done") {
                            toast("Merged into its parent thread");
                            go({ kind: "task", repo, task: parentTask!.id });
                          } else
                            toast(
                              now.joining === "waiting"
                                ? "It is merged once the parent thread rests"
                                : `The two conflict: ${agentName(task.agent)} settles it, then it is merged`,
                            );
                        })
                      }
                    >
                      <GitMerge />
                      Merge into parent
                    </Button>
                  )}
                  <Button
                    size="sm"
                    variant={parentOpen || origin || (!reviewed && !onlyCommits) ? "outline" : "default"}
                    disabled={busy}
                    onClick={() => {
                      if (!armed) return setArmed(true);
                      setArmed(false);
                      void act(
                        () => call(repo, "POST", `${base}/accept`, { mode: "merge" }),
                        mergedNote(task, target),
                      );
                    }}
                    title={
                      commits.length
                        ? `Add ${commits.length === 1 ? "the commit" : "the commits"} to ${target ?? "main"}`
                        : `Merge into ${target ?? "the main checkout"}`
                    }
                    aria-live="polite"
                    data-armed={armed ? "yes" : undefined}
                  >
                    <GitMerge />
                    {armed ? `${commits.length ? "Add" : "Merge"} to ${target ?? "main"}?` : commits.length ? "Add commit" : "Merge"}
                  </Button>
                </>
              )}
              {task.pull_request && (
                <Button size="sm" variant="ghost" onClick={() => void backend.openExternal(task.pull_request!)}>
                  <GitPullRequest />
                  Pull request
                </Button>
              )}
              {(task.status === "needs_review" || (task.kind === "change" && task.branch && !running) || checkout) && (
                <DropdownMenu>
                  <DropdownMenuTrigger asChild>
                    <button type="button" className="icon-tool" aria-label="More for this thread" title="Pull request, fork, its worktree, discard">
                      <MoreHorizontal />
                    </button>
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="end" className="wb-menu tv-more">
              {task.status === "needs_review" && (
                  <DropdownMenuItem
                    title="Push and open a pull request"
                    disabled={busy}
                    onSelect={() => setPulling(true)}
                  >
                    <GitPullRequest />
                  Push and open a pull request
                </DropdownMenuItem>
              )}
              {task.kind === "change" && task.branch && !running && (
                <DropdownMenuItem
                  onSelect={() => setFork({ repo, parent: task.id })}
                  title="Start a new task from this change, in a worktree of its own"
                >
                  <GitFork />
                  Fork into a new thread
                </DropdownMenuItem>
              )}
              {checkout && !own && (
                <DropdownMenuItem
                  onSelect={() => go({ kind: "page", repo, page: "", checkout })}
                  title="The files of the task's worktree"
                >
                  <BookOpen />
                  Browse its worktree
                </DropdownMenuItem>
              )}
              {checkout && (
                <DropdownMenuItem
                  title="Open its worktree in Terminal"
                  onSelect={() => void backend.openTerminal(checkout).catch((e) => toast.error(message(e)))}
                >
                  <TerminalSquare />
                  Open in Terminal
                </DropdownMenuItem>
              )}
              {!running && checkout && (
                <DropdownMenuItem
                  title="Discard the change and its worktree"
                  disabled={busy}
                  onSelect={() =>
                    void act(async () => {
                      if (task.status === "needs_review") await call(repo, "POST", `${base}/reject`, {});
                      else await call(repo, "DELETE", `${base}/worktree`);
                      if (task.status === "needs_review") go({ kind: "start", repo });
                    }, "Discarded the worktree")
                  }
                >
                  <Trash2 />
                  Discard the change
                </DropdownMenuItem>
              )}
                  </DropdownMenuContent>
                </DropdownMenu>
              )}
            </div>,
            tools,
          )}
        {context && <PaneEdge pane="side" />}
        {context && <aside className="tv-side" {...sideScroll} aria-label={task.kind === "change" ? "What it changed" : "About the question"}>
          {goalPart}
          <TalkContents task={taskId} first={first} events={shownEvents} />
          {sideParts((path) => (shown === path ? closeTab(path) : openFile(path)), shown, tabs)}
          {entry && (
            <section className="tv-files tv-tree">
              <h3>Docs and files</h3>
              <RepoContents
                repo={entry}
                trail={trail}
                checkouts={false}
                onOpenFile={(path) => openAny(path)}
              />
            </section>
          )}
        </aside>}
      </div>
      {pulling && <PullRequest repo={repo} task={task.id} onClose={() => setPulling(false)} onPushed={() => void after()} />}
    </section>
  );
}
