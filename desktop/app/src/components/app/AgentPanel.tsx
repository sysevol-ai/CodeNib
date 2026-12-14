import { ArrowUp, FileText, Maximize2, SlidersHorizontal, Square, X } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { aboutLines, anchorOf, closeAgent, pick, screenKey, screenLabel, splitAbout, talkTo, useAgent } from "@/lib/agent";
import { message, type WriterId } from "@/lib/backend";
import {
  agentName,
  fileThreadRoots,
  GO_AHEAD,
  isAnswer,
  planWaits,
  takesMessages,
  taskInput,
  taskNeed,
  taskTitle,
  threadRoot,
} from "@/lib/model";
import { repoPath, useStore } from "@/lib/store";
import { cn } from "@/lib/utils";
import { IconButton } from "./IconButton";
import { ModelPick } from "./ModelPick";
import { StatusMark } from "./StatusMark";
import { TaskList } from "./TaskList";
import { Checks, LedTasks, StepList, tasksAtWork, useTaskEvents } from "./TaskPane";
import { useComposerMenu } from "./ComposerMenu";
import { PATH_TYPE } from "./RepoFiles";
import { agentProblem, NoteThread, threadsOf, useAnnotate } from "./WikiView";

const WIDTH = "codenib.agent-width";
const MIN = 300;

function useWidth() {
  const [width, setWidth] = useState(() => Number(localStorage.getItem(WIDTH)) || 400);
  const max = Math.max(MIN, Math.min(720, window.innerWidth * 0.5));
  return [Math.min(max, Math.max(MIN, width)), setWidth] as const;
}

/** The panel's left edge, to drag. */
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
      }}
      onPointerMove={(e) => from.current && setWidth(Math.max(MIN, from.current.width + from.current.x - e.clientX))}
      onPointerUp={() => {
        from.current = null;
        document.documentElement.classList.remove("is-resizing");
        localStorage.setItem(WIDTH, String(width));
      }}
      onDoubleClick={() => setWidth(400)}
    />
  );
}

/** The agent, beside whatever the window shows: one conversation and one box.
 *  Nobody says whether it is a question or a change; the agent can tell. */
export function AgentPanel({ repo }: { repo: string }) {
  const { data, call, go, refreshNotes, refreshCheckouts, taskAgent, setTaskAgent, agents, checkouts } = useStore();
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
  const { task, events, missing, running } = useTaskEvents(repo, talk ?? undefined);
  const base = task ? repoPath(d, `/tasks/${task.id}`) : null;
  const first = task ? taskInput(task, annotations) : undefined;
  const need = task ? taskNeed(task, annotations) : null;
  const annotate = useAnnotate(repo, screen?.at ?? "");

  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [options, setOptions] = useState(false);
  /** Sent, and not among the agent's steps yet. */
  const [pending, setPending] = useState<string | null>(null);
  /** Typed while the agent works: sent when it is done. */
  const [waiting, setWaiting] = useState("");
  /** The conversation the waiting message was written in: it is not sent in
   *  another one the person opened meanwhile. */
  const waitingIn = useRef<string | null>(null);
  /** The file the agent was last told the person is looking at. */
  const told = useRef("");
  const box = useRef<HTMLTextAreaElement>(null);
  const composer = useComposerMenu({
    repo,
    agent: (task?.agent as WriterId | undefined) ?? taskAgent,
    text,
    setText,
    box,
  });

  useEffect(() => {
    if (seed.n === 0) return;
    if (seed.text) setText(seed.text);
    const timer = window.setTimeout(() => box.current?.focus(), 40);
    return () => window.clearTimeout(timer);
  }, [seed]);
  useEffect(() => {
    setPending(null);
    setWaiting("");
    told.current = "";
  }, [talk]);
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 220)}px`;
  }, [text, width]);

  const send = useCallback(
    async (words: string) => {
      const was = words;
      // A slash command goes as typed, or it would not be one; what is on
      // screen then waits for the next ordinary message.
      const command = /^\/[A-Za-z]/.test(words);
      setBusy(true);
      setPending(words);
      try {
        if (task && base && takesMessages(task, annotations)) {
          // Follow what is on screen: a file or a document the conversation is
          // not about yet goes along once, when the person moved to it.
          const shown = along?.file ?? along?.doc;
          const opened = first?.on.path ?? "";
          const about =
            !command &&
            along &&
            (picked ||
              (told.current !== here &&
                ((along.file && opened !== along.file) ||
                  (!along.file && along.page && first?.on.page !== along.page && opened !== shown))));
          const message = (about && along ? aboutLines(along, picked) : "") + words;
          setPending(message);
          await call(repo, "POST", `${base}/messages`, { text: message });
        } else {
          // A conversation that cannot go on (its change was merged, say) is
          // taken up by a new task that gets to read it.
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
        setText((now) => now || was);
        setPending(null);
        toast.error(message(e));
      } finally {
        setBusy(false);
      }
    },
    [task, base, annotations, along, picked, here, first, taskAgent, annotate, call, repo, refreshNotes, refreshCheckouts],
  );

  const submit = () => {
    const words = text.trim();
    if (!words || busy) return;
    setText("");
    if (running) {
      waitingIn.current = talk;
      setWaiting((was) => (was ? `${was}\n\n${words}` : words));
    } else void send(words);
  };
  useEffect(() => {
    if (!waiting || waitingIn.current !== talk) return;
    if (running || busy || task?.error === "stopped by you") return;
    setWaiting("");
    void send(waiting);
  }, [waiting, talk, running, busy, task?.error, send]);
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
  const stop = () => {
    if (waiting) setText((t) => t || waiting);
    setWaiting("");
    if (base) void call(repo, "POST", `${base}/stop`).catch((e) => toast.error(message(e)));
  };

  // An answer shown here is read: it leaves Needs you by itself.
  const read = task && need === "needs" && isAnswer(task, annotations) && first ? threadRoot(first, annotations).id : "";
  useEffect(() => {
    const path = read && repoPath(d, `/annotations/${read}`);
    if (!path) return;
    const timer = window.setTimeout(() => {
      if (!document.hasFocus()) return;
      void call(repo, "PATCH", path, { status: "resolved" })
        .then(() => refreshNotes(repo))
        .catch(() => undefined);
    }, 1500);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [read, events.length]);

  // A path the agent names opens that file, at the lines it names.
  const openNamed = (e: React.MouseEvent) => {
    const el = (e.target as HTMLElement).closest("code, .mono");
    if (!el || window.getSelection()?.toString()) return;
    const m = /^([\w@.+/-]+?)(?::(\d+)(?:-\d+)?)?$/.exec(el.textContent?.trim() ?? "");
    const path = m && (d?.files?.some((f) => f.path === m[1]) ? m[1] : "");
    if (!path) return;
    const checkout = task?.worktree ? checkouts[repo]?.find((c) => c.task === task.id)?.key : undefined;
    const changed = !!checkout && !!task?.diff?.files?.length;
    go({ kind: "files", repo, page: "", file: path, line: m[2] ? Number(m[2]) : undefined, checkout: changed ? checkout : undefined });
  };

  const opening = splitAbout(first?.text ?? "");
  const shownEvents =
    task && pending && !events.some((e) => e.kind === "you" && e.text === pending) && pending !== first?.text
      ? [...events, { seq: Number.MAX_SAFE_INTEGER, at: "", kind: "you" as const, text: pending }]
      : events;
  const files = task?.diff?.files?.length ?? 0;
  const onFile = screen?.file
    ? threadsOf(fileThreadRoots(annotations, screen.file, screen.at), annotations, notes?.tasks ?? [])
    : [];
  const ready = !!notes;
  const problem = agentProblem(agents, taskAgent);

  return (
    <aside className="agent-panel" aria-label="Agent" style={{ width }}>
      <Edge width={width} setWidth={setWidth} />
      <TaskList
        repo={repo}
        current={talk}
        onPick={(id) => talkTo(repo, id)}
        onNew={() => (talkTo(repo, null), box.current?.focus())}
        onClose={closeAgent}
      />
      {task && (
        <header className="ag-head">
          <span className="ag-title" title={taskTitle(task, annotations)}>
            {need && need !== "done" && <StatusMark status={need} />}
            <span>{taskTitle(task, annotations)}</span>
          </span>
          <IconButton label="Open it whole" onClick={() => go({ kind: "task", repo, task: task.id })}>
            <Maximize2 />
          </IconButton>
        </header>
      )}

      {task ? (
        <div className="ag-log" onClick={openNamed}>
          <StepList
            className="ag-steps"
            events={shownEvents}
            missing={missing}
            running={running}
            waiting={`${agentName(task.agent)} is reading`}
            since={task.started}
            lead={
              first && (
                <li className="tp-say" data-kind={first.author === "agent" ? "lead" : "you"}>
                  {(first.on.path || opening.about) && (
                    <span className="ag-about mono">
                      {first.on.path
                        ? `${first.on.path}${first.on.start_line ? `:${first.on.start_line}${first.on.end_line && first.on.end_line !== first.on.start_line ? `-${first.on.end_line}` : ""}` : ""}`
                        : opening.about}
                    </span>
                  )}
                  {first.author === "agent" && <span className="tp-say-who">Lead agent</span>}
                  <p className="tp-say-text">{opening.words}</p>
                </li>
              )
            }
            onPage={(page) => go({ kind: "page", repo, page })}
          />
          {task.checks && !running && <Checks checks={task.checks} />}
          <LedTasks repo={repo} task={task} onOpen={(id) => talkTo(repo, id)} />
        </div>
      ) : (
        <div className="ag-log ag-start" onClick={openNamed}>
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
                    className="ag-about mono"
                    onClick={(e) => {
                      e.stopPropagation();
                      go({ kind: "files", repo, page: "", file: screen!.file, line: thread.root.on.start_line });
                    }}
                  >
                    Line {thread.root.on.start_line}
                  </button>
                )}
                <NoteThread
                  repo={repo}
                  thread={thread}
                  onReview={(id) => go({ kind: "review", repo, task: id })}
                  onOpen={thread.task ? () => talkTo(repo, thread.task!.id) : undefined}
                />
              </section>
            ))}
        </div>
      )}

      {task && !running && task.status === "needs_review" && files > 0 && (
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

      <form
        className="ag-box"
        onDragOver={(e) => {
          if (e.dataTransfer.types.includes(PATH_TYPE)) (e.preventDefault(), (e.dataTransfer.dropEffect = "copy"));
        }}
        onDrop={(e) => {
          const path = e.dataTransfer.getData(PATH_TYPE);
          if (!path) return;
          e.preventDefault();
          const el = box.current;
          const at = el?.selectionStart ?? text.length;
          const before = text.slice(0, at);
          const mention = `${before && !/\s$/.test(before) ? " " : ""}@${path} `;
          setText(before + mention + text.slice(at));
          window.requestAnimationFrame(() => {
            el?.focus();
            el?.setSelectionRange(at + mention.length, at + mention.length);
          });
        }}
        onSubmit={(e) => {
          e.preventDefault();
          submit();
        }}
      >
        {waiting && (
          <div className="ag-waiting">
            <span title={waiting}>Next: {waiting}</span>
            <button type="button" aria-label="Don't send it" onClick={() => (setText((t) => t || waiting), setWaiting(""))}>
              <X />
            </button>
          </div>
        )}
        {composer.menu}
        {along && (
          <span className="ag-chip" title={picked ? picked.quote.slice(0, 600) : (along.file ?? along.title)}>
            <FileText />
            <span className={along.file ? "mono" : undefined}>{screenLabel(along, picked)}</span>
            {!along.file && picked && <span className="ag-chip-quote">“{picked.quote}”</span>}
            <button type="button" aria-label="Leave it out" onClick={() => (picked ? pick(null) : setLeft(here))}>
              <X />
            </button>
          </span>
        )}
        <textarea
          ref={box}
          rows={2}
          value={text}
          disabled={!ready}
          aria-label="Message to the agent"
          placeholder={
            !ready
              ? "Starting CodeNib…"
              : task && planWaits(task)
                ? "Go ahead, or say what to change in the plan"
                : task
                  ? "Follow up · @ for files, / for commands"
                : "Ask, or say what to change · @ for files, / for commands"
          }
          onChange={(e) => (setText(e.target.value), composer.track(e))}
          onSelect={composer.track}
          onKeyDown={(e) => {
            // Enter also ends a word typed with an input method.
            if (e.nativeEvent.isComposing || e.keyCode === 229) return;
            if (composer.onKey(e)) return;
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              submit();
            } else if (e.key === "Escape" && running) {
              e.preventDefault();
              stop();
            }
          }}
        />
        {options && !task && (
          <div className="ag-row">
            <ModelPick agent={taskAgent} change />
          </div>
        )}
        <div className="ag-row">
          {task ? (
            <span className="ag-who">{agentName(task.agent)}</span>
          ) : (
            <>
              <select
                className="model-pick"
                aria-label="Agent"
                title={problem ?? "The agent that works on this Mac"}
                value={taskAgent}
                onChange={(e) => setTaskAgent(e.target.value as WriterId)}
              >
                {(["claude-code", "codex"] as WriterId[]).map((id) => (
                  <option key={id} value={id}>
                    {agentName(id)}
                  </option>
                ))}
              </select>
              <IconButton label="Model, effort and mode" on={options} onClick={() => setOptions((x) => !x)}>
                <SlidersHorizontal />
              </IconButton>
            </>
          )}
          {running && task?.kind === "change" && !text.trim() ? (
            <button
              type="button"
              className="ag-send"
              aria-label="Stop"
              title={tasksAtWork(task, notes) ? "Stop only the lead agent (Esc); its tasks go on" : "Stop (Esc)"}
              onClick={stop}
            >
              <Square />
            </button>
          ) : (
            <button
              type="submit"
              className={cn("ag-send", text.trim() && "is-on")}
              aria-label="Send"
              title={running ? "Send when it is done (↩)" : "Send (↩)"}
              disabled={!text.trim() || busy || !ready}
            >
              <ArrowUp />
            </button>
          )}
        </div>
      </form>
    </aside>
  );
}
