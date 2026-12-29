import { ArrowUp, Bot, Laptop, LoaderCircle, Network, Server } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Textarea } from "@/components/ui/textarea";
import { backend, message, type RepoView, type WriterId } from "@/lib/backend";
import { agentName, taskTitle, type Annotation, type Task } from "@/lib/model";
import { repoPath, useStore } from "@/lib/store";
import { cn } from "@/lib/utils";
import { taskEffort, taskMode, taskModel } from "@/lib/taskModel";
import { useComposerMenu } from "./ComposerMenu";
import { SettingPicks, useNextSettings, WRITERS } from "./ModelPick";
import { bring, siblings } from "@/lib/machines";
import { sendAlong } from "@/lib/pictures";
import { AgentPick, Choice, Pick, WhereBar } from "./WhereBar";
import { agentProblem } from "./WikiView";
import { usePastedPictures } from "./Pictures";
import { dropThread, moveThread, onScreen, sendingThread, useNewThreads, writeThread } from "@/lib/newThreads";
import { useExperiment } from "@/lib/experiments";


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
  const { repos, data, checkouts, open, refreshRepos, call, go, refreshNotes, loadFiles, agents, taskAgent, setAccountsOpen } = useStore();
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
  const [forking, setForking] = useState(false);
  // Kept with the thread: a person who looks elsewhere meanwhile comes back to
  // one on its way, not to words that seem unsent.
  const busy = fork ? forking : !!threads.list.find((t) => t.id === thread)?.sending;
  const setBusy = (on: boolean) => (fork ? setForking(on) : sendingThread(here, thread, on));
  useEffect(() => {
    onScreen.add(thread);
    return () => void onScreen.delete(thread);
  }, [thread]);
  /** Agents that each get a fork of their own. */
  const [takers, setTakers] = useState<WriterId[]>([taskAgent]);
  const takes = (id: WriterId, on: boolean) =>
    setTakers((was) => (on ? [...was, id] : was.length > 1 ? was.filter((x) => x !== id) : was));
  /** The machine a fork goes to: this project there, open or a clone to open. */
  const [there, setThere] = useState(here);
  const host = repos.find((r) => r.path === here)?.host ?? "";
  /** Said to CodeNib itself, which has others do the work. */
  const home = !!repos.find((r) => r.path === here)?.home;
  const machines = fork
    ? [
        { path: here, host, open: true },
        ...siblings(repos, here).map((r) => ({ path: r.path, host: r.host, open: true })),
        ...(checkouts[here] ?? [])
          .filter((c) => c.kind === "clone" && c.host !== host && !c.error && !repos.some((r) => r.path === c.key))
          .map((c) => ({ path: c.key, host: c.host, open: false })),
      ]
    : [];
  const goThere = async (to: (typeof machines)[number]) => {
    setThere(to.path);
    try {
      if (!to.open) {
        await backend.openClone(here, to.path);
        await refreshRepos();
      } else if (repos.find((r) => r.path === to.path)?.status !== "ready") open(to.path);
    } catch (error) {
      setThere(here);
      toast.error(message(error));
    }
  };
  const opening = there !== here && !data[there]?.info;
  /** Several agents: the goal is split first, and starts on a go. */
  const crewOffered = useExperiment("crew");
  const [crewOn, setCrew] = useState(false);
  // Turned off again, a goal is not split unasked.
  const crew = crewOn && crewOffered;
  /** Sent while the repository was still opening: it goes once that is done. */
  const [held, setHeld] = useState(false);
  const box = useRef<HTMLTextAreaElement>(null);
  const d = data[here];
  const project = repos.find((r) => r.path === here);
  const ready = project?.status === "ready" && !project.no_git && !!d?.info && !!d.notes;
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
  const settings = useNextSettings(taskAgent, !crew && !home);
  const pics = usePastedPictures({ repo: here, text, setText });
  const { words, setWords } = pics;
  const menu = useComposerMenu({ repo: here, agent: taskAgent, text: words, setText: setWords, box, settings, extra: commands });

  const send = async () => {
    if (busy) return;
    if (pics.busy) return pics.whenHere(() => void sendHeld.current());
    if (!text.trim()) return;
    if (!ready) return setHeld(true);
    const problem = (parent ? takers : [taskAgent]).map((id) => agentProblem(agents, id)).find(Boolean);
    if (problem) {
      setAccountsOpen(true);
      toast.error(problem);
      return;
    }
    const base = repoPath(data[here], "");
    if (!base) return toast.error("This project is not open yet");
    setBusy(true);
    try {
      const write = () =>
        call<Annotation>(here, "POST", `${base}/annotations`, {
          kind: parent ? "change" : "request",
          text: expandCommand(text, commands),
          on: {},
        });
      const runBy = (id: WriterId) => ({ agent: id, model: taskModel(id), effort: taskEffort(id) });
      // CodeNib itself changes nothing: a mode chosen for changes, such as Plan,
      // would hold it back where no bar shows it.
      const modeFor = (id: WriterId) => (home ? "" : taskMode(id));
      const forkTo = async (id: WriterId) =>
        call<Task>(here, "POST", `${base}/tasks`, {
          annotations: [(await write()).id],
          ...runBy(id),
          mode: modeFor(id),
          separate: true,
          parent: parent!.id,
        });
      if (parent) {
        const made: Task[] = [];
        for (const id of takers) {
          if (there === here) {
            made.push(await forkTo(id));
            continue;
          }
          // First what is with the words: a thread is not brought for a message that cannot go.
          const said = await sendAlong(call, data, here, there, text);
          const task = await bring(data, here, parent, there, { agent: id });
          await call(there, "POST", repoPath(data[there], `/tasks/${task.id}/messages`)!, { text: expandCommand(said, commands) });
          made.push(task);
        }
        await refreshNotes(there);
        onCancel?.();
        return go({ kind: "task", repo: there, task: made[0].id });
      }
      const note = await write();
      const how = runBy(taskAgent);
      const task = crew
        ? await call<Task>(here, "POST", `${base}/crews`, { annotation: note.id, ...how })
        : await call<Task>(here, "POST", `${base}/tasks`, {
            annotations: [note.id],
            ...how,
            mode: modeFor(taskAgent),
            separate: true,
          });
      // The task's own screen reads it from the notes: have them first.
      await refreshNotes(here);
      onCancel?.();
      // Someone reading elsewhere by now is not pulled away.
      const waits = onScreen.has(thread);
      dropThread(here, thread);
      if (waits) go({ kind: "task", repo: here, task: task.id });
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
          readOnly={busy}
          onPaste={pics.onPaste}
          placeholder={
            parent
              ? "What should the fork do next? Type @ to point at a file."
              : home
                ? "Say what you want done, in which project, and by whom. CodeNib starts the threads and follows them."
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
        {pics.button}
        {menu.menu}
      </div>
      {parent && there !== here && (
        <p className="nt-crew-note">
          {opening
            ? `Opening the project on ${machines.find((m) => m.path === there)?.host}…`
            : "It goes on there with its commits and what was said, in that machine's environment and with its sign-in. Merge it back from there."}
        </p>
      )}
      {parent && there === here && takers.some((id) => id !== parent.agent) && (
        <p className="nt-crew-note">
          {takers.length > 1 ? "Each works on a fork of its own. " : ""}
          {takers.filter((id) => id !== parent.agent).map(agentName).join(" and ")} cannot open {agentName(parent.agent)}'s session, so CodeNib hands
          over what was said there and every change made.
        </p>
      )}
      {home && !text.trim() && <HomeExamples onPick={(words) => { setText(words); box.current?.focus(); }} />}
      {crew && text.trim() && (
        <p className="nt-crew-note">One agent plans the split and CodeNib checks it against the code. Nothing starts until you say go.</p>
      )}
      {!fork && project && <FolderNote project={project} held={held} />}
      {(busy || (held && !project?.no_git)) && !fork && (
        <p className="nt-sent" role="status">
          <LoaderCircle className="status-spin" />
          {busy ? "Sent. Starting the thread…" : "Sends once the project is open"}
        </p>
      )}
      <div className="composer-row">
        {!fork && !home && (
          <WhereBar
            repo={here}
            sent={busy}
            onRepo={(path) => {
              // The words go along to the repository they turn out to be about.
              moveThread(here, path, thread);
              go({ kind: "start", repo: path });
            }}
          />
        )}
        <span className="composer-hint">
          {fork ? (
            <>
            {machines.length > 1 && (
              <Pick
                icon={there === here ? <Laptop /> : <Server />}
                label={machines.find((m) => m.path === there)?.host ?? host}
                title="The machine it works on"
                box={box}
              >
                {machines.map((m) => (
                  <Choice key={m.path} on={m.path === there} label={m.host} detail={m.path === here ? "with this thread" : undefined} onPick={() => void goThere(m)} />
                ))}
              </Pick>
            )}
            <span className="fork-takers" role="group" aria-label="Who gets a fork">
              {WRITERS.map((id) => (
                <button
                  key={id}
                  type="button"
                  className="crew-pick"
                  aria-pressed={takers.includes(id)}
                  title={agentProblem(agents, id) || `${takers.includes(id) ? "Leave out" : "Give a fork to"} ${agentName(id)}`}
                  onClick={() => {
                    takes(id, !takers.includes(id));
                    box.current?.focus();
                  }}
                >
                  <Bot />
                  {agentName(id)}
                </button>
              ))}
            </span>
            </>
          ) : (
            <>
              <AgentPick />
              <SettingPicks repo={here} settings={settings} />
            </>
          )}
          {!fork && !home && crewOffered && (
            <button
              type="button"
              className="crew-pick"
              aria-pressed={crew}
              onClick={() => {
                setCrew((on) => !on);
                box.current?.focus();
              }}
              title="An experiment: several agents, the goal split into parts that run side by side where the code allows it"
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
        {busy && fork && (
          <span className="nt-state" role="status">
            Starting…
          </span>
        )}
        <button
          type="button"
          className={cn("ag-send", text.trim() && "is-on")}
          aria-label={fork ? "Fork" : "Send"}
          title={`${fork ? "Fork" : "Send"} (↩)`}
          onClick={() => void send()}
          disabled={busy || held || pics.busy || opening || !text.trim()}
        >
          <ArrowUp />
        </button>
      </div>
    </div>
  );
}

/** What stands between agents and the folder this project was opened on, and
 *  the one step that settles it. */
function FolderNote({ project, held }: { project: RepoView; held: boolean }) {
  const { startGit, addRepository } = useStore();
  const [busy, setBusy] = useState(false);
  const settle = async (step: () => Promise<void>) => {
    setBusy(true);
    try {
      await step();
    } catch (error) {
      toast.error(message(error));
    } finally {
      setBusy(false);
    }
  };
  const top = project.part_of;
  if (!project.no_git && !top) return null;
  return (
    <div className="nt-folder" role="note">
      <p>
        {top
          ? `This is a folder of ${top.split("/").pop()}. Agents work on all of ${top.split("/").pop()} and start at its top, not here.`
          : "Git does not keep this folder yet. Agents work on a copy that git makes, so they cannot start without it."}
        {held && !top && " What you wrote goes once git is started."}
      </p>
      {top ? (
        <Button variant="outline" size="sm" disabled={busy} onClick={() => void settle(() => addRepository(top))}>
          Open {top.split("/").pop()}
        </Button>
      ) : (
        <Button
          variant="outline"
          size="sm"
          disabled={busy}
          title="Runs git init here. No file changes and nothing is committed."
          onClick={() => void settle(() => startGit(project.path)).then(() => window.dispatchEvent(new Event("codenib:focus-box")))}
        >
          {busy ? "Starting…" : "Start git here"}
        </Button>
      )}
    </div>
  );
}

/** What can be said to CodeNib, in the person's own projects. */
function HomeExamples({ onPick }: { onPick: (words: string) => void }) {
  const { projects } = useStore();
  const name = (i: number) => projects[i % projects.length]?.name.split("/").pop();
  if (!projects.length) return <p className="nt-crew-note">Open a project first, or name a folder or a GitHub repository and CodeNib opens it.</p>;
  const examples = [
    `In ${name(0)}, have Claude fix the failing tests, then let Codex review the change.`,
    `Ask Claude and Codex the same in ${name(0)}: where would a new contributor get stuck? Compare their answers.`,
    projects.length > 1 ? `Update the README of ${name(0)} and ${name(1)}, one thread each.` : `Which threads in ${name(0)} wait for me, and for what?`,
  ];
  return (
    <ul className="nt-examples">
      {examples.map((words) => (
        <li key={words}>
          <button type="button" onClick={() => onPick(words)}>
            {words}
          </button>
        </li>
      ))}
    </ul>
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
            It starts from {title}, with its changes, in a worktree of its own. Merge it back into that thread, or on
            its own.
          </DialogDescription>
        </DialogHeader>
        {fork && <NewTaskForm repo={fork.repo} fork={fork.parent} onCancel={() => setFork(null)} />}
      </DialogContent>
    </Dialog>
  );
}
