import { ArrowUp, Network } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Textarea } from "@/components/ui/textarea";
import { message } from "@/lib/backend";
import { taskTitle, type Annotation, type Task } from "@/lib/model";
import { repoPath, useStore } from "@/lib/store";
import { cn } from "@/lib/utils";
import { taskEffort, taskMode, taskModel } from "@/lib/taskModel";
import { useComposerMenu } from "./ComposerMenu";
import { SettingPicks, useNextSettings } from "./ModelPick";
import { AgentPick, WhereBar } from "./WhereBar";
import { agentProblem } from "./WikiView";
import { usePastedPictures } from "./Pictures";
import { dropThread, moveThread, useNewThreads, writeThread } from "@/lib/newThreads";

/** A command the repository keeps in .claude/commands. */
interface RepoCommand {
  name: string;
  description: string;
  hint: string;
  body: string;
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

/** The box a task starts from, not tied to a page or to lines of a file: a
 *  change runs in a worktree of its own, a question just answers. Typing @
 *  offers the repository's files to point the agent at. With *fork*, the task
 *  starts from that change instead of the repository; else its words are those
 *  of the unsent *thread*, which keeps them while the person reads elsewhere. */
export function NewTaskForm({ repo: here, fork, thread = "", onCancel }: { repo: string; fork?: string; thread?: string; onCancel?: () => void }) {
  const { repos, data, call, go, refreshNotes, loadFiles, agents, taskAgent, setAccountsOpen } = useStore();
  const threads = useNewThreads(here);
  const [forkText, setForkText] = useState("");
  const text = fork ? forkText : (threads.list.find((t) => t.id === thread)?.text ?? "");
  // Several changes in one go (a picture that comes in) each see the last.
  const now = useRef(text);
  now.current = text;
  const setText = (next: string | ((was: string) => string)) => {
    now.current = typeof next === "string" ? next : next(now.current);
    if (fork) setForkText(now.current);
    else writeThread(here, thread, now.current);
  };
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
  const settings = useNextSettings(taskAgent, !crew);
  const pics = usePastedPictures({ repo: here, text, setText });
  const { words, setWords } = pics;
  const menu = useComposerMenu({ repo: here, agent: taskAgent, text: words, setText: setWords, box, settings, extra: commands });

  const send = async () => {
    if (!text.trim() || busy || pics.busy) return;
    if (!ready) return setHeld(true);
    const problem = agentProblem(agents, taskAgent);
    if (problem) {
      setAccountsOpen(true);
      toast.error(problem);
      return;
    }
    const base = repoPath(data[here], "");
    if (!base) return toast.error("This project is not open yet");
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
            mode: taskMode(taskAgent),
            separate: true,
            ...(parent ? { parent: parent.id } : {}),
          });
      // The task's own screen reads it from the notes: have them first.
      await refreshNotes(here);
      onCancel?.();
      go({ kind: "task", repo: here, task: task.id });
      if (!fork) dropThread(here, thread);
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
      {pics.row}
      <div className="nt-box" onDragOver={pics.onDragOver} onDrop={pics.onDrop}>
        <Textarea
          ref={box}
          autoFocus
          rows={fork ? 5 : 4}
          value={words}
          onPaste={pics.onPaste}
          placeholder={
            parent
              ? "What should the fork do next? Type @ to point at a file."
              : crew
                ? "State a goal. One agent splits it, CodeNib checks the split against the code, and you say go."
                : `Ask, or say what to change. Type @ to point at a file, / for commands.`
          }
          onChange={(e) => {
            setWords(e.target.value);
            menu.track(e);
            setHeld(false);
          }}
          onSelect={menu.track}
          onKeyDown={(e) => {
            // Enter also ends a word typed with an input method.
            if (e.nativeEvent.isComposing || e.keyCode === 229) return;
            if (menu.onKey(e)) return;
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              void send();
            }
          }}
        />
        {menu.menu}
      </div>
      {crew && text.trim() && (
        <p className="nt-crew-note">One agent plans the split and CodeNib checks it against the code. Nothing starts until you say go.</p>
      )}
      <div className="composer-row">
        {!fork && (
          <WhereBar
            repo={here}
            onRepo={(path) => {
              // The words go along to the repository they turn out to be about.
              moveThread(here, path, thread);
              go({ kind: "start", repo: path });
            }}
          />
        )}
        <span className="composer-hint">
          <AgentPick />
          <SettingPicks repo={here} settings={settings} />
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
          disabled={busy || held || pics.busy || !text.trim()}
        >
          <ArrowUp />
        </button>
      </div>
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
