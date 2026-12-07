// A change task's pane, inside the worktree it runs in. It is not a terminal:
// it shows what the agent read, edited and ran, on which Wiki pages, lets the
// person send a follow-up in the same session, and ends the task the way the
// Inbox does: review, merge, a pull request, or discard. Every session ends
// as something to review, never as scrollback.

import {
  AlertTriangle,
  ArrowDown,
  BookOpen,
  ChevronDown,
  ChevronRight,
  CircleCheck,
  GitMerge,
  GitPullRequest,
  MessageSquare,
  PencilLine,
  TerminalSquare,
  Trash2,
  UserRound,
} from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { backend, message } from "@/lib/backend";
import { agentName, taskNeed, taskTitle, type TaskEvent } from "@/lib/model";
import { repoPath, useStore } from "@/lib/store";
import { cn } from "@/lib/utils";
import { StatusMark } from "./StatusMark";

const ICONS: Record<TaskEvent["kind"], React.ReactNode> = {
  read: <BookOpen />,
  edit: <PencilLine />,
  run: <TerminalSquare />,
  text: <MessageSquare />,
  result: <CircleCheck />,
  error: <AlertTriangle />,
  you: <UserRound />,
};

/** Pages of events read back to back before the pane waits for its timer:
 *  a long finished task arrives whole at once, not a page per tick. */
const CATCH_UP = 40;
/** Within this many pixels of the end, the list follows new steps. */
const NEAR_END = 48;

interface EventsPage {
  events: TaskEvent[];
  /** The `after` to ask with next (newer CodeNib). */
  next?: number;
  /** The page stopped short; ask again at once (newer CodeNib). */
  more?: boolean;
  done: boolean;
}

const VERBS: Record<TaskEvent["kind"], string> = {
  read: "Read",
  edit: "Edited",
  run: "Ran",
  text: "Said",
  result: "Finished",
  error: "Failed",
  you: "You",
};

/** What a task's pane holds between mounts. The pane moves between a
 *  page's scroll and Files, so a half-written message, or a pane the person
 *  closed, is kept here rather than lost on the way. */
const kept = new Map<string, { open: boolean; text: string }>();

export function TaskPane({ repo, taskId, checkout }: { repo: string; taskId: string; checkout: string }) {
  const { data, call, go, refreshNotes, refreshCheckouts, checkouts } = useStore();
  const d = data[repo];
  const task = d?.notes?.tasks.find((t) => t.id.toUpperCase() === taskId.toUpperCase());
  const annotations = d?.notes?.annotations ?? [];
  const base = task ? repoPath(d, `/tasks/${task.id}`) : null;
  const running = task?.status === "queued" || task?.status === "running";
  // Every step the agent took, oldest first. The whole log is kept: a long
  // run used to lose its beginning to a cap, and its middle to a cursor that
  // overlapping polls or a switch of task moved past.
  const [events, setEvents] = useState<TaskEvent[]>([]);
  const [missing, setMissing] = useState(false);
  const [lost, setLost] = useState(false);
  const [unseen, setUnseen] = useState(0);
  const [open, setOpen] = useState(() => kept.get(taskId)?.open ?? true);
  const [text, setText] = useState(() => kept.get(taskId)?.text ?? "");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    kept.set(taskId, { open, text });
  }, [taskId, open, text]);
  const last = useRef(0);
  const polling = useRef(false);
  const generation = useRef(0);
  const following = useRef(true);
  const counted = useRef(0);
  const listRef = useRef<HTMLOListElement>(null);
  const source = checkouts[repo]?.find((c) => c.kind === "source");

  const poll = useCallback(async () => {
    // One request at a time: over SSH a reply can take longer than the
    // timer, and two polls from the same cursor showed steps twice.
    if (!base || polling.current) return;
    polling.current = true;
    const mine = generation.current;
    try {
      for (let page = 0; page < CATCH_UP; page++) {
        const r = await call<EventsPage>(repo, "GET", `${base}/events?after=${last.current}`);
        if (generation.current !== mine) return; // the pane moved to another task
        const fresh = r.events.filter((e) => e.seq > last.current);
        const tail = r.events.length ? r.events[r.events.length - 1].seq : last.current;
        last.current = Math.max(last.current, r.next ?? tail);
        if (fresh.length) setEvents((all) => [...all, ...fresh]);
        setMissing(false);
        setLost(false);
        // An older CodeNib sends no `more`; a full page meant there was.
        if (!(r.more ?? r.events.length >= 500)) break;
      }
    } catch (e) {
      if (generation.current !== mine) return;
      // An older CodeNib keeps no events; anything else is a lost
      // connection, which the next tick retries from the same step.
      if (/HTTP 404/.test(message(e))) setMissing(true);
      else setLost(true);
    } finally {
      if (generation.current === mine) polling.current = false;
    }
  }, [base, call, repo]);

  useEffect(() => {
    // Before the poll effect below, so a new task starts from its first step.
    generation.current += 1;
    polling.current = false;
    last.current = 0;
    following.current = true;
    setEvents([]);
    setUnseen(0);
    setMissing(false);
    setLost(false);
  }, [repo, taskId]);

  useEffect(() => {
    void poll();
    const timer = window.setInterval(() => void poll(), running ? 1500 : 10000);
    return () => window.clearInterval(timer);
  }, [poll, running]);

  // Follow new steps only while the person is at the end of the list; once
  // they scroll up to read, stay put and count what arrived below.
  useLayoutEffect(() => {
    const added = events.length - counted.current;
    counted.current = events.length;
    const list = listRef.current;
    if (!list || added <= 0) return;
    if (following.current) list.scrollTop = list.scrollHeight;
    else setUnseen((n) => n + added);
  }, [events.length]);

  const onScroll = () => {
    const list = listRef.current;
    if (!list) return;
    following.current = list.scrollHeight - list.scrollTop - list.clientHeight < NEAR_END;
    if (following.current) setUnseen(0);
  };
  const toLatest = () => {
    following.current = true;
    setUnseen(0);
    listRef.current?.scrollTo({ top: listRef.current.scrollHeight });
  };

  if (!task) return null;
  const need = taskNeed(task, annotations);

  const after = async () => {
    await Promise.all([refreshNotes(repo), refreshCheckouts(repo)]);
  };
  const act = async (work: () => Promise<unknown>, done: string) => {
    if (busy) return;
    setBusy(true);
    try {
      await work();
      toast(done);
      await after();
    } catch (e) {
      toast.error(message(e));
    } finally {
      setBusy(false);
    }
  };
  const send = () =>
    act(async () => {
      await call(repo, "POST", `${base}/messages`, { text });
      setText("");
    }, `Sent to ${agentName(task.agent)}`);

  return (
    <section className={cn("task-pane", open && "is-open")} aria-label="The task in this worktree">
      <button type="button" className="tp-head" onClick={() => setOpen(!open)} aria-expanded={open}>
        {open ? <ChevronDown /> : <ChevronRight />}
        <StatusMark status={need} />
        <span className="tp-title">{taskTitle(task, annotations)}</span>
        <span className="tp-sub">
          {agentName(task.agent)} · {running ? task.progress || "Working" : need === "needs" ? "Waiting for your review" : task.status.replace("_", " ")}
        </span>
      </button>
      {open && (
        <div className="tp-body">
          {missing && events.length === 0 ? (
            <p className="tp-empty">This CodeNib keeps no step-by-step record for tasks. The change itself is under Review.</p>
          ) : (
            <div className="tp-log">
              <ol className="tp-events" ref={listRef} onScroll={onScroll}>
                {events.length === 0 && <li className="tp-empty">{running ? "Starting…" : "No steps recorded."}</li>}
                {events.map((e) => (
                  <li key={e.seq} className="tp-event" data-kind={e.kind}>
                    <span className="tp-icon" aria-hidden="true">
                      {ICONS[e.kind] ?? <MessageSquare />}
                    </span>
                    <span className="tp-what">
                      <span className="tp-verb">{VERBS[e.kind] ?? e.kind}</span>{" "}
                      {e.path && <span className="mono">{e.path}</span>}
                      {e.command && <span className="mono">{e.command}</span>}
                      {e.text && !e.path && !e.command && <span className="tp-text">{e.text}</span>}
                      {(e.pages ?? []).length > 0 && (
                        <span className="tp-pages">
                          {(e.pages ?? []).slice(0, 3).map((p) => (
                            <button
                              key={p.id}
                              type="button"
                              className="cb-chip"
                              onClick={() => go({ kind: "page", repo, page: p.id, checkout })}
                            >
                              {p.title}
                            </button>
                          ))}
                        </span>
                      )}
                    </span>
                  </li>
                ))}
              </ol>
              {unseen > 0 && (
                <button type="button" className="tp-latest" onClick={toLatest}>
                  <ArrowDown />
                  {unseen} new {unseen === 1 ? "step" : "steps"}
                </button>
              )}
            </div>
          )}
          {lost && (
            <p className="tp-lost" role="status">
              CodeNib is not answering; the newest steps show when it does.
            </p>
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
              placeholder={running ? `${agentName(task.agent)} is working…` : `Ask ${agentName(task.agent)} to carry on in this worktree…`}
              value={text}
              onChange={(e) => setText(e.target.value)}
              disabled={running || busy || task.kind !== "change"}
              rows={2}
              onKeyDown={(e) => {
                if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && text.trim()) {
                  e.preventDefault();
                  void send();
                }
              }}
            />
            <Button type="submit" size="sm" disabled={running || busy || !text.trim() || task.kind !== "change"}>
              Send
            </Button>
          </form>
          <div className="tp-actions">
            {task.status === "needs_review" && (
              <>
                <Button size="sm" variant="outline" onClick={() => go({ kind: "review", repo, task: task.id })}>
                  Review the change
                </Button>
                <Button
                  size="sm"
                  disabled={busy}
                  onClick={() =>
                    void act(
                      () => call(repo, "POST", `${base}/accept`, { mode: "merge" }),
                      `Merged into ${source?.branch ?? "the Wiki source"}`,
                    )
                  }
                >
                  <GitMerge />
                  Merge into {source?.branch ?? "main checkout"}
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
            <span className="tp-spacer" />
            <Button size="sm" variant="ghost" onClick={() => void backend.openTerminal(checkout).catch((e) => toast.error(message(e)))}>
              <TerminalSquare />
              Open in Terminal
            </Button>
            {!running && (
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
        </div>
      )}
    </section>
  );
}
