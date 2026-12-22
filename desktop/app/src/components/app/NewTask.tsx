import { ArrowUp, Network } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Textarea } from "@/components/ui/textarea";
import { message, type WriterId } from "@/lib/backend";
import { matchFiles } from "@/lib/fileMatch";
import { agentName, taskTitle, type Annotation, type Task } from "@/lib/model";
import { repoPath, useStore } from "@/lib/store";
import { cn } from "@/lib/utils";
import { taskEffort, taskMode, taskModel } from "@/lib/taskModel";
import { ModelPick } from "./ModelPick";
import { agentProblem } from "./WikiView";


/** The `@word` being typed just before the cursor, if any. */
function mentionAt(text: string, cursor: number): { start: number; query: string } | null {
  const before = text.slice(0, cursor);
  const m = /(^|\s)@([^\s@]*)$/.exec(before);
  return m ? { start: cursor - m[2].length - 1, query: m[2] } : null;
}

/** A command the repository keeps in .claude/commands. */
interface RepoCommand {
  name: string;
  description: string;
  hint: string;
  body: string;
}

/** The `/name` being typed at the very start of the task, if any. */
function commandAt(text: string, cursor: number): { query: string } | null {
  const m = /^\/([^\s]*)$/.exec(text.slice(0, cursor));
  return m ? { query: m[1].toLowerCase() } : null;
}

/** A task that starts with one of the repository's commands becomes that
 *  command's text, with what follows the name as its $ARGUMENTS (and $1,
 *  $2… word by word), so either agent gets the whole prompt. */
export function expandCommand(text: string, commands: RepoCommand[]): string {
  const m = /^\/(\S+)(?:\s+([\s\S]*))?$/.exec(text.trim());
  const command = m && commands.find((c) => c.name === m[1]);
  if (!m || !command) return text.trim();
  const args = (m[2] ?? "").trim();
  const words = args ? args.split(/\s+/) : [];
  let used = false;
  const body = command.body
    .replace(/\$ARGUMENTS/g, () => ((used = true), args))
    .replace(/\$([1-9])/g, (_, n: string) => ((used = true), words[Number(n) - 1] ?? ""));
  return (used || !args ? body : `${body}\n\n${args}`).trim();
}

/** Words typed and not sent, by repository: they wait while the person reads
 *  something else. */
const unsent = new Map<string, string>();

/** The box a task starts from, not tied to a page or to lines of a file: a
 *  change runs in a worktree of its own, a question just answers. Typing @
 *  offers the repository's files to point the agent at. With *fork*, the task
 *  starts from that change instead of the repository. */
export function NewTaskForm({ repo: here, fork, onCancel }: { repo: string; fork?: string; onCancel?: () => void }) {
  const { repos, data, call, go, refreshNotes, loadFiles, agents, taskAgent, setTaskAgent, setAccountsOpen } = useStore();
  const [text, setText] = useState(() => (fork ? "" : (unsent.get(here) ?? "")));
  const [cursor, setCursor] = useState(0);
  const [pick, setPick] = useState(0);
  const [busy, setBusy] = useState(false);
  /** Several agents: the goal is split first, and starts on a go. */
  const [crew, setCrew] = useState(false);
  /** Sent while the repository was still opening: it goes once that is done. */
  const [held, setHeld] = useState(false);
  const box = useRef<HTMLTextAreaElement>(null);
  const d = data[here];
  const ready = repos.find((r) => r.path === here)?.status === "ready" && !!d?.info && !!d.notes;
  // A fork: a new change that starts on this change's branch.
  const parent = fork ? d?.notes?.tasks.find((t) => t.id === fork) : undefined;

  useEffect(() => {
    if (fork) return;
    if (text) unsent.set(here, text);
    else unsent.delete(here);
  }, [fork, here, text]);
  // ⌘N and ⌘L on this screen bring the cursor back to the box.
  useEffect(() => {
    const focus = () => box.current?.focus();
    window.addEventListener("codenib:focus-box", focus);
    return () => window.removeEventListener("codenib:focus-box", focus);
  }, []);
  useEffect(() => {
    if (ready && !d?.files) void loadFiles(here);
  }, [ready, here, d?.files, loadFiles]);

  // The repository's own commands, read once it is open.
  const [commands, setCommands] = useState<RepoCommand[]>([]);
  useEffect(() => {
    setCommands([]);
    const path = ready ? repoPath(data[here], "/commands") : null;
    if (!path) return;
    let live = true;
    call<{ commands: RepoCommand[] }>(here, "GET", path)
      .then((r) => live && setCommands(r.commands ?? []))
      .catch(() => undefined);
    return () => {
      live = false;
    };
    // Read again only for another repository or once it opened.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [here, ready]);
  const slash = commandAt(text, cursor);
  const commandOffers = slash
    ? commands
        .filter((c) => c.name.toLowerCase().includes(slash.query))
        .sort((a, b) => Number(!a.name.toLowerCase().startsWith(slash.query)) - Number(!b.name.toLowerCase().startsWith(slash.query)))
        .slice(0, 8)
    : [];

  const mention = mentionAt(text, cursor);
  const paths = useMemo(() => (d?.files ?? []).map((f) => f.path), [d?.files]);
  const fileOffers = mention ? (mention.query ? matchFiles(paths, mention.query, 8) : paths.slice(0, 8)) : [];
  const offers = commandOffers.length ? commandOffers.map((c) => c.name) : fileOffers;

  const pickCommand = (name: string) => {
    const next = `/${name} ${text.slice(cursor).replace(/^\s+/, "")}`;
    const at = name.length + 2;
    setText(next);
    setPick(0);
    window.requestAnimationFrame(() => {
      box.current?.focus();
      box.current?.setSelectionRange(at, at);
      setCursor(at);
    });
  };
  const choose = (offer: string) => (commandOffers.length ? pickCommand(offer) : insert(offer));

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
    if (!text.trim() || busy) return;
    if (!ready) return setHeld(true);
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
        kind: parent ? "change" : "request",
        text: expandCommand(text, commands),
        on: {},
      });
      const how = { agent: taskAgent, model: taskModel(taskAgent), effort: taskEffort(taskAgent) };
      const task = crew
        ? await call<Task>(here, "POST", `${base}/crews`, { annotation: note.id, ...how })
        : await call<Task>(here, "POST", `${base}/tasks`, {
            annotations: [note.id],
            ...how,
            mode: taskMode(),
            separate: true,
            ...(parent ? { parent: parent.id } : {}),
          });
      unsent.delete(here);
      setText("");
      // The task's own screen reads it from the notes: have them first.
      await refreshNotes(here);
      onCancel?.();
      go({ kind: "task", repo: here, task: task.id });
    } catch (error) {
      toast.error(message(error));
    } finally {
      setBusy(false);
    }
  };
  const sendHeld = useRef(send);
  sendHeld.current = send;
  useEffect(() => {
    if (!held || !ready) return;
    setHeld(false);
    void sendHeld.current();
  }, [held, ready]);

  return (
    <div className="nt-form">
      <div className="nt-box">
        <Textarea
          ref={box}
          autoFocus
          rows={fork ? 5 : 4}
          value={text}
          placeholder={
            parent
              ? "What should the fork do next? Type @ to point at a file."
              : crew
                ? "State a goal. One agent splits it, CodeNib checks the split against the code, and you say go."
                : `Ask, or say what to change. Type @ to point at a file${commands.length ? ", / for this repository's commands" : ""}.`
          }
          onChange={(e) => {
            setText(e.target.value);
            setCursor(e.target.selectionStart);
            setPick(0);
            setHeld(false);
          }}
          onSelect={(e) => setCursor(e.currentTarget.selectionStart)}
          onKeyDown={(e) => {
            // Enter also ends a word typed with an input method.
            if (e.nativeEvent.isComposing || e.keyCode === 229) return;
            if (offers.length) {
              if (e.key === "ArrowDown" || e.key === "ArrowUp") {
                e.preventDefault();
                const step = e.key === "ArrowDown" ? 1 : -1;
                setPick((p) => (p + step + offers.length) % offers.length);
                return;
              }
              if ((e.key === "Enter" && !e.metaKey && !e.ctrlKey && !e.shiftKey) || e.key === "Tab") {
                e.preventDefault();
                choose(offers[Math.min(pick, offers.length - 1)]);
                return;
              }
            }
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              void send();
            }
          }}
        />
        {commandOffers.length > 0 && (
          <ul className="nt-mentions" role="listbox" aria-label="Commands">
            {commandOffers.map((c, i) => (
              <li key={c.name}>
                <button
                  type="button"
                  role="option"
                  aria-selected={i === pick}
                  className={cn("nt-mention", i === pick && "is-on")}
                  onMouseDown={(e) => {
                    e.preventDefault();
                    pickCommand(c.name);
                  }}
                >
                  <span className="nt-mention-name">
                    /{c.name}
                    {c.hint && <span className="nt-command-hint"> {c.hint}</span>}
                  </span>
                  <span className="nt-mention-dir">{c.description}</span>
                </button>
              </li>
            ))}
          </ul>
        )}
        {!commandOffers.length && offers.length > 0 && (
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
          <ModelPick agent={taskAgent} change={!crew} />
          {!fork && (
            <button
              type="button"
              className="crew-pick"
              aria-pressed={crew}
              onClick={() => {
                setCrew((on) => !on);
                box.current?.focus();
              }}
              title="Several agents: the goal is split into parts that run side by side where the code allows it"
            >
              <Network />
              Crew
            </button>
          )}
        </span>
        {onCancel && (
          <Button variant="ghost" size="sm" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
        )}
        {(busy || held) && (
          <span className="nt-state" role="status">
            {busy ? "Starting…" : "Sends once it opens"}
          </span>
        )}
        <button
          type="button"
          className={cn("ag-send", text.trim() && "is-on")}
          aria-label={fork ? "Fork" : "Send"}
          title={`${fork ? "Fork" : "Send"} (↩)`}
          onClick={() => void send()}
          disabled={busy || held || !text.trim()}
        >
          <ArrowUp />
        </button>
      </div>
      {crew && text.trim() && (
        <p className="nt-crew-note">One agent plans the split and CodeNib checks it against the code. Nothing starts until you say go.</p>
      )}
    </div>
  );
}

/** Fork a change: a task that starts from it, over whatever is shown. */
export function ForkDialog() {
  const { fork, setFork, data } = useStore();
  const notes = fork ? data[fork.repo]?.notes : undefined;
  const parent = notes?.tasks.find((t) => t.id === fork?.parent);
  const title = parent ? `“${taskTitle(parent, notes?.annotations ?? [])}”` : "this change";
  return (
    <Dialog open={fork !== null} onOpenChange={(open) => !open && setFork(null)}>
      <DialogContent className="new-task">
        <DialogHeader>
          <DialogTitle>Fork this change</DialogTitle>
          <DialogDescription>
            A new task that starts from {title} with its changes, in a worktree of its own. Merging it brings that
            change too.
          </DialogDescription>
        </DialogHeader>
        {fork && <NewTaskForm repo={fork.repo} fork={fork.parent} onCancel={() => setFork(null)} />}
      </DialogContent>
    </Dialog>
  );
}
