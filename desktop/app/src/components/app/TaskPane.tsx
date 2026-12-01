// A change task's pane, inside the worktree it runs in. It is not a terminal:
// it shows what the agent read, edited and ran, on which Wiki pages, lets the
// person send a follow-up in the same session, and ends the task the way the
// Inbox does: review, merge, a pull request, or discard. Every session ends
// as something to review, never as scrollback.

import {
  AlertTriangle,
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
import { useCallback, useEffect, useRef, useState } from "react";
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

const VERBS: Record<TaskEvent["kind"], string> = {
  read: "Read",
  edit: "Edited",
  run: "Ran",
  text: "Said",
  result: "Finished",
  error: "Failed",
  you: "You",
};

export function TaskPane({ repo, taskId, checkout }: { repo: string; taskId: string; checkout: string }) {
  const { data, call, go, refreshNotes, refreshCheckouts, checkouts } = useStore();
  const d = data[repo];
  const task = d?.notes?.tasks.find((t) => t.id.toUpperCase() === taskId.toUpperCase());
  const annotations = d?.notes?.annotations ?? [];
  const base = task ? repoPath(d, `/tasks/${task.id}`) : null;
  const running = task?.status === "queued" || task?.status === "running";
  const [events, setEvents] = useState<TaskEvent[]>([]);
  const [missing, setMissing] = useState(false);
  const [open, setOpen] = useState(true);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const last = useRef(0);
  const listRef = useRef<HTMLOListElement>(null);
  const source = checkouts[repo]?.find((c) => c.kind === "source");

  const poll = useCallback(async () => {
    if (!base) return;
    try {
      const r = await call<{ events: TaskEvent[]; done: boolean }>(repo, "GET", `${base}/events?after=${last.current}`);
      if (r.events.length) {
        last.current = r.events[r.events.length - 1].seq;
        setEvents((all) => [...all, ...r.events].slice(-400));
      }
      setMissing(false);
    } catch {
      // An older CodeNib keeps no events; the pane still offers the rest.
      setMissing(true);
    }
  }, [base, call, repo]);

  useEffect(() => {
    last.current = 0;
    setEvents([]);
  }, [taskId]);

  useEffect(() => {
    void poll();
    const timer = window.setInterval(() => void poll(), running ? 1500 : 10000);
    return () => window.clearInterval(timer);
  }, [poll, running]);

  useEffect(() => {
    listRef.current?.scrollTo({ top: listRef.current.scrollHeight });
  }, [events.length]);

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
            <ol className="tp-events" ref={listRef}>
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
