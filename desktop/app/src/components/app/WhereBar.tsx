import { Check, ChevronDown, SquareTerminal } from "lucide-react";
import { useEffect, useState, type ReactNode, type RefObject } from "react";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { AGENT_IDS, type WriterId } from "@/lib/backend";
import { choosePython, pythonName, useChoosing, type Environment } from "@/lib/environment";
import { agentProblem } from "@/lib/agentProblem";
import { useAgentsAt, type Machine } from "@/lib/machines";
import { agentName } from "@/lib/model";
import { comingProject, type Place } from "@/lib/newThreads";
import { repoPath, useStore } from "@/lib/store";
import { AgentLogo } from "./AgentLogo";
import { MachinePick } from "./Machine";
import { ProjectPick, type ProjectChoice } from "./ProjectPick";

/** With *box*, a choice leaves the words being written in focus, so Enter
 *  still sends them. */
export function Pick({ icon, label, title, children, box, disabled, onOpen }: { icon: ReactNode; label: ReactNode; title: string; children: ReactNode; box?: RefObject<HTMLElement | null>; disabled?: boolean; onOpen?: () => void }) {
  return (
    <DropdownMenu onOpenChange={(open) => open && onOpen?.()}>
      <DropdownMenuTrigger asChild disabled={disabled}>
        <button type="button" className="wb-pick" title={title}>
          {icon}
          <span className="wb-label">{label}</span>
          <ChevronDown className="wb-chev" aria-hidden="true" />
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent
        align="start"
        className="wb-menu"
        onCloseAutoFocus={(e) => {
          if (!box?.current) return;
          e.preventDefault();
          box.current.focus();
        }}
      >
        {children}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

export function Choice({ on, icon, label, detail, onPick, disabled }: { on: boolean; icon?: ReactNode; label: string; detail?: ReactNode; onPick: () => void; disabled?: boolean }) {
  return (
    <DropdownMenuItem onSelect={onPick} disabled={disabled}>
      <Check className="wb-check" data-on={on ? "yes" : "no"} />
      {icon}
      <span className="wb-name">{label}</span>
      {detail && <span className="wb-detail">{detail}</span>}
    </DropdownMenuItem>
  );
}

/** The agent that does a new task in *repo*, or on the machine *alias*. A
 *  thread that has its own names it as *agent*, and is told of another. With
 *  *apart* the choice is for that alone, not for the next task as well. */
export function AgentPick({ repo, alias, agent, apart, title = "The agent that does it", onPick }: { repo: string; alias?: string; agent?: WriterId; apart?: boolean; title?: string; onPick?: (id: WriterId) => void }) {
  const { taskAgent, setTaskAgent } = useStore();
  const chosen = agent ?? taskAgent;
  const agents = useAgentsAt(repo, alias);
  return (
    <Pick icon={<AgentLogo id={chosen} />} label={agentName(chosen)} title={title}>
      {AGENT_IDS.map((id) => {
        const problem = agentProblem(agents, id);
        return (
          <Choice
            key={id}
            on={chosen === id}
            icon={<AgentLogo id={id} />}
            label={agentName(id)}
            detail={problem ? (/not installed/.test(problem) ? "not installed" : "not signed in") : undefined}
            onPick={() => {
              if (!apart) setTaskAgent(id);
              onPick?.(id);
            }}
          />
        );
      })}
    </Pick>
  );
}

/** Where a task will run, said before it starts and changed in place: the
 *  project with the branch it starts from, the machine, and the Python if the
 *  person chose one. *to* is a machine that does not have the project yet, or
 *  a project that is not in the app yet. Once *sent*, it stays where it was
 *  sent. */
export function WhereBar({
  repo,
  to,
  choose,
  onMachine,
  box,
  sent,
}: {
  repo: string;
  to?: Place;
  choose: ProjectChoice;
  onMachine: (machine: Machine) => void;
  box?: RefObject<HTMLElement | null>;
  sent?: boolean;
}) {
  const { repos, data, checkouts, call } = useStore();
  const here = repos.find((r) => r.path === repo);
  const path = here?.status === "ready" && !here.no_git ? repoPath(data[repo], "/environment") : null;
  const { chosen } = useChoosing();
  const [env, setEnv] = useState<Environment | null>(null);
  useEffect(() => {
    setEnv(null);
    if (!path) return;
    let live = true;
    // A host's older CodeNib has no such route: the bar leaves it out.
    call<Environment>(repo, "GET", path)
      .then((e) => live && setEnv(e))
      .catch(() => undefined);
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [repo, path, chosen]);
  const branch = (checkouts[repo] ?? []).find((c) => c.kind === "source")?.branch;
  const using = env?.chosen ? env.pythons.find((p) => p.id === env.chosen) : undefined;
  return (
    <div className="where-bar" role="group" aria-label="Where it runs">
      {here && (
        <ProjectPick
          repo={repo}
          to={to}
          {...choose}
          label={
            <>
              {(comingProject(to) ?? here.name).split("/").pop()}
              {branch && !to && <span className="wb-branch"> / {branch}</span>}
            </>
          }
          disabled={sent}
          box={box}
          title={
            to
              ? "The project it is about"
              : `A change gets a new worktree that starts from ${branch || "here"}, with your uncommitted edits. Your own files stay as they are.`
          }
        />
      )}
      {here && <MachinePick repo={repo} to={to} onMachine={onMachine} box={box} disabled={sent} />}
      {using && !to && (
        <button
          type="button"
          className="wb-pick"
          title={`The Python you chose for commands and tests here${env?.proxy ? `. Proxy from ${env.proxy}` : ""}`}
          onClick={() => choosePython(repo)}
        >
          <SquareTerminal />
          <span className="wb-label">{pythonName(using)}</span>
        </button>
      )}
    </div>
  );
}
