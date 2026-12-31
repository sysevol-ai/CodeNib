import { ArrowUp, Laptop, LoaderCircle, Network, Server } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Textarea } from "@/components/ui/textarea";
import { AGENT_IDS, backend, hostOf, message, type RepoView, type WriterId } from "@/lib/backend";
import { agentProblem } from "@/lib/agentProblem";
import { agentName, taskTitle, type Annotation, type Task } from "@/lib/model";
import { repoPath, useStore } from "@/lib/store";
import { cn } from "@/lib/utils";
import { taskMode } from "@/lib/taskModel";
import { AgentLogo } from "./AgentLogo";
import { useComposerMenu } from "./ComposerMenu";
import { SettingPicks, useNextSettings } from "./ModelPick";
import { bring, machinesFor, projectsOnce, siblings, useAgentsAt, worksThere, type Machine } from "@/lib/machines";
import { sendAlong } from "@/lib/pictures";
import { AgentPick, Choice, Pick, WhereBar } from "./WhereBar";
import { aboutProject, HostAgentNote, MachineNote, stuck, usualFolder } from "./Machine";
import type { ProjectChoice } from "./ProjectPick";
import { usePastedPictures } from "./Pictures";
import { aimThread, chooseThread, comingProject, filesAway, holdThread, moveThread, onScreen, theThread, unholdThread, useNewThreads, writeThread, type Place } from "@/lib/newThreads";
import { forgetPlacing, isGoing, stopPlacing, usePlaceProject, usePlacing } from "@/lib/placing";
import { canStart, chosenFor, expandCommand, runBy, useSendThread, type RepoCommand } from "@/lib/sending";
import { useExperiment } from "@/lib/experiments";

/** The box a task starts from, not tied to a page or to lines of a file: a
 *  change runs in a worktree of its own, a question just answers. Typing @
 *  offers the repository's files to point the agent at. With *fork*, the task
 *  starts from that change instead of the repository; else its words are those
 *  of the unsent *thread*, which keeps them while the person reads elsewhere. */
export function NewTaskForm({ repo: here, fork, thread = "", onCancel }: { repo: string; fork?: string; thread?: string; onCancel?: () => void }) {
  const { repos, projects, hosts, data, checkouts, open, addRepository, refreshRepos, call, go, refreshNotes, loadFiles, taskAgent, setAccountsOpen } = useStore();
  const unsent = useNewThreads(here).list.find((t) => t.id === thread);
  const [forkText, setForkText] = useState("");
  const text = fork ? forkText : (unsent?.text ?? "");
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
  const busy = fork ? forking : !!unsent?.sending;
  /** Sent while its project was still opening, or on its way to a machine: it
   *  goes once that is done, also when the person looks elsewhere by then. */
  const held = !!unsent?.held;
  /** Once sent it has its own choices: those made elsewhere since are not for
   *  it, and those made in its bar are. */
  const own = fork ? undefined : unsent?.by;
  const agent = own?.agent ?? taskAgent;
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
  const agents = useAgentsAt(there, unsent?.to?.alias);
  /** Several agents: the goal is split first, and starts on a go. */
  const crewOffered = useExperiment("crew");
  const [crewNext, setCrewNext] = useState(false);
  // Turned off again, a goal is not split unasked.
  const crew = (own?.crew ?? crewNext) && crewOffered;
  const box = useRef<HTMLTextAreaElement>(null);
  const d = data[here];
  const project = repos.find((r) => r.path === here);
  const ready = canStart(project, d);
  const sendThread = useSendThread();

  // The machine it runs on, when that one does not have the project yet; and
  // the project, when that is not in the app yet.
  const to = unsent?.to;
  const about = project && aboutProject(project, to);
  const coming = comingProject(to) !== null;
  const placing = usePlacing(thread);
  const placeProject = usePlaceProject();
  /** The thread stands in *from* now, and goes on to where it is to run. */
  const place = async (from: string, copying = false) => {
    const target = theThread(from, thread)?.to;
    if (!target) return;
    const { slug, fresh } = target;
    const there = await placeProject(thread, slug ? { slug } : fresh ? { fresh } : { repo: from }, target, copying);
    if (there) arrive(from, there);
  };
  const arrive = (from: string, there: RepoView, next?: Place) => {
    // Someone reading elsewhere by now is not pulled away.
    const waits = onScreen.has(thread);
    if (!next) worksThere(there.id, there.path);
    moveThread(from, there.path, thread, next);
    if (waits) go({ kind: "start", repo: there.path });
  };
  /** That machine cannot read a project that is only on GitHub: this Mac gets
   *  it, and sends its copy there. */
  const placeByMac = async () => {
    const target = theThread(here, thread)?.to;
    if (!target?.slug) return;
    const { alias, folder, slug } = target;
    const mac = await placeProject(thread, { slug }, { alias: "", folder: `~/CodeNib/${slug}` });
    if (!mac) return;
    arrive(here, mac, { alias, folder });
    await place(mac.path, true);
  };
  const showAt = async (m: Machine) => {
    if (m.via) {
      await backend.openClone(m.via, m.key!);
      await refreshRepos();
    }
    if (m.key === here) return aimThread(here, thread, undefined);
    moveThread(here, m.key!, thread);
    go({ kind: "start", repo: m.key! });
  };
  const onMachine = async (m: Machine) => {
    if (!about || isGoing(thread)) return;
    forgetPlacing(thread);
    if (!m.key) {
      const { slug, fresh } = to ?? {};
      aimThread(here, thread, { alias: m.alias, folder: to?.alias === m.alias ? to.folder : usualFolder(about), slug, fresh });
      return;
    }
    try {
      await showAt(m);
      worksThere(about.id, m.key);
    } catch (error) {
      toast.error(message(error));
    }
  };
  // Another project keeps the machine that is shown, if it can be there.
  const at = to ? to.alias : (project?.alias ?? "");
  const along = async (work: () => Promise<void>) => {
    if (isGoing(thread)) return;
    forgetPlacing(thread);
    try {
      await work();
    } catch (error) {
      toast.error(message(error));
    }
  };
  const choose: ProjectChoice = {
    onProject: ({ repo }) =>
      void along(async () => {
        const on = machinesFor(repos, hosts, repo.path).filter((m) => m.key);
        await showAt(on.find((m) => m.alias === at) ?? on.find((m) => m.key === repo.path)!);
      }),
    onSlug: (slug) => {
      const known = projectsOnce(projects, here).find(({ all }) => all.some((r) => r.remote?.toLowerCase() === slug.toLowerCase()));
      if (known) return choose.onProject(known);
      void along(async () => aimThread(here, thread, { alias: at, folder: usualFolder({ name: slug, remote: slug }), slug }));
    },
    onFresh: (name) => void along(async () => aimThread(here, thread, { alias: at, folder: usualFolder({ name, remote: null }), fresh: true })),
    onFolder: (path) => void along(() => addRepository(path, { repo: here, id: thread })),
    onPickFolder: () =>
      void along(async () => {
        const path = await backend.pickFolder();
        if (path) await addRepository(path, { repo: here, id: thread });
      }),
  };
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
  const next = useNextSettings(agent, !crew && !home);
  const settings = own
    ? {
        ...next,
        model: own.model,
        effort: own.effort,
        mode: own.mode,
        set: (change: Parameters<typeof next.set>[0]) => {
          next.set(change);
          chooseThread(here, thread, { ...own, ...change, mode: change.mode === undefined ? own.mode : taskMode(agent) });
        },
      }
    : next;
  const pics = usePastedPictures({ repo: here, kept: unsent?.kept, text, setText });
  const { words, setWords } = pics;
  const menu = useComposerMenu({ repo: here, away: coming, agent, text: words, setText: setWords, box, settings, extra: commands });

  const send = async () => {
    // One that waits is sent once; what stopped on its way is tried again.
    if (busy || (held && (!to || isGoing(thread)))) return;
    if (pics.busy) return pics.whenHere(() => void sendNow.current());
    if (!text.trim()) return;
    if (to && !coming && (!project || stuck(project, repos, to.alias))) return;
    const problem = (fork ? takers : [agent]).map((id) => agentProblem(agents, id)).find(Boolean);
    if (problem) {
      // What to do about one on a host stands under the box.
      if (fork || !(to ? to.alias : project?.alias)) setAccountsOpen(true);
      toast.error(problem);
      return;
    }
    if (!fork) {
      const by = own ?? chosenFor(agent, crew);
      if (to || !ready || (unsent && filesAway(unsent).length)) holdThread(here, thread, by);
      else void sendThread(here, thread, by);
      if (to && !isGoing(thread)) void place(here);
      return;
    }
    const base = repoPath(data[here], "");
    if (!base || !parent) return toast.error("This project is not open yet");
    setForking(true);
    try {
      const forkTo = async (id: WriterId) => {
        const said = await call<Annotation>(here, "POST", `${base}/annotations`, { kind: "change", text: expandCommand(text, commands), on: {} });
        return call<Task>(here, "POST", `${base}/tasks`, {
          annotations: [said.id],
          ...runBy(id),
          mode: taskMode(id),
          separate: true,
          parent: parent.id,
        });
      };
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
      go({ kind: "task", repo: there, task: made[0].id });
    } catch (error) {
      toast.error(message(error));
    } finally {
      setForking(false);
    }
  };
  const sendNow = useRef(send);
  sendNow.current = send;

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
            if (held) unholdThread(here, thread);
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
      {!fork && !home && (
        <WhereBar
          repo={here}
          to={to}
          box={box}
          sent={busy || placing?.state === "going"}
          choose={choose}
          onMachine={(m) => void onMachine(m)}
        />
      )}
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
      {!fork && project && !to && <FolderNote project={project} held={held} />}
      {about && to && (
        <MachineNote
          project={about}
          to={to}
          placing={placing}
          held={held}
          onFolder={(folder) => {
            aimThread(here, thread, { ...to, folder });
            // What went wrong was about the folder it had.
            if (placing?.state === "failed") forgetPlacing(thread);
          }}
          onPlace={(copying) => void place(here, copying)}
          onMacFirst={to.slug ? () => void placeByMac() : undefined}
          onStop={() => {
            unholdThread(here, thread);
            stopPlacing(thread);
          }}
        />
      )}
      {!fork && !home && !placing && <HostAgentNote alias={to ? to.alias : (project?.alias ?? "")} agent={agent} />}
      {(busy || (held && !to && !project?.no_git)) && !fork && (
        <p className="nt-sent" role="status">
          <LoaderCircle className="status-spin" />
          {busy
            ? "Sent. Starting the thread…"
            : ready && unsent && filesAway(unsent).length
              ? "Sends once the files with it are here"
              : "Sends once the project is open"}
        </p>
      )}
      <div className="composer-row">
        <span className="composer-hint">
          {fork ? (
            <>
            {machines.length > 1 && (
              <Pick
                icon={hostOf(there) ? <Server /> : <Laptop />}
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
              {AGENT_IDS.map((id) => (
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
                  <AgentLogo id={id} />
                  {agentName(id)}
                </button>
              ))}
            </span>
            </>
          ) : (
            <>
              <AgentPick repo={here} alias={to?.alias} agent={agent} onPick={(id) => own && chooseThread(here, thread, chosenFor(id, crew))} />
              <SettingPicks repo={here} settings={settings} />
            </>
          )}
          {!fork && !home && crewOffered && (
            <button
              type="button"
              className="crew-pick"
              aria-pressed={crew}
              onClick={() => {
                setCrewNext(!crew);
                if (own) chooseThread(here, thread, { ...own, crew: !crew });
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
  const { projects: open } = useStore();
  const projects = projectsOnce(open, "");
  const name = (i: number) => projects[i % projects.length]?.repo.name.split("/").pop();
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
