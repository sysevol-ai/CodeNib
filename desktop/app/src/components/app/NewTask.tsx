import { useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Kbd } from "@/components/ui/kbd";
import { Textarea } from "@/components/ui/textarea";
import { message, type WriterId } from "@/lib/backend";
import { matchFiles } from "@/lib/fileMatch";
import { agentName, taskTitle, type Annotation, type Task } from "@/lib/model";
import { repoPath, useStore } from "@/lib/store";
import { cn } from "@/lib/utils";
import { taskEffort, taskMode, taskModel } from "@/lib/taskModel";
import { ModelPick } from "./ModelPick";
import { agentProblem } from "./WikiView";

type Kind = "change" | "question";

/** The `@word` being typed just before the cursor, if any. */
function mentionAt(text: string, cursor: number): { start: number; query: string } | null {
  const before = text.slice(0, cursor);
  const m = /(^|\s)@([^\s@]*)$/.exec(before);
  return m ? { start: cursor - m[2].length - 1, query: m[2] } : null;
}

/** Start a task from anywhere (⌘N), not tied to a page or to lines of a
 *  file: a change runs in a worktree of its own, a question just answers.
 *  Typing @ offers the repository's files to point the agent at. */
export function NewTaskDialog() {
  const {
    newTask,
    setNewTask,
    repos,
    view,
    data,
    call,
    go,
    refreshNotes,
    loadFiles,
    agents,
    taskAgent,
    setTaskAgent,
    setAccountsOpen,
  } = useStore();
  const ready = repos.filter((r) => r.status === "ready");
  const fallback = "repo" in view ? view.repo : ready[0]?.path;
  const [repo, setRepo] = useState<string | undefined>(undefined);
  const [kind, setKind] = useState<Kind>("change");
  const [text, setText] = useState("");
  const [cursor, setCursor] = useState(0);
  const [pick, setPick] = useState(0);
  const [busy, setBusy] = useState(false);
  const box = useRef<HTMLTextAreaElement>(null);
  const open = newTask !== null;
  const here = repo ?? newTask?.repo ?? fallback;
  const d = here ? data[here] : undefined;
  // A fork: a new change that starts on this change's branch.
  const parent = newTask?.parent ? d?.notes?.tasks.find((t) => t.id === newTask.parent) : undefined;
  const asking: Kind = parent ? "change" : kind;

  useEffect(() => {
    if (!open) return;
    setRepo(undefined);
    setText("");
    setPick(0);
  }, [open]);
  useEffect(() => {
    if (open && here && !d?.files) void loadFiles(here);
  }, [open, here, d?.files, loadFiles]);

  const mention = mentionAt(text, cursor);
  const paths = useMemo(() => (d?.files ?? []).map((f) => f.path), [d?.files]);
  const offers = mention ? (mention.query ? matchFiles(paths, mention.query, 8) : paths.slice(0, 8)) : [];

  const insert = (path: string) => {
    if (!mention) return;
    const next = `${text.slice(0, mention.start)}@${path} ${text.slice(cursor)}`;
    const at = mention.start + path.length + 2;
    setText(next);
    setPick(0);
    window.requestAnimationFrame(() => {
      box.current?.focus();
      box.current?.setSelectionRange(at, at);
      setCursor(at);
    });
  };

  const send = async () => {
    if (!here || !text.trim() || busy) return;
    const problem = agentProblem(agents, taskAgent);
    if (problem) {
      setAccountsOpen(true);
      toast.error(problem);
      return;
    }
    const base = repoPath(data[here], "");
    if (!base) return toast.error("This repository is not open yet");
    setBusy(true);
    try {
      const note = await call<Annotation>(here, "POST", `${base}/annotations`, {
        kind: asking,
        text: text.trim(),
        on: {},
      });
      const task = await call<Task>(here, "POST", `${base}/tasks`, {
        annotations: [note.id],
        agent: taskAgent,
        model: taskModel(taskAgent),
        effort: taskEffort(taskAgent),
        mode: asking === "change" ? taskMode() : "",
        separate: true,
        ...(parent ? { parent: parent.id } : {}),
      });
      void refreshNotes(here);
      setNewTask(null);
      go({ kind: "task", repo: here, task: task.id });
    } catch (error) {
      toast.error(message(error));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={(o) => !o && !busy && setNewTask(null)}>
      <DialogContent className="new-task">
        <DialogHeader>
          <DialogTitle>{parent ? "Fork this change" : "New task"}</DialogTitle>
          <DialogDescription>
            {parent
              ? `A new task that starts from “${taskTitle(parent, d?.notes?.annotations ?? [])}” with its changes, in a worktree of its own. Merging it brings that change too.`
              : asking === "change"
                ? `${agentName(taskAgent)} works in a worktree of its own; you review before anything is merged.`
                : `${agentName(taskAgent)} reads the code and answers; nothing is changed.`}
          </DialogDescription>
        </DialogHeader>
        <div className="nt-row">
          {!parent && ready.length > 1 && (
            <span className="seg" role="radiogroup" aria-label="Repository">
              {ready.map((r) => (
                <button
                  key={r.path}
                  type="button"
                  role="radio"
                  aria-checked={here === r.path}
                  className={cn("seg-option", here === r.path && "is-on")}
                  onClick={() => setRepo(r.path)}
                >
                  {r.name}
                </button>
              ))}
            </span>
          )}
          {!parent && (
            <span className="seg" role="radiogroup" aria-label="Kind">
              {(
                [
                  ["change", "Change the code"],
                  ["question", "Ask a question"],
                ] as [Kind, string][]
              ).map(([k, label]) => (
                <button
                  key={k}
                  type="button"
                  role="radio"
                  aria-checked={kind === k}
                  className={cn("seg-option", kind === k && "is-on")}
                  onClick={() => setKind(k)}
                >
                  {label}
                </button>
              ))}
            </span>
          )}
        </div>
        <div className="nt-box">
          <Textarea
            ref={box}
            autoFocus
            rows={5}
            value={text}
            placeholder={
              parent
                ? "What should the fork do next? Type @ to point at a file."
                : asking === "change"
                  ? "What should change? Type @ to point at a file."
                  : "What do you want to know? Type @ to point at a file."
            }
            onChange={(e) => {
              setText(e.target.value);
              setCursor(e.target.selectionStart);
              setPick(0);
            }}
            onSelect={(e) => setCursor(e.currentTarget.selectionStart)}
            onKeyDown={(e) => {
              if (offers.length) {
                if (e.key === "ArrowDown" || e.key === "ArrowUp") {
                  e.preventDefault();
                  const step = e.key === "ArrowDown" ? 1 : -1;
                  setPick((p) => (p + step + offers.length) % offers.length);
                  return;
                }
                if ((e.key === "Enter" && !e.metaKey && !e.ctrlKey) || e.key === "Tab") {
                  e.preventDefault();
                  insert(offers[Math.min(pick, offers.length - 1)]);
                  return;
                }
              }
              if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
                e.preventDefault();
                void send();
              }
            }}
          />
          {offers.length > 0 && (
            <ul className="nt-mentions" role="listbox" aria-label="Files">
              {offers.map((path, i) => (
                <li key={path}>
                  <button
                    type="button"
                    role="option"
                    aria-selected={i === pick}
                    className={cn("nt-mention", i === pick && "is-on")}
                    onMouseDown={(e) => {
                      e.preventDefault();
                      insert(path);
                    }}
                  >
                    <span className="nt-mention-name">{path.split("/").pop()}</span>
                    <span className="nt-mention-dir">{path.split("/").slice(0, -1).join("/")}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
        <div className="composer-row">
          <span className="composer-hint">
            Runs on this Mac with{" "}
            <span className="agent-pick" role="radiogroup" aria-label="Send to">
              {(["claude-code", "codex"] as WriterId[]).map((id) => {
                const problem = agentProblem(agents, id);
                return (
                  <button
                    key={id}
                    type="button"
                    role="radio"
                    aria-checked={taskAgent === id}
                    className={cn("agent-pick-option", taskAgent === id && "is-on", problem && "is-off")}
                    title={problem ?? `Send to ${agentName(id)}`}
                    onClick={() => setTaskAgent(id)}
                  >
                    {agentName(id)}
                    {problem && (
                      <span className="agent-pick-why">
                        {/not installed/.test(problem) ? "not installed" : "not signed in"}
                      </span>
                    )}
                  </button>
                );
              })}
            </span>{" "}
            <ModelPick agent={taskAgent} change={asking === "change"} />
          </span>
          <Button variant="ghost" size="sm" onClick={() => setNewTask(null)} disabled={busy}>
            Cancel
          </Button>
          <Button size="sm" onClick={() => void send()} disabled={busy || !text.trim() || !here}>
            {busy ? "Starting…" : parent ? "Fork" : asking === "change" ? "Start" : "Ask"}
            <span className="btn-keys">
              <Kbd>⌘</Kbd>
              <Kbd>↩</Kbd>
            </span>
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
