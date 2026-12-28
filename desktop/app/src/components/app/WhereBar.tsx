import { Bot, Check, ChevronDown, Folder, SquareTerminal } from "lucide-react";
import { useEffect, useState, type ReactNode, type RefObject } from "react";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import type { WriterId } from "@/lib/backend";
import { choosePython, pythonName, useChoosing, type Environment } from "@/lib/environment";
import { agentProblem } from "@/lib/agentProblem";
import { projectsOnce, THIS_MAC, useAgentsAt, type Machine } from "@/lib/machines";
import { agentName } from "@/lib/model";
import type { Place } from "@/lib/newThreads";
import { repoPath, useStore } from "@/lib/store";
import { MachinePick } from "./Machine";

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

export function Choice({ on, label, detail, onPick, disabled }: { on: boolean; label: string; detail?: string; onPick: () => void; disabled?: boolean }) {
  return (
    <DropdownMenuItem onSelect={onPick} disabled={disabled}>
      <Check className="wb-check" data-on={on ? "yes" : "no"} />
      <span className="wb-name">{label}</span>
      {detail && <span className="wb-detail">{detail}</span>}
    </DropdownMenuItem>
  );
}

/** The agent that does a new task in *repo*, or on the machine *alias*. A
 *  thread that has its own names it as *agent*, and is told of another. */
export function AgentPick({ repo, alias, agent, onPick }: { repo: string; alias?: string; agent?: WriterId; onPick?: (id: WriterId) => void }) {
  const { taskAgent, setTaskAgent } = useStore();
  const chosen = agent ?? taskAgent;
  const agents = useAgentsAt(repo, alias);
  return (
    <Pick icon={<Bot />} label={agentName(chosen)} title="The agent that does it">
      {(["claude-code", "codex"] as WriterId[]).map((id) => {
        const problem = agentProblem(agents, id);
        return (
          <Choice
            key={id}
            on={chosen === id}
            label={agentName(id)}
            detail={problem ? (/not installed/.test(problem) ? "not installed" : "not signed in") : undefined}
            onPick={() => {
              setTaskAgent(id);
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
 *  person chose one. *to* is a machine that does not have the project yet.
 *  Once *sent*, it stays where it was sent. */
export function WhereBar({
  repo,
  to,
  onRepo,
  onMachine,
  box,
  sent,
}: {
  repo: string;
  to?: Place;
  onRepo: (path: string) => void;
  onMachine: (machine: Machine) => void;
  box?: RefObject<HTMLElement | null>;
  sent?: boolean;
}) {
  const { repos, projects, data, checkouts, call } = useStore();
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
  const listed = projectsOnce(projects, repo);
  const using = env?.chosen ? env.pythons.find((p) => p.id === env.chosen) : undefined;
  return (
    <div className="where-bar" role="group" aria-label="Where it runs">
      {here && (
        <Pick
          icon={<Folder />}
          label={
            <>
              {here.name.split("/").pop()}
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
        >
          {listed.map(({ repo: r, on }) => (
            <Choice
              key={r.path}
              on={r.path === repo}
              label={r.name}
              detail={on.length > 1 || on[0] !== THIS_MAC ? on.join(", ") : undefined}
              onPick={() => r.path !== repo && onRepo(r.path)}
            />
          ))}
        </Pick>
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
