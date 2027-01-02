import { Check, FileText, Plus, SlidersHorizontal, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";
import { aboutLines, anchorOf, closeAgent, pick, screenKey, screenLabel, talkTo, useAgent } from "@/lib/agent";
import { message, type WriterId } from "@/lib/backend";
import { isKernelCode } from "@/lib/dataPath";
import { draftOf, hearsAtOnce, keepDraft, sendLater, sendNow, takeBack, useWaiting, workingHint } from "@/lib/followUp";
import {
  agentName,
  fileThreadRoots,
  GO_AHEAD,
  planWaits,
  takesMessages,
  taskInput,
  taskNeed,
  threadRoot,
  changedPaths,
} from "@/lib/model";
import { useContextPane } from "@/lib/panes";
import { writeIn } from "@/hooks/use-box";
import { repoPath, useStore } from "@/lib/store";
import { IconButton } from "./IconButton";
import { refuse, useAnswer } from "./AskBox";
import { AgentPick } from "./WhereBar";
import { ModelPick, useNextSettings, useTaskSettings } from "./ModelPick";
import { StatusMark } from "./StatusMark";
import { SidebarToggle } from "./Toolbar";
import { TalkPlace } from "./Pictures";
import { SessionBar, useSession } from "./SessionBar";
import { TaskSwitch, taskEnv } from "./TaskList";
import { Checks, FirstWords, StepList, clickedFile, useAnswerDone, useFindFile, useTaskEvents } from "./TaskPane";
import { FarReads, useDataPaths } from "./FarReads";
import { Kernels, useKernels } from "./Kernels";
import { Composer } from "./Composer";
import { NoteThread, threadsOf, useAnnotate } from "./WikiView";

const WIDTH = "codenib.agent-width";
const MIN = 300;

/** The width it has, or would open with. */
export const agentWidth = () => Number(localStorage.getItem(WIDTH)) || 400;

function useWidth() {
  const [width, setWidth] = useState(() => Number(localStorage.getItem(WIDTH)) || 400);
  const max = Math.max(MIN, Math.min(720, window.innerWidth * 0.5));
  return [Math.min(max, Math.max(MIN, width)), setWidth] as const;
}

/** The pane's right edge, to drag. */
function Edge({ width, setWidth }: { width: number; setWidth: (w: number) => void }) {
  const from = useRef<{ x: number; width: number } | null>(null);
  return (
    <div
      className="agent-edge"
      role="separator"
      aria-orientation="vertical"
      aria-label="Agent panel width"
      onPointerDown={(e) => {
        e.preventDefault();
        e.currentTarget.setPointerCapture(e.pointerId);
        from.current = { x: e.clientX, width };
        document.documentElement.classList.add("is-resizing");
        e.currentTarget.dataset.dragging = "yes";
      }}
      onPointerMove={(e) => from.current && setWidth(Math.max(MIN, from.current.width + e.clientX - from.current.x))}
      onPointerUp={(e) => {
        from.current = null;
        e.currentTarget.removeAttribute("data-dragging");
        document.documentElement.classList.remove("is-resizing");
        localStorage.setItem(WIDTH, String(width));
      }}
      onDoubleClick={() => setWidth(400)}
    />
  );
}

/** The task the person is on, left of the file or page they opened from it:
 *  the conversation keeps its place and files come and go beside it. Nobody
 *  says whether a message is a question or a change; the agent can tell. */
export function AgentPanel({ repo, wide = false }: {
  repo: string;
  /** As the task's own page, under the file opened from it. */
  wide?: boolean;
}) {
  const { startTask, data, repos, call, go, refreshNotes, refreshCheckouts, taskAgent, checkouts } = useStore();
  const { screen: shown, picked: chosen, seed, talks } = useAgent();
  const [width, setWidth] = useWidth();
  const d = data[repo];
  const notes = d?.notes;
  const annotations = notes?.annotations ?? [];
  const screen = shown?.repo === repo ? shown : null;
  const picked = screen ? chosen : null;
  // What goes along can be left out, until something else is on screen.
  const here = screenKey(screen);
  const [left, setLeft] = useState("");
  const along = screen && (screen.file || screen.page) && (picked || left !== here) ? screen : null;

  const talk = talks[repo] ?? null;
  const { task, events, missing, running, asks, reading, saying, doing } = useTaskEvents(repo, talk ?? undefined);
  const session = useSession(repo, task, events.length);
  const talkAt = checkouts[repo]?.find((c) => c.task === talk)?.key;
  const talkPlace = useMemo(() => ({ repo, task: talk ?? undefined, worktree: task?.worktree, at: talkAt }), [repo, talk, task?.worktree, talkAt]);
  const waiting = useWaiting(repo, task?.id);
  const findFile = useFindFile(repo, changedPaths(task));
  const answerDone = useAnswerDone(repo, task);
  const base = task ? repoPath(d, `/tasks/${task.id}`) : null;
  const first = task ? taskInput(task, annotations) : undefined;
  const annotate = useAnnotate(repo, screen?.at ?? "");

  // The box is the one of the task's own screen: its draft comes along, and
  // words typed while a new task starts stay in it.
  const [text, setText] = useState(() => draftOf(talk).text);
  const [boxOf, setBoxOf] = useState(talk);
  if (boxOf !== talk) {
    setBoxOf(talk);
    setText(draftOf(talk).text || (boxOf === null ? text : ""));
  }
  useEffect(() => {
    if (talk) keepDraft(talk, { text });
  }, [talk, text]);
  const onAnswer = useAnswer(repo, task);
  const settings = useTaskSettings(repo, task, useNextSettings(taskAgent));
  const [busy, setBusy] = useState(false);
  const [options, setOptions] = useState(false);
  /** Sent, and not among the agent's steps yet. */
  const [pending, setPending] = useState<string | null>(null);
  /** The file the agent was last told the person is looking at. */
  const told = useRef("");
  const box = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    if (seed.n === 0) return;
    if (seed.text) setText(seed.text);
    const timer = window.setTimeout(() => writeIn(box.current), 40);
    return () => window.clearTimeout(timer);
  }, [seed]);
  useEffect(() => {
    setPending(null);
    told.current = "";
  }, [talk]);
  // Follow what is on screen: a file or a document the conversation is not
  // about yet goes along once, when the person moved to it.
  const withAbout = useCallback(
    (words: string) => {
      // A slash command goes as typed, or it would not be one; what is on
      // screen then waits for the next ordinary message.
      if (!along || /^\/[A-Za-z]/.test(words)) return words;
      const opened = first?.on.path ?? "";
      const moved =
        told.current !== here &&
        ((along.file && opened !== along.file) ||
          (!along.file && along.page && first?.on.page !== along.page && opened !== (along.file ?? along.doc)));
      return (picked || moved ? aboutLines(along, picked) : "") + words;
    },
    [along, first, here, picked],
  );
  const send = useCallback(
    async (words: string) => {
      const command = /^\/[A-Za-z]/.test(words);
      setBusy(true);
      setPending(words);
      try {
        if (task && base && takesMessages(task, annotations)) {
          const message = withAbout(words);
          setPending(message);
          await call(repo, "POST", `${base}/messages`, { text: message });
        } else {
          // A conversation that cannot go on (its change was discarded, say)
          // is taken up by a new task that gets to read it.
          const last = first
            ? annotations.filter((a) => threadRoot(a, annotations).id === threadRoot(first, annotations).id).pop()
            : undefined;
          const agent = (task?.agent as WriterId | undefined) ?? taskAgent;
          const made = await annotate("ask", words, along ? anchorOf(along, picked) : (first?.on ?? {}), last?.id, agent);
          if (made.task) talkTo(repo, made.task);
        }
        if (!command) {
          told.current = here;
          pick(null);
        }
        await Promise.all([refreshNotes(repo), refreshCheckouts(repo)]);
      } catch (e) {
        setText((now) => now || words);
        setPending(null);
        toast.error(message(e));
      } finally {
        setBusy(false);
      }
    },
    [task, base, annotations, along, picked, here, first, taskAgent, annotate, call, repo, refreshNotes, refreshCheckouts, withAbout],
  );

  const submit = (now = false) => {
    const words = text.trim();
    if (busy || !(words || (now && waiting))) return;
    setText("");
    if (!running || !task) return void send(words);
    if (words) {
      sendLater(repo, task.id, withAbout(words));
      if (!/^\/[A-Za-z]/.test(words)) told.current = here;
      pick(null);
    }
    if (now) void sendNow(call, d, repo, task.id).catch((e) => toast.error(message(e)));
  };
  const carryOut = async () => {
    setBusy(true);
    setPending(GO_AHEAD.text);
    try {
      await call(repo, "POST", `${base}/messages`, GO_AHEAD);
      await refreshNotes(repo);
    } catch (e) {
      setPending(null);
      toast.error(message(e));
    } finally {
      setBusy(false);
    }
  };
  const takeWaiting = async () => {
    const back = task ? await takeBack(call, d, repo, task.id) : "";
    if (back) setText((t) => [back, t].filter(Boolean).join("\n\n"));
  };
  const stop = () => {
    if (base) void call(repo, "POST", `${base}/stop`).catch((e) => toast.error(message(e)));
    if (waiting) void takeWaiting();
  };

  const open = (file: string, line?: number) => {
    const checkout = task?.worktree ? checkouts[repo]?.find((c) => c.task === task.id)?.key : undefined;
    go({ kind: "files", repo, page: "", file, line, checkout: checkout && task?.diff?.files?.length ? checkout : undefined });
  };
  // A path the agent names opens that file, at the lines it names.
  const openNamed = (e: React.MouseEvent) => {
    const named = clickedFile(e, findFile);
    if (named) open(named.file, named.line);
  };
  // What a change to kernel code is told of stays, to step through its lines.
  const kernelBase = wide && !running && task?.status === "needs_review" && task.worktree && changedPaths(task).some(isKernelCode) ? base : null;
  const kernels = useKernels(repo, kernelBase, events.filter((e) => e.kind === "edit").length);
  const paths = useDataPaths(repo, kernelBase, task?.finished);

  const onPage = (e: React.MouseEvent) => {
    const blank = (e.target as HTMLElement).matches(".ag-log, .ag-steps, .tv-tail");
    if (blank && !window.getSelection()?.toString()) box.current?.focus({ preventScroll: true });
    else openNamed(e);
  };

  const shownEvents =
    task && pending && !events.some((e) => e.kind === "you" && e.text === pending) && pending !== first?.text
      ? [...events, { seq: Number.MAX_SAFE_INTEGER, at: "", kind: "you" as const, text: pending }]
      : events;
  const files = task?.diff?.files?.length ?? 0;
  // Its column begins where it did on the task's own screen, and stays there
  // when the docs and files are shown or put away.
  const asked = useContextPane(true);
  const [side] = useState(asked);
  const onFile = screen?.file
    ? threadsOf(fileThreadRoots(annotations, screen.file, screen.at), annotations, notes?.tasks ?? [])
    : [];
  const ready = !!notes;
  const where = taskEnv(task, annotations, checkouts[repo] ?? [], repos.find((r) => r.path === repo)?.alias ?? null);

  // The conversation is a page: what comes next is written on its last line.
  const last = (
    <>
      {!wide && task && !running && task.status === "needs_review" && files > 0 && (
        <button type="button" className="ag-diff" onClick={() => go({ kind: "review", repo, task: task.id })}>
          <span>
            {files} {files === 1 ? "file" : "files"} changed
          </span>
          <span className="ag-diff-go">Review</span>
        </button>
      )}

      {task && planWaits(task) && !running && !busy && (
        <button type="button" className="ag-diff" onClick={() => void carryOut()}>
          <span>The plan waits for you</span>
          <span className="ag-diff-go">Carry out the plan</span>
        </button>
      )}

      <Composer
        className="tv-box"
        repo={repo}
        thread={task?.id}
        settings={settings}
        agent={(task?.agent as WriterId | undefined) ?? taskAgent}
        text={text}
        setText={setText}
        box={box}
        disabled={!ready}
        canSend={!busy}
        placeholder={
          !ready
            ? repos.find((r) => r.path === repo)?.status === "failed"
              ? "The project did not open"
              : "Starting CodeNib…"
            : running
              ? workingHint(task, agentName(task?.agent))
              : task && planWaits(task)
                ? ["Go ahead, or say what to change", "Go ahead, or change it"]
                : task
                  ? "Follow up"
                  : ["Ask, or say what to change", "Ask anything"]
        }
        running={running}
        hears={hearsAtOnce(task)}
        onSend={() => submit()}
        onSendNow={task?.kind === "change" ? () => submit(true) : undefined}
        onStop={task?.kind === "change" ? stop : undefined}
        onEscape={running ? () => void (refuse(box.current) || stop()) : undefined}
        asks={asks}
        waiting={waiting}
        onTakeBack={takeWaiting}
        chips={
          along && (
            <span className="ag-chip" title={picked ? picked.quote.slice(0, 600) : (along.file ?? along.title)}>
              <FileText />
              {/* A file's name is a name, as on its tab; lines of it are a place in code. */}
              <span className={along.file && picked?.start ? "mono" : undefined}>{screenLabel(along, picked)}</span>
              {!along.file && picked && <span className="ag-chip-quote">“{picked.quote}”</span>}
              <button type="button" aria-label="Leave it out" onClick={() => (picked ? pick(null) : setLeft(here))}>
                <X />
              </button>
            </span>
          )
        }
        options={
          options &&
          !task && (
            <div className="ag-row">
              <ModelPick repo={repo} agent={taskAgent} change />
            </div>
          )
        }
        foot={
          !task && (
            <>
              <AgentPick repo={repo} />
              <IconButton label="Model, effort and mode" on={options} onClick={() => setOptions((x) => !x)}>
                <SlidersHorizontal />
              </IconButton>
            </>
          )
        }
      />
    </>
  );

  return (
    <aside
      className="agent-panel"
      aria-label="Agent"
      data-wide={wide ? (side ? "side" : "yes") : undefined}
      style={wide ? undefined : { width }}
    >
      {!wide && <Edge width={width} setWidth={setWidth} />}
      <header className="ag-head" data-tauri-drag-region="deep">
        <SidebarToggle />
        <TaskSwitch repo={repo} current={talk} onPick={(id) => talkTo(repo, id)} />
        {answerDone && (
          <IconButton label="Done with this answer" onClick={answerDone}>
            <Check />
          </IconButton>
        )}
        <IconButton label="New thread" keys="⌘N" onClick={() => (talkTo(repo, null), startTask(repo))}>
          <Plus />
        </IconButton>
        <IconButton label="Hide the task" keys={"⌥⌘\\"} onClick={closeAgent}>
          <X />
        </IconButton>
      </header>

      {task ? (
        <div className="ag-log" onClick={onPage}>
          <TalkPlace.Provider value={talkPlace}>
          <StepList
            className={wide ? "tv-events ag-steps" : "ag-steps"}
            taskId={task.id}
            events={shownEvents} saying={saying} doing={doing}
            missing={missing}
            running={running}
            waiting={`${agentName(task.agent)} is reading`}
            since={task.started}
            reading={reading}
            findFile={findFile}
            agent={task.agent}
            onAnswer={onAnswer}
            onStop={task.kind === "change" ? stop : undefined}
            first={first?.text}
            lead={<FirstWords first={first} />}
            onPage={(page) => go({ kind: "page", repo, page })}
            tail={
              <>
                {task.checks && !running && <Checks checks={task.checks} />}
                {kernelBase && <Kernels reach={kernels} onOpen={open} />}
                {kernelBase && <FarReads paths={paths} onOpen={open} />}
                {last}
              </>
            }
          />
          </TalkPlace.Provider>
        </div>
      ) : (
        <div className="ag-log ag-start" onClick={onPage}>
          {pending && (
            <ol className="tp-events ag-steps">
              <li className="tp-say" data-kind="you">
                <p className="tp-say-text">{pending}</p>
              </li>
              <li className="tp-thinking">Sending…</li>
            </ol>
          )}
          {!pending &&
            onFile.map((thread) => (
              <section key={thread.root.id} className="note file-note ag-note">
                {thread.root.on.start_line && (
                  <button
                    type="button"
                    className="ag-about"
                    onClick={(e) => {
                      e.stopPropagation();
                      go({ kind: "files", repo, page: "", file: screen!.file, line: thread.root.on.start_line });
                    }}
                  >
                    Line {thread.root.on.start_line}
                  </button>
                )}
                <NoteThread repo={repo} thread={thread} onReview={(id) => go({ kind: "review", repo, task: id })} />
              </section>
            ))}
          <div className="tv-tail">{last}</div>
        </div>
      )}

      {wide && task && (
        <footer className="ag-bar">
          <StatusMark status={taskNeed(task, annotations)} />
          <span>{running ? `${agentName(task.agent)} ${task.asking?.length ? "asks for your OK" : "is working"}` : task.status === "needs_review" ? "For your review" : "Resting"}</span>
          <SessionBar repo={repo} task={task} where={where} events={events} session={session} />
        </footer>
      )}
    </aside>
  );
}
