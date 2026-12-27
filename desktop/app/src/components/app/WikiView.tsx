import { GripVertical, Maximize2, MessageCircleQuestion, PencilLine, RotateCw, StickyNote, Sparkles, X } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Kbd } from "@/components/ui/kbd";
import { Textarea } from "@/components/ui/textarea";
import { message, type AgentStatus, type WriterId } from "@/lib/backend";
import { askAgent, showOnScreen } from "@/lib/agent";
import { agentName, ago, taskNeed, type Anchor, type Annotation, type Page, type Task } from "@/lib/model";
import { cachedPage, fetchPage, rememberPage } from "@/lib/pageCache";
import { repoPath, stillWriting, useStore, viewCheckout } from "@/lib/store";
import { cn } from "@/lib/utils";
import { Markdown, splitBlocks, type MdBlock } from "./markdown";
import { SourceMark } from "./SourceMark";
import { useChangedRanges } from "./Checkouts";
import { DesignPlanCallout, DocHealthCallout, PromoteButton, RelatedDocs } from "./DocsChain";
import { StatusMark } from "./StatusMark";
import { taskEffort, taskMode, taskModel } from "@/lib/taskModel";
import { ModelPick } from "./ModelPick";
import { StepList, useTaskEvents } from "./TaskPane";

export type Kind = "ask" | "change" | "note" | "revise";

const KIND: Record<Kind, { api: "request" | "change" | "note" | "revise"; placeholder: string; send: string }> = {
  revise: { api: "revise", placeholder: "What should this passage say better?", send: "Improve" },
  ask: { api: "request", placeholder: "Ask, or say what to change", send: "Send" },
  change: { api: "change", placeholder: "Describe the change you want", send: "Request change" },
  note: { api: "note", placeholder: "Write a note that every later task on this page reads", send: "Save note" },
};

const squash = (text: string) => text.replace(/\s+/g, " ").trim();

/** The change "Write it into the doc" sends; the agent also gets the thread. */
const RECORD_IN_DOC =
  "Write what this thread settled into this document: put each decision in the section it belongs to, " +
  "in the document's own voice, and remove any open question it answers. Change only this document; build nothing yet.";

/** The words a reader sees in a block of Markdown, for anchoring a note. */
function plain(markdown: string): string {
  return squash(
    markdown
      .replace(/^```.*$/gm, "")
      .replace(/!\[([^\]]*)\]\([^)]*\)/g, "$1")
      .replace(/\[([^\]]*)\]\([^)]*\)/g, "$1")
      .replace(/^#+\s*/gm, "")
      .replace(/^\s*([-*+]|\d+\.)\s+/gm, "")
      .replace(/[`*_|>]/g, ""),
  );
}

/** Why the chosen agent cannot take a task now, or null when it can. */
export function agentProblem(agents: AgentStatus[] | null, id: WriterId): string | null {
  const agent = agents?.find((a) => a.id === id);
  if (!agents || !agent) return null;
  if (!agent.installed) return `${agent.name} is not installed on this Mac. Open Accounts to install it.`;
  if (!agent.signed_in) return `${agent.name} is not signed in. Open Accounts to sign in.`;
  return null;
}

/** Save an annotation and, for a question or a change, send it to the chosen
 *  agent, which works on the worktree or branch `at` ("" for the Wiki's). */
export function useAnnotate(repo: string, at = "") {
  const { data, call, refreshNotes, agents, taskAgent, setAccountsOpen } = useStore();
  return useCallback(
    async (kind: Kind, text: string, on: Anchor, replyTo?: string, agent: WriterId = taskAgent) => {
      const d = data[repo];
      const base = repoPath(d, "");
      if (!base) throw new Error("This project is not open yet");
      const problem = kind === "note" ? null : agentProblem(agents, agent);
      if (problem) {
        setAccountsOpen(true);
        throw new Error(problem);
      }
      const save = (as: string) =>
        call<Annotation>(repo, "POST", `${base}/annotations`, {
          kind: as,
          text,
          on: at && !on.at ? { ...on, at } : on,
          reply_to: replyTo ?? null,
        });
      const api = KIND[kind].api;
      // A CodeNib on a host may be older than this window and not know a
      // request; it takes a change, whose agent may still change nothing.
      const created = await save(api).catch((e) => {
        if (api === "request" && /literal_error|\b422\b|Input should be/.test(String(e))) return save("change");
        throw e;
      });
      if (kind !== "note") {
        const task = await call<Task & { routed?: boolean }>(repo, "POST", `${base}/tasks`, {
          annotations: [created.id],
          agent,
          model: taskModel(agent),
          effort: taskEffort(agent),
          mode: api === "note" ? "" : taskMode(agent),
        });
        if (task.routed) {
          // Near an open change: the same agent session and worktree take it,
          // so there is one branch to review instead of two to merge.
          toast(`Added to the open change it is near; ${agentName(task.agent)} continues in the same worktree.`);
        }
        created.task = task.id;
      }
      await refreshNotes(repo);
      return created;
    },
    [repo, at, data, call, refreshNotes, agents, taskAgent, setAccountsOpen],
  );
}

export function Composer({
  kind,
  onSend,
  onClose,
  initial = "",
}: {
  kind: Kind;
  onSend: (text: string, agent: WriterId) => Promise<unknown>;
  onClose: () => void;
  initial?: string;
}) {
  const { taskAgent, setTaskAgent, agents, view } = useStore();
  // Starts on the last agent used; a pick here becomes the next default.
  const [agent, setAgent] = useState<WriterId>(taskAgent);
  const [text, setText] = useState(initial);
  const [busy, setBusy] = useState(false);
  const box = useRef<HTMLTextAreaElement>(null);
  const copy = KIND[kind];
  // A menu that just closed may still hold focus for a moment.
  useEffect(() => {
    const timer = window.setTimeout(() => box.current?.focus(), 40);
    return () => window.clearTimeout(timer);
  }, []);
  const send = async () => {
    if (!text.trim() || busy) return;
    setBusy(true);
    try {
      await onSend(text.trim(), agent);
      onClose();
    } catch (error) {
      toast.error(message(error));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="composer">
      <Textarea
        ref={box}
        rows={2}
        value={text}
        placeholder={copy.placeholder}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) void send();
          if (e.key === "Escape") onClose();
        }}
      />
      <div className="composer-row">
        <span className="composer-hint">
          {kind === "note" ? "Saved in the project's .codenib/notes/." : "Runs on this Mac with"}{" "}
          {kind !== "note" && (
            <span className="agent-pick" role="radiogroup" aria-label="Send to">
              {(["claude-code", "codex"] as WriterId[]).map((id) => {
                const problem = agentProblem(agents, id);
                return (
                  <button
                    key={id}
                    type="button"
                    role="radio"
                    aria-checked={agent === id}
                    className={cn("agent-pick-option", agent === id && "is-on", problem && "is-off")}
                    title={problem ?? `Send to ${agentName(id)}`}
                    onClick={() => {
                      setAgent(id);
                      setTaskAgent(id);
                    }}
                  >
                    {agentName(id)}
                  </button>
                );
              })}
            </span>
          )}
          {kind !== "note" && <ModelPick repo={"repo" in view ? view.repo : ""} agent={agent} change={kind !== "revise"} />}
          <Kbd>⌘</Kbd>
          <Kbd>Enter</Kbd>
        </span>
        <Button variant="ghost" size="sm" onClick={onClose}>
          Cancel
        </Button>
        <Button size="sm" onClick={() => void send()} disabled={busy || !text.trim()}>
          {busy ? "Sending…" : copy.send}
        </Button>
      </div>
    </div>
  );
}

/** One block of the page with its Notion-style handle. */
function Block({
  children,
  label,
  className,
  onCompose,
  composing,
  index,
}: {
  children: ReactNode;
  label: string;
  className?: string;
  onCompose: (kind: Kind | null) => void;
  composing: ReactNode;
  index: number;
}) {
  const [open, setOpen] = useState(false);
  return (
    <div
      className={cn("block", (open || composing) && "is-active", className)}
      data-block={index}
      onKeyDown={(e) => {
        if (!open) return;
        const kind = ({ "1": "ask", "2": "note" } as Record<string, Kind>)[e.key];
        if (kind) {
          e.preventDefault();
          setOpen(false);
          onCompose(kind);
        }
      }}
    >
      <DropdownMenu open={open} onOpenChange={setOpen}>
        <DropdownMenuTrigger asChild>
          <button type="button" className="block-handle" aria-label={`Ask or note on ${label}`}>
            <GripVertical />
          </button>
        </DropdownMenuTrigger>
        <DropdownMenuContent
          side="bottom"
          align="start"
          sideOffset={6}
          className="block-menu"
          // The composer takes focus; the handle must not take it back.
          onCloseAutoFocus={(e) => e.preventDefault()}
        >
          <DropdownMenuItem onSelect={() => onCompose("ask")}>
            <MessageCircleQuestion />
            Ask
            <Kbd className="ml-auto">1</Kbd>
          </DropdownMenuItem>
          <DropdownMenuItem onSelect={() => onCompose("note")}>
            <StickyNote />
            Leave a note
            <Kbd className="ml-auto">2</Kbd>
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      {children}
      {composing}
    </div>
  );
}

export interface Thread {
  root: Annotation;
  replies: Annotation[];
  task?: Task;
}

function threadsFor(annotations: Annotation[], tasks: Task[], page: string): Thread[] {
  const roots = annotations.filter(
    (a) => !a.reply_to && a.on.page === page && ["question", "change", "request", "note"].includes(a.kind) && a.status !== "resolved",
  );
  return threadsOf(roots, annotations, tasks);
}

/** Each root with its replies, oldest first, and the latest task on them. */
export function threadsOf(roots: Annotation[], annotations: Annotation[], tasks: Task[]): Thread[] {
  const children = new Map<string, Annotation[]>();
  for (const a of annotations) {
    if (!a.reply_to) continue;
    children.set(a.reply_to, [...(children.get(a.reply_to) ?? []), a]);
  }
  return roots.map((root) => {
    const replies: Annotation[] = [];
    const queue = [...(children.get(root.id) ?? [])];
    while (queue.length) {
      const next = queue.shift()!;
      replies.push(next);
      queue.push(...(children.get(next.id) ?? []));
    }
    replies.sort((a, b) => (a.created < b.created ? -1 : 1));
    const ids = [root.id, ...replies.map((r) => r.id)];
    const related = tasks.filter((t) => t.inputs.some((i) => ids.includes(i)));
    const task = related.sort((a, b) => (a.created < b.created ? 1 : -1))[0];
    return { root, replies, task };
  });
}

function whoLine(a: Annotation): string {
  const when = ago(a.created);
  const draft = a.status === "draft" ? " · not sent" : "";
  if (a.kind === "question" || a.kind === "request") return `${a.reply_to ? "You asked again" : "You asked"} · ${when}${draft}`;
  if (a.kind === "change") return `You asked for a change · ${when}${draft}`;
  return `You left a note · ${when}`;
}

/** An answer in the margin: a long one shows its opening lines until asked,
 *  so one thread does not stretch the page far past its text. */
function LongAnswer({ text, onOpen }: { text: string; onOpen?: () => void }) {
  const long = !!onOpen && (text.length > 480 || text.split("\n").length > 10);
  return (
    <>
      <div className="note-text note-md" data-clamped={long ? "yes" : undefined}>
        <Markdown text={text} />
      </div>
      {long && (
        <button
          type="button"
          className="note-more"
          onClick={(e) => {
            e.stopPropagation();
            onOpen!();
          }}
        >
          Read the whole answer
        </button>
      )}
    </>
  );
}

/** One thread in a wide panel beside the page: the whole conversation at a
 *  reading size, and, while the agent works, each step it takes. */
function ThreadPanel({
  repo,
  thread,
  onReview,
  onClose,
}: {
  repo: string;
  thread: Thread;
  onReview: (task: string) => void;
  onClose: () => void;
}) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  const quote = (thread.root.on.quote ?? "").trim();
  return (
    <aside className="thread-panel" aria-label="Thread">
      <header className="thread-panel-head">
        <span className="thread-panel-title">{quote ? `“${quote.length > 80 ? quote.slice(0, 80) + "…" : quote}”` : "Thread"}</span>
        <Button variant="ghost" size="icon" onClick={onClose} aria-label="Close the thread">
          <X />
        </Button>
      </header>
      <div className="thread-panel-body">
        <NoteThread repo={repo} thread={thread} onReview={onReview} wide />
      </div>
    </aside>
  );
}

/** What the agent is doing for a thread, step by step. */
function ThreadSteps({ repo, taskId }: { repo: string; taskId: string }) {
  const { go } = useStore();
  const { task, events, missing, running, saying, doing } = useTaskEvents(repo, taskId);
  const [open, setOpen] = useState(running);
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    if (running) setOpen(true);
  }, [running]);
  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(() => setNow(Date.now()), 30000);
    return () => window.clearInterval(timer);
  }, [running]);
  if (!task) return null;
  // A model call can hang on the network for many minutes: say how long it
  // has been quiet rather than look busy.
  const lastAt = events.length ? Date.parse(events[events.length - 1].at) : Date.parse(task.started || task.created);
  const quiet = running && Number.isFinite(lastAt) ? Math.floor((now - lastAt) / 60000) : 0;
  return (
    <div className="thread-steps">
      <button type="button" className="thread-steps-head" onClick={() => setOpen(!open)} aria-expanded={open}>
        {running ? <StatusMark status="working" /> : null}
        <span>{running ? task.progress || "Working" : `${events.length} step${events.length === 1 ? "" : "s"}`}</span>
        {quiet >= 3 && <span className="thread-steps-quiet">no new step for {quiet} min</span>}
        <span className="thread-steps-toggle">{open ? "Hide steps" : "Show steps"}</span>
      </button>
      {open && <StepList events={events} saying={saying} doing={doing} missing={missing} running={running} onPage={(page) => go({ kind: "page", repo, page })} />}
    </div>
  );
}

export function NoteThread({
  repo,
  thread,
  onReview,
  onOpen,
  wide = false,
}: {
  repo: string;
  thread: Thread;
  onReview: (task: string) => void;
  onOpen?: () => void;
  wide?: boolean;
}) {
  const { data, call, go, refreshNotes, taskAgent } = useStore();
  const annotate = useAnnotate(repo);
  const doer = agentName(thread.task?.agent ?? taskAgent);
  const [replying, setReplying] = useState(false);
  const { root, replies, task } = thread;
  const all = [root, ...replies];
  const need = task ? taskNeed(task, data[repo]?.notes?.annotations ?? []) : root.status === "answered" ? "needs" : null;
  const base = repoPath(data[repo], "");

  const resolve = async () => {
    if (!base) return;
    try {
      await call(repo, "PATCH", `${base}/annotations/${root.id}`, { status: "resolved" });
      await refreshNotes(repo);
    } catch (error) {
      toast.error(message(error));
    }
  };
  // What an answer settles belongs in the page, not only in the margin: a
  // repository doc gets a change that writes it in (the agent sees the whole
  // thread), a generated page takes the answer under its section.
  const last = all[all.length - 1];
  const page = root.on.page ?? "";
  const settled =
    last.author === "agent" && last.kind === "answer" && (root.kind === "question" || root.kind === "request") && !(task && ["queued", "running"].includes(task.status));
  const onDoc = page.startsWith("doc--");
  const [recording, setRecording] = useState(false);
  const record = async () => {
    if (!base || !page) return;
    setRecording(true);
    try {
      if (onDoc) {
        await annotate("change", RECORD_IN_DOC, root.on, last.id, thread.task?.agent === "codex" ? "codex" : taskAgent);
      } else {
        await call(repo, "POST", `${base}/pages/${encodeURIComponent(page)}/fold`, { annotation: last.id });
        await refreshNotes(repo);
        toast("Added the answer to the page");
      }
    } catch (error) {
      toast.error(message(error));
    } finally {
      setRecording(false);
    }
  };
  const resend = async () => {
    if (!base) return;
    const pending = all.filter((a) => a.author === "human" && ["draft", "failed"].includes(a.status));
    try {
      await call(repo, "POST", `${base}/tasks`, {
        annotations: (pending.length ? pending : [root]).map((a) => a.id),
        agent: thread.task?.agent === "codex" ? "codex" : taskAgent,
        model: thread.task?.model ?? taskModel(thread.task?.agent === "codex" ? "codex" : taskAgent),
        effort: thread.task?.effort ?? taskEffort(thread.task?.agent === "codex" ? "codex" : taskAgent),
      });
      await refreshNotes(repo);
    } catch (error) {
      toast.error(message(error));
    }
  };

  return (
    <>
      {all.map((a) =>
        a.author === "human" ? (
          <div key={a.id}>
            <div className="note-who">
              {a === root && need && need !== "done" && <StatusMark status={need} />}
              {whoLine(a)}
            </div>
            <p className={a.kind === "note" ? "note-text" : "note-ask"}>{a.text}</p>
          </div>
        ) : (
          <div key={a.id}>
            <div className="note-who">{a.kind === "summary" ? `${doer} made the change` : `${doer} answered`}</div>
            <LongAnswer text={a.text} onOpen={wide ? undefined : onOpen} />
          </div>
        ),
      )}
      {wide && task && <ThreadSteps repo={repo} taskId={task.id} />}
      {!wide && task && (task.status === "queued" || task.status === "running") && (
        <div className="note-who note-working">
          <StatusMark status="working" />
          {task.progress || (task.status === "queued" ? `Waiting for ${doer}` : `${doer} is working`)}
          {task.kind === "change" && (
            <button
              type="button"
              className="link-button note-watch"
              onClick={(e) => {
                e.stopPropagation();
                go({ kind: "task", repo, task: task.id });
              }}
            >
              Watch
            </button>
          )}
        </div>
      )}
      {task?.status === "failed" && (
        <div className="note-failed">
          <div className="note-who">
            <StatusMark status="failed" />
            {doer} could not finish
          </div>
          {task.error && <p className="note-text">{task.error}</p>}
          <Button variant="outline" size="sm" onClick={() => void resend()}>
            <RotateCw />
            Try again
          </Button>
        </div>
      )}
      {root.status === "draft" && !task && (
        <div className="note-cta">
          <Button variant="outline" size="sm" onClick={() => void resend()}>
            Send to {agentName(taskAgent)}
          </Button>
        </div>
      )}
      {task?.status === "needs_review" && (
        <div className="note-cta">
          <Button variant="outline" size="sm" onClick={() => onReview(task.id)}>
            Review the change
          </Button>
        </div>
      )}
      {replying ? (
        <Composer
          kind="ask"
          onClose={() => setReplying(false)}
          onSend={(text, agent) => annotate("ask", text, root.on, all[all.length - 1].id, agent)}
        />
      ) : (
        <div className="note-actions">
          {settled && page && (
            <Button
              variant="outline"
              size="sm"
              disabled={recording}
              onClick={() => void record()}
              title={
                onDoc
                  ? `${doer} writes what this thread settled into the document, and you review the edit`
                  : "Adds this answer to the page, under its section"
              }
            >
              {onDoc ? "Write it into the doc" : "Add to the page"}
            </Button>
          )}
          {root.kind !== "note" && (
            <Button variant="ghost" size="sm" onClick={() => setReplying(true)}>
              Reply
            </Button>
          )}
          <Button variant="ghost" size="sm" onClick={() => void resolve()}>
            Resolve
          </Button>
        </div>
      )}
    </>
  );
}

function threadNeeds(thread: Thread, annotations: Annotation[]): boolean {
  if (thread.task) return taskNeed(thread.task, annotations) === "needs";
  return thread.root.status === "answered";
}

type Layout = { tops: Record<string, number>; paths: { id: string; d: string }[] };

/** The words a thread is about, as a DOM range inside its block, when the
 *  quote is still on the page. */
function quoteRange(root: HTMLElement, on: Anchor): Range | null {
  const quote = (on.quote ?? "").replace(/\s+/g, " ").trim();
  if (quote.length < 2) return null;
  const block = anchorBlock(root, on);
  if (!block) return null;
  // Walk the block's text, mapping whitespace-squashed offsets back to nodes.
  const walker = document.createTreeWalker(block, NodeFilter.SHOW_TEXT, {
    acceptNode: (node) =>
      node.parentElement?.closest(".block-handle, .cite, .src-mark, .composer")
        ? NodeFilter.FILTER_REJECT
        : NodeFilter.FILTER_ACCEPT,
  });
  const map: { node: Text; offset: number }[] = [];
  let flat = "";
  let lastSpace = true;
  for (let node = walker.nextNode() as Text | null; node; node = walker.nextNode() as Text | null) {
    const value = node.data;
    for (let i = 0; i < value.length; i++) {
      const space = /\s/.test(value[i]);
      if (space && lastSpace) continue;
      flat += space ? " " : value[i];
      map.push({ node, offset: i });
      lastSpace = space;
    }
  }
  const at = flat.toLowerCase().indexOf(quote.toLowerCase());
  if (at < 0) return null;
  const first = map[at];
  const last = map[at + quote.length - 1];
  if (!first || !last) return null;
  const range = document.createRange();
  range.setStart(first.node, first.offset);
  range.setEnd(last.node, last.offset + 1);
  return range;
}

/** Marks every thread's words in the text with the CSS Highlight API, which
 *  colours ranges without changing the page's DOM (React owns it). */
function QuoteHighlights({
  root,
  threads,
  focus,
}: {
  root: React.RefObject<HTMLDivElement | null>;
  threads: Thread[];
  focus: string | null;
}) {
  useLayoutEffect(() => {
    const registry = (CSS as unknown as { highlights?: Map<string, unknown> }).highlights;
    const HighlightCtor = (window as unknown as { Highlight?: new (...ranges: Range[]) => unknown }).Highlight;
    if (!registry || !HighlightCtor || !root.current) return;
    const draw = () => {
      if (!root.current) return;
      const all: Range[] = [];
      const focused: Range[] = [];
      for (const thread of threads) {
        const range = quoteRange(root.current, thread.root.on);
        if (!range) continue;
        (thread.root.id === focus ? focused : all).push(range);
      }
      registry.set("note-anchor", new HighlightCtor(...all));
      registry.set("note-anchor-focus", new HighlightCtor(...focused));
    };
    draw();
    const timer = window.setTimeout(draw, 400);
    return () => {
      window.clearTimeout(timer);
      registry.delete("note-anchor");
      registry.delete("note-anchor-focus");
    };
  }, [root, threads, focus]);
  return null;
}

/** Where a thread belongs: the block that holds its quote, else its section's
 *  heading, else the top of the page. */
function anchorBlock(root: HTMLElement, on: Anchor): HTMLElement | null {
  const blocks = [...root.querySelectorAll<HTMLElement>(".article [data-block]")];
  const quote = squash(on.quote ?? on.block ?? "").slice(0, 60).toLowerCase();
  if (quote) {
    const hit = blocks.find((b) => squash(b.textContent ?? "").toLowerCase().includes(quote));
    if (hit) return hit;
  }
  const section = squash(on.section ?? "").toLowerCase();
  if (section) {
    const hit = blocks.find((b) => b.querySelector("h2, h3, h4") && squash(b.textContent ?? "").toLowerCase() === section);
    if (hit) return hit;
  }
  return blocks[0] ?? null;
}

/** Keep a diagram only when it came from the validated fact plan, as the
 *  Wiki's site does: its edges were checked against the page's evidence. A
 *  mechanical fan-out of every module, or free-form model Mermaid, is noise. */
export function keepValidatedDiagrams(markdown: string, validated: boolean): string {
  if (validated) return markdown;
  return markdown
    .replace(/\n#{1,6}[^\n]*\n+```mermaid[\s\S]*?```(?:\n+(?![#\n])[^\n]*)?/g, "")
    .replace(/```mermaid[\s\S]*?```(?:\n+(?![#\n])[^\n]*)?/g, "")
    .trimEnd();
}

/** Ask about the page or leave a note on it; always at the top of the margin.
 *  One button, and the rarer actions as quiet links beneath it, so the top of
 *  the margin is not a stack of buttons; notes start below all of it. */
function RailActions({
  onCompose,
  children,
}: {
  onCompose: (kind: Kind) => void;
  children?: React.ReactNode;
}) {
  return (
    <section className="rail-group rail-actions" aria-label="Notes and questions">
      {/* Outline, not filled: the page is what you came to read, so its
          title leads and the margin's action waits beside it. */}
      <div className="rail-more">
        <button type="button" className="rail-link" onClick={() => onCompose("note")}>
          <StickyNote />
          Add a note
        </button>
        {children}
      </div>
    </section>
  );
}

/** The margin when a page has no notes yet: where you are on the page, the
 *  code it rests on, and how to start a note. */
function PageRail({ repo, page, blocks }: { repo: string; page: Page; blocks: MdBlock[] }) {
  const sections = blocks
    .map((block, i) => ({ title: block.title, heading: block.heading, index: i + 1 }))
    .filter((b) => b.heading === 2 && b.title);
  const [here, setHere] = useState<number | null>(null);
  useEffect(() => {
    const targets = sections
      .map((s) => document.querySelector<HTMLElement>(`[data-block="${s.index}"]`))
      .filter((el): el is HTMLElement => !!el);
    if (!targets.length) return;
    const observer = new IntersectionObserver(
      (entries) => {
        const seen = entries.filter((e) => e.isIntersecting).map((e) => Number((e.target as HTMLElement).dataset.block));
        if (seen.length) setHere(Math.min(...seen));
      },
      { rootMargin: "0px 0px -70% 0px" },
    );
    targets.forEach((el) => observer.observe(el));
    return () => observer.disconnect();
    // Sections change only with the page.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [page.id, sections.length]);

  // The files the page cites, most cited first, each opening its code.
  const counts = new Map<string, number>();
  for (const m of page.markdown.matchAll(/\(#evidence-(E\d+)\)/g)) counts.set(m[1], (counts.get(m[1]) ?? 0) + 1);
  const files = new Map<string, { file: string; start: number; end: number; cites: number }>();
  for (const item of page.evidence?.items ?? []) {
    if (!item.file || !item.start_line) continue;
    const known = files.get(item.file);
    const cites = (known?.cites ?? 0) + (counts.get(item.id) ?? 0);
    files.set(item.file, {
      file: item.file,
      start: Math.min(known?.start ?? item.start_line, item.start_line),
      end: Math.max(known?.end ?? item.end_line, item.end_line),
      cites,
    });
  }
  const sources = [...files.values()].sort((a, b) => b.cites - a.cites).slice(0, 8);

  return (
    <div className="page-rail">
      {sections.length > 1 && (
        <nav className="rail-group" aria-label="On this page">
          <h3>On this page</h3>
          <ol>
            {sections.map((s) => (
              <li key={s.index}>
                <button
                  type="button"
                  className={cn("rail-link", here === s.index && "is-here")}
                  onClick={() =>
                    document.querySelector(`[data-block="${s.index}"]`)?.scrollIntoView({ behavior: "smooth", block: "start" })
                  }
                >
                  {s.title}
                </button>
              </li>
            ))}
          </ol>
        </nav>
      )}
      {sources.length > 0 && (
        <section className="rail-group" aria-label="Code this page cites">
          <h3>Code it cites</h3>
          <ul>
            {sources.map((s) => (
              <li key={s.file}>
                <SourceMark
                  repo={repo}
                  file={s.file}
                  start={s.start}
                  end={s.end}
                  label={s.file.split("/").slice(-2).join("/")}
                  className="rail-source"
                  title={`${s.file} · lines ${s.start}–${s.end}`}
                />
                {s.cites > 0 && <span className="rail-count">{s.cites}</span>}
              </li>
            ))}
          </ul>
        </section>
      )}
      <p className="notes-empty">
        Select words on the page to comment on them, ask about them or have them improved; or use the{" "}
        <GripVertical className="inline-grip" /> handle at a paragraph's left. Notes stay beside the words they are about.
      </p>
    </div>
  );
}

/** A page whose writer failed: say so, show what the index knows, and offer
 *  to write it again now rather than after the writer's cooldown. */
/** A page no agent wrote for this code yet: read off the code, or an earlier
 *  version. It is written when the person asks, about a minute of their agent. */
function UnwrittenPage({
  page,
  writer,
  canWrite,
  writingAll,
  onWrite,
}: {
  page: Page;
  writer: string;
  canWrite: boolean;
  writingAll: boolean;
  onWrite: () => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const [seconds, setSeconds] = useState(0);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!busy) return;
    setSeconds(0);
    const timer = window.setInterval(() => setSeconds((s) => s + 1), 1000);
    return () => window.clearInterval(timer);
  }, [busy]);
  const changed = page.changed_files ?? [];
  const at = page.written_at ? ` at ${page.written_at.slice(0, 8)}` : "";
  const notice = page.draft ? (
    <>This page is read straight from the code: its files, their main code and what calls what.</>
  ) : changed.length > 0 ? (
    <>
      {writer} wrote this page{at}. Since then {changed.length === 1 ? "a file it cites has" : `${changed.length} files it cites have`}{" "}
      changed: {changed.slice(0, 3).map((f, i) => (
        <span key={f}>
          {i > 0 && ", "}
          <code>{f}</code>
        </span>
      ))}
      {changed.length > 3 ? ` and ${changed.length - 3} more` : ""}.
    </>
  ) : (
    <>An earlier version of CodeNib wrote this page for the same code.</>
  );
  const label = page.draft ? `Write this page with ${writer}` : `Write it again with ${writer}`;
  return (
    <div className="page-degraded page-unwritten" role="status">
      <p>{notice}</p>
      {busy || writingAll ? (
        <p className="page-wait-meta">
          <StatusMark status="working" /> {writer} is writing this page
          {busy ? ` · ${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}` : ""}
        </p>
      ) : canWrite ? (
        <div>
          <Button
            size="sm"
            onClick={() => {
              setBusy(true);
              setError("");
              onWrite()
                .catch((e) => setError(message(e)))
                .finally(() => setBusy(false));
            }}
          >
            <PencilLine /> {label}
          </Button>
          <span className="page-wait-meta"> About a minute, on your {writer} plan.</span>
        </div>
      ) : null}
      {error && <p className="page-wait-meta">{error}</p>}
    </div>
  );
}

function RewritePage({ writer, reason, onRewrite }: { writer: string; reason: string; onRewrite: () => Promise<void> }) {
  const [busy, setBusy] = useState(false);
  const [seconds, setSeconds] = useState(0);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!busy) return;
    setSeconds(0);
    const timer = window.setInterval(() => setSeconds((s) => s + 1), 1000);
    return () => window.clearInterval(timer);
  }, [busy]);
  const notice =
    reason === "model_unavailable" ? (
      <>
        <strong>This page was not written.</strong> {writer} did not answer while it was being written, so it shows only
        what the index records about these files.
      </>
    ) : (
      <>
        <strong>Read this page with care.</strong> Parts of {writer}'s draft did not pass the checks against the
        source, so not every claim here is confirmed by the code it cites.
      </>
    );
  return (
    <div className="page-degraded" role="status">
      <p>{notice}</p>
      {busy ? (
        <p className="page-wait-meta">
          <StatusMark status="working" /> {writer} is writing this page · {Math.floor(seconds / 60)}:
          {String(seconds % 60).padStart(2, "0")}
        </p>
      ) : (
        <div>
          <Button
            size="sm"
            onClick={() => {
              setBusy(true);
              setError("");
              onRewrite()
                .catch((e) => setError(message(e)))
                .finally(() => setBusy(false));
            }}
          >
            <RotateCw />
            Write this page again
          </Button>
        </div>
      )}
      {error && <p className="add-warn">{error}</p>}
    </div>
  );
}

/** Waiting for a page; says when an agent is writing it, and for how long. */
function PageWait({ repo, pageId }: { repo: string; pageId: string }) {
  const { data, repos } = useStore();
  const d = data[repo];
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    setSeconds(0);
    const timer = window.setInterval(() => setSeconds((s) => s + 1), 1000);
    return () => window.clearInterval(timer);
  }, [pageId]);
  const writer = repos.find((r) => r.path === repo)?.writer;
  const writing = stillWriting(d?.progress) && !d!.progress!.written.includes(pageId);
  const clock = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
  if (!writing || !writer) {
    // Opened before the background writer reached it, or after it gave up:
    // this request writes it, which still takes minutes, so say so.
    const writes = writer && d?.notes && seconds >= 3;
    return (
      <div className="empty-state">
        <p className="empty-wait">
          {writes ? (
            <>
              <StatusMark status="working" /> {agentName(writer)} is writing this page · {clock}
            </>
          ) : d?.notes ? (
            "Opening the page…"
          ) : (
            "Opening the project…"
          )}
        </p>
      </div>
    );
  }
  const { written, pages } = d!.progress!;
  return (
    <div className="empty-state page-wait" aria-live="polite">
      <h2>
        <StatusMark status="working" /> {agentName(writer)} is writing this page
      </h2>
      <p>
        It reads the code behind the page and checks every claim against it, which usually takes one to three
        minutes. Pages already written open at once.
      </p>
      <p className="page-wait-meta">
        Waiting {clock} · {written.length} of {pages.length} pages written
      </p>
    </div>
  );
}

export function WikiView({ repo, pageId, onReview }: { repo: string; pageId: string; onReview: (task: string) => void }) {
  const { data, call, go, taskAgent, refreshNotes, view } = useStore();
  const checkout = viewCheckout(view);
  const changed = useChangedRanges(repo);
  const who = agentName(taskAgent);
  const d = data[repo];
  const [page, setPage] = useState<Page | null>(null);
  // Another page asked for and not here yet: the last one stays up, and
  // "Opening the page" shows only if the new one takes over 1.2 s (it dims
  // after 0.18 s, so a wait is never silent).
  const [slow, setSlow] = useState(false);
  const [pageFor, setPageFor] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [composing, setComposing] = useState<{ block: number; kind: Kind; quote?: string } | null>(null);
  const [picked, setPicked] = useState<{ block: number; quote: string; x: number; y: number; bottom: number } | null>(
    null,
  );
  const barRef = useRef<HTMLDivElement>(null);
  const [barAt, setBarAt] = useState<{ left: number; top: number; below: boolean } | null>(null);
  const [focusThread, setFocusThread] = useState<string | null>(null);
  const [openThread, setOpenThread] = useState<string | null>(null);
  const annotate = useAnnotate(repo);
  const pageRef = useRef<HTMLDivElement>(null);
  const noteRefs = useRef<Record<string, HTMLElement | null>>({});
  const [layout, setLayout] = useState<Layout | null>(null);
  // Stable, so the page's Markdown keeps its links (and open citations).
  const onPage = useCallback(
    (next: string) => go({ kind: "page", repo, page: next, checkout }),
    [go, repo, checkout],
  );
  // With another checkout shown: which paragraphs explain code it changed.
  const changedIn = useCallback(
    (text: string): string | null => {
      if (!changed || !page) return null;
      const items = new Map((page.evidence?.items ?? []).map((item) => [item.id, item]));
      for (const m of text.matchAll(/\(#evidence-([ER]\d+)\)/g)) {
        const item = items.get(m[1]);
        const spans = item ? changed[item.file] : undefined;
        if (!item || !spans) continue;
        const hit = spans.find(([a, b]) => item.start_line <= b && a <= item.end_line);
        if (hit) {
          const whole = hit[1] - hit[0] > 100000;
          return whole ? item.file : `${item.file}:${Math.max(hit[0], item.start_line)}–${Math.min(hit[1], item.end_line)}`;
        }
      }
      return null;
    },
    [changed, page],
  );

  useEffect(() => {
    const path = repoPath(d, `/wiki/${encodeURIComponent(pageId)}`);
    if (!path) return;
    let live = true;
    // A page seen before shows at once; the fresh copy replaces it. One not
    // seen yet leaves the last page up for a moment instead of flashing a
    // wait message for the fraction of a second the request takes.
    const hit = cachedPage(path);
    if (hit) (setPage(hit), setPageFor(pageId));
    setSlow(false);
    const late = hit ? 0 : window.setTimeout(() => live && setSlow(true), 1200);
    setError("");
    // An earlier version shows at once while this one is written; the new
    // one replaces it when it lands (here, or by the progress check below).
    fetchPage(call, repo, path)
      .then((p) => {
        if (!live) return;
        setPage(p);
        setPageFor(pageId);
        // A page is written when the person asks for it ("Write this page"),
        // unless every page is being written anyway.
        if (p.stale && d?.progress?.write_all) {
          call<Page>(repo, "GET", path)
            .then((fresh) => {
              if (fresh.stale) return;
              rememberPage(path, fresh);
              if (live) setPage(fresh);
            })
            .catch(() => undefined);
        }
      })
      // A saved page stays up while the service is still starting.
      .catch((e) => live && !cachedPage(path) && setError(message(e)));
    return () => {
      live = false;
      window.clearTimeout(late);
    };
    // The repository's id arrives once; refetch on page changes, and once
    // the service is up after opening on the saved copy.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [repo, pageId, d?.info?.id, call, d?.snapshot]);

  // The background writer finished this page: swap the earlier version out.
  const writtenNow = Boolean(page?.stale && d?.progress?.written.includes(pageId));
  useEffect(() => {
    const path = repoPath(d, `/wiki/${encodeURIComponent(pageId)}`);
    if (!writtenNow || !path) return;
    let live = true;
    call<Page>(repo, "GET", path)
      .then((fresh) => {
        if (fresh.stale) return;
        rememberPage(path, fresh);
        if (live) setPage(fresh);
      })
      .catch(() => undefined);
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [writtenNow, repo, pageId, call]);

  const shownTitle = page?.title ?? "";
  // A repository document is a file too: the agent gets its path to read.
  const docFile = d?.tree?.docs?.find((doc) => doc.id === pageId && (doc.source ?? "repository") === "repository")?.path;
  useEffect(() => {
    showOnScreen({ repo, at: "", page: pageId, title: shownTitle, ...(docFile ? { doc: docFile } : {}) });
    return () => showOnScreen(null);
  }, [repo, pageId, shownTitle, docFile]);

  /** A question goes to the agent panel, with the words it is about; a note
   *  or an improvement is written in place. */
  const compose = (block: number, kind: Kind, words: { section: string; text: string; quote?: string }) => {
    if (kind !== "ask") return setComposing({ block, kind, quote: words.quote });
    const on = plain(words.text);
    askAgent("", block === 0 && !words.quote ? undefined : { quote: words.quote ?? on.slice(0, 160), section: words.section, block: on.slice(0, 600) });
  };

  const blocks = useMemo(() => {
    // A row of remote badge images says nothing without its pictures; a
    // picture of the repository (a ?img= link) shows, so it stays.
    const badges = /^(\s*\[?!\[[^\]]*\]\([^)]*\)\]?(\([^)]*\))?\s*)+$/;
    const markdown = keepValidatedDiagrams(page?.markdown ?? "", page?.generation?.renderer === "fact_plan");
    const all = splitBlocks(markdown).filter((b) => !badges.test(b.text) || b.text.includes("](?img="));
    return all[0]?.heading === 1 ? all.slice(1) : all;
  }, [page]);
  const threads = useMemo(
    () => threadsFor(d?.notes?.annotations ?? [], d?.notes?.tasks ?? [], pageId),
    [d?.notes, pageId],
  );
  const shownThread = openThread ? threads.find((t) => t.root.id === openThread) : undefined;

  const place = useCallback(() => {
    const root = pageRef.current;
    if (!root) return;
    const box = root.getBoundingClientRect();
    const column = root.querySelector<HTMLElement>(".article");
    const notesEl = root.querySelector<HTMLElement>(".notes");
    if (!column || !notesEl) return;
    const colRight = column.getBoundingClientRect().right - box.left;
    const notesTop = notesEl.getBoundingClientRect().top - box.top;
    const placed = threads
      .map((t) => ({ t, anchor: anchorBlock(root, t.root.on) }))
      .filter((x) => x.anchor)
      .sort((a, b) => a.anchor!.getBoundingClientRect().top - b.anchor!.getBoundingClientRect().top);
    const tops: Record<string, number> = {};
    const paths: Layout["paths"] = [];
    // Notes start below the Ask and Note buttons at the top of the margin, so
    // a note anchored near the title never covers them.
    const actions = notesEl.querySelector<HTMLElement>(".rail-actions");
    let floor = actions ? actions.getBoundingClientRect().bottom - box.top + 16 : 0;
    for (const { t, anchor } of placed) {
      const note = noteRefs.current[t.root.id];
      if (!note || !anchor) continue;
      const rect = anchor.getBoundingClientRect();
      const anchorMid = rect.top - box.top + Math.min(rect.height / 2, 14);
      const top = Math.max(anchorMid - 10, floor);
      tops[t.root.id] = top - notesTop;
      floor = top + note.offsetHeight + 24;
      const noteLeft = note.getBoundingClientRect().left - box.left;
      const x0 = colRight + 14;
      const xm = colRight + 30;
      const y1 = top + 10;
      const bend = Math.min(6, Math.abs(y1 - anchorMid) / 2);
      const dir = y1 >= anchorMid ? 1 : -1;
      paths.push({
        id: t.root.id,
        d:
          Math.abs(y1 - anchorMid) < 1
            ? `M ${x0} ${anchorMid} H ${noteLeft - 8}`
            : `M ${x0} ${anchorMid} H ${xm - bend} Q ${xm} ${anchorMid} ${xm} ${anchorMid + bend * dir} V ${y1 - bend * dir} Q ${xm} ${y1} ${xm + bend} ${y1} H ${noteLeft - 8}`,
      });
    }
    setLayout({ tops, paths });
  }, [threads]);

  // Keep the toolbar over the page: centred on the words, but never past the
  // pane's sides, and below the words when there is no room above them.
  useLayoutEffect(() => {
    const bar = barRef.current;
    if (!picked || !bar) {
      setBarAt(null);
      return;
    }
    const pane = (pageRef.current?.closest(".main-scroll") ?? document.documentElement).getBoundingClientRect();
    const half = bar.offsetWidth / 2;
    const left = Math.max(pane.left + 8 + half, Math.min(picked.x, pane.right - 8 - half));
    const below = picked.y - bar.offsetHeight - 8 < pane.top + 4;
    setBarAt({ left, top: below ? picked.bottom : picked.y, below });
  }, [picked]);

  useLayoutEffect(() => {
    place();
    const root = pageRef.current;
    if (!root) return;
    let frame = 0;
    const observer = new ResizeObserver(() => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(place);
    });
    observer.observe(root);
    // A margin note grows when its answer opens: the notes below move down.
    for (const note of Object.values(noteRefs.current)) if (note) observer.observe(note);
    void document.fonts?.ready.then(() => place());
    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
    };
  }, [place, blocks]);

  if (error) {
    return (
      <div className="empty-state">
        <h2>This page did not open</h2>
        <p>{error}</p>
      </div>
    );
  }
  const switching = page !== null && pageFor !== pageId;
  if (!page || (switching && slow)) {
    return <PageWait repo={repo} pageId={pageId} />;
  }

  const isDoc = pageId.startsWith("doc--");
  const degraded = page.generation?.mode === "degraded";
  const generated =
    page.generation?.mode && page.generation.mode !== "offline" && page.generation.mode !== "draft" && !degraded;
  const writerName = page.generation?.model?.startsWith("codex") ? "Codex" : "Claude Code";
  const health = page.doc_health;
  const meta = isDoc
    ? `${page.generation?.source === "github_wiki" ? "GitHub Wiki" : "Docs · from the project"}${
        health?.checked ? ` · ${health.links} ${health.links === 1 ? "link" : "links"} to code` : ""
      }`
    : `Analysis · ${d?.info?.repo ?? ""}${d?.info?.commit_short ? ` at ${d.info.commit_short}` : ""} · ${
        degraded
          ? page.generation?.reason === "model_unavailable"
            ? `from the index; ${writerName} did not write it`
            : `written by ${writerName} · not every claim confirmed`
          : generated
            ? `written by ${writerName}`
            : "built from the index on this Mac"
      }`;
  let section = "";

  const composerFor = (index: number, text: string, sectionTitle: string) =>
    composing?.block === index ? (
      <Composer
        kind={composing.kind}
        onClose={() => setComposing(null)}
        onSend={async (body, agent) => {
          const who = agentName(agent);
          if (composing.kind === "revise") {
            const path = repoPath(d, "/revisions");
            if (!path) return;
            await call(repo, "POST", path, {
              page: pageId,
              quote: composing.quote ?? plain(text).slice(0, 300),
              comment: body,
              agent,
            });
            await refreshNotes(repo);
            toast(`${who} is improving this passage. Its proposal will be in your Inbox.`);
            return;
          }
          await annotate(composing.kind, body, {
            page: pageId,
            section: sectionTitle,
            quote: composing.quote ?? plain(text).slice(0, 160),
            block: plain(text).slice(0, 600),
          }, undefined, agent);
          toast(composing.kind === "note" ? "Note saved in .codenib/notes/" : `Sent to ${who} on this Mac`);
        }}
      />
    ) : null;

  // Select words in the article to comment on them, as in a shared document.
  const onPointerUp = () => {
    window.setTimeout(() => {
      const selection = window.getSelection();
      const quote = selection?.toString().replace(/\s+/g, " ").trim() ?? "";
      if (!selection || selection.isCollapsed || quote.length < 2 || !selection.rangeCount) {
        setPicked(null);
        return;
      }
      const range = selection.getRangeAt(0);
      const owner = (range.commonAncestorContainer instanceof Element
        ? range.commonAncestorContainer
        : range.commonAncestorContainer.parentElement
      )?.closest<HTMLElement>("[data-block]");
      if (!owner || !pageRef.current?.contains(owner) || owner.closest(".composer")) {
        setPicked(null);
        return;
      }
      const rect = range.getBoundingClientRect();
      setPicked({
        block: Number(owner.dataset.block),
        quote: quote.slice(0, 300),
        x: rect.left + rect.width / 2,
        y: rect.top,
        bottom: rect.bottom,
      });
    }, 0);
  };

  const startFromSelection = (kind: Kind) => {
    if (!picked) return;
    const at = blocks[picked.block - 1];
    compose(picked.block, kind, { section: "", text: at?.text ?? picked.quote, quote: picked.quote });
    setPicked(null);
    window.getSelection()?.removeAllRanges();
  };

  // Annotated words are marked in place; a click on them opens their thread.
  const onArticleClick = (event: React.MouseEvent) => {
    const root = pageRef.current;
    if (!root || window.getSelection()?.toString()) return;
    for (const thread of threads) {
      const range = quoteRange(root, thread.root.on);
      if (!range) continue;
      for (const r of Array.from(range.getClientRects())) {
        if (event.clientX >= r.left && event.clientX <= r.right && event.clientY >= r.top && event.clientY <= r.bottom) {
          setFocusThread(thread.root.id);
          noteRefs.current[thread.root.id]?.scrollIntoView({ behavior: "smooth", block: "nearest" });
          return;
        }
      }
    }
  };

  return (
    <div className={cn("wiki-page", switching && "is-switching")} ref={pageRef} aria-busy={switching || undefined}>
      {picked && (
        <div
          ref={barRef}
          className="select-bar"
          data-below={barAt?.below ? "yes" : undefined}
          style={{ left: barAt?.left ?? picked.x, top: barAt?.top ?? picked.y, visibility: barAt ? undefined : "hidden" }}
          role="toolbar"
          aria-label="Selected words"
        >
          <button type="button" onMouseDown={(e) => e.preventDefault()} onClick={() => startFromSelection("note")}>
            <StickyNote />
            Comment
          </button>
          <button type="button" onMouseDown={(e) => e.preventDefault()} onClick={() => startFromSelection("ask")}>
            <MessageCircleQuestion />
            Ask {who}
          </button>
          <button type="button" onMouseDown={(e) => e.preventDefault()} onClick={() => startFromSelection("revise")}>
            <Sparkles />
            Improve this passage
          </button>
        </div>
      )}
      <QuoteHighlights root={pageRef} threads={threads} focus={focusThread} />
      <article className="article" onPointerUp={onPointerUp} onClick={onArticleClick}>
        <Block
          index={0}
          label="the page"
          className="block-title"
          onCompose={(kind) => kind && compose(0, kind, { section: "", text: page.title })}
          composing={composerFor(0, page.title, "")}
        >
          <h1>{page.title}</h1>
          <p className="page-meta">{meta}</p>
          {isDoc ? (
            <>
              <DesignPlanCallout repo={repo} page={page} />
              <DocHealthCallout repo={repo} page={page} />
            </>
          ) : (
            <RelatedDocs repo={repo} pageId={pageId} />
          )}
          {page.stale && (
            <UnwrittenPage
              page={page}
              writer={writerName}
              canWrite={d?.progress?.can_write !== false}
              writingAll={Boolean(d?.progress?.write_all)}
              onWrite={async () => {
                const path = repoPath(d, `/wiki/${encodeURIComponent(pageId)}`);
                if (!path) return;
                const fresh = await call<Page>(repo, "GET", path);
                rememberPage(path, fresh);
                setPage(fresh);
              }}
            />
          )}
          {degraded && (
            <RewritePage
              writer={writerName}
              reason={page.generation?.reason ?? ""}
              onRewrite={async () => {
                const path = repoPath(d, `/wiki/${encodeURIComponent(pageId)}`);
                if (!path) return;
                const fresh = await call<Page>(repo, "GET", `${path}?retry=1`);
                rememberPage(path, fresh);
                setPage(fresh);
              }}
            />
          )}
        </Block>
        {blocks.map((block, i) => {
          if (block.heading) section = block.title;
          const index = i + 1;
          const sectionTitle = section;
          const touched = changedIn(block.text);
          return (
            <Block
              key={index}
              index={index}
              label={block.title || `block ${index}`}
              className={cn(block.text.startsWith("```") && "block-code", touched && "is-changed")}
              onCompose={(kind) => kind && compose(index, kind, { section: sectionTitle, text: block.text.replace(/^#+\s*/, "") })}
              composing={composerFor(index, block.text.replace(/^#+\s*/, ""), sectionTitle)}
            >
              {touched && (
                <span className="changed-mark" title="This checkout changed the code this paragraph cites">
                  This checkout changed {touched}
                </span>
              )}
              <Markdown text={block.text} onPage={onPage} repo={repo} evidence={page.evidence} />
            </Block>
          );
        })}
        {(page.citations ?? []).length > 0 && (
          <section className="sources" aria-label="Sources">
            <h2>Sources</h2>
            <ul>
              {(page.citations ?? []).slice(0, 24).map((c, i) => (
                <li
                  key={`${c.file}:${c.start_line}:${i}`}
                  className={cn(
                    changed?.[c.file]?.some(([a, b]) => c.start_line <= b && a <= (c.end_line || c.start_line)) &&
                      "is-changed",
                  )}
                  title={
                    changed?.[c.file]?.some(([a, b]) => c.start_line <= b && a <= (c.end_line || c.start_line))
                      ? "This checkout changed this code"
                      : undefined
                  }
                >
                  <span className="sources-name">{c.node_name || c.file.split("/").pop()}</span>
                  <SourceMark repo={repo} file={c.file} start={c.start_line} end={c.end_line} label={`${c.file}:${c.start_line}`} />
                </li>
              ))}
            </ul>
          </section>
        )}
      </article>

      <svg className="leaders" aria-hidden="true">
        {layout?.paths.map((p) => (
          <path key={p.id} d={p.d} />
        ))}
      </svg>
      <div className="notes" aria-label="Notes on this page">
        <RailActions onCompose={(kind) => compose(0, kind, { section: "", text: page.title })}>
          {!isDoc && pageId !== "overview" && <PromoteButton repo={repo} pageId={pageId} />}
        </RailActions>
        {threads.length === 0 && (
          <PageRail repo={repo} page={page} blocks={blocks} />
        )}
        {threads.map((thread) => (
          <aside
            key={thread.root.id}
            ref={(el) => {
              noteRefs.current[thread.root.id] = el;
            }}
            className={cn(
              "note",
              threadNeeds(thread, d?.notes?.annotations ?? []) && "is-needs",
              focusThread === thread.root.id && "is-focus",
            )}
            onClick={() => setFocusThread(thread.root.id)}
            style={{ top: layout?.tops[thread.root.id] ?? 0, visibility: layout ? "visible" : "hidden" }}
          >
            <button
              type="button"
              className="note-open"
              aria-label="Open the thread beside the page"
              title="Open the thread beside the page"
              onClick={(e) => {
                e.stopPropagation();
                setOpenThread(thread.root.id);
              }}
            >
              <Maximize2 />
            </button>
            <NoteThread repo={repo} thread={thread} onReview={onReview} onOpen={() => setOpenThread(thread.root.id)} />
          </aside>
        ))}
      </div>
      {shownThread && (
        <ThreadPanel repo={repo} thread={shownThread} onReview={onReview} onClose={() => setOpenThread(null)} />
      )}
    </div>
  );
}
