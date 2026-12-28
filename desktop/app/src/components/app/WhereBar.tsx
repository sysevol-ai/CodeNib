import { Bot, Check, ChevronDown, Laptop, Server, SquareTerminal } from "lucide-react";
import { useEffect, useState, type ReactNode, type RefObject } from "react";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import type { WriterId } from "@/lib/backend";
import { choosePython, pythonName, useChoosing, type Environment } from "@/lib/environment";
import { agentName } from "@/lib/model";
import { repoPath, useStore } from "@/lib/store";
import { agentProblem } from "./WikiView";

/** With *box*, a choice leaves the words being written in focus, so Enter
 *  still sends them. */
export function Pick({ icon, label, title, children, box, disabled }: { icon: ReactNode; label: ReactNode; title: string; children: ReactNode; box?: RefObject<HTMLElement | null>; disabled?: boolean }) {
  return (
    <DropdownMenu>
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

/** The agent that does a new task. */
export function AgentPick() {
  const { agents, taskAgent, setTaskAgent } = useStore();
  return (
    <Pick icon={<Bot />} label={agentName(taskAgent)} title="The agent that does it">
      {(["claude-code", "codex"] as WriterId[]).map((id) => {
        const problem = agentProblem(agents, id);
        return (
          <Choice
            key={id}
            on={taskAgent === id}
            label={agentName(id)}
            detail={problem ? (/not installed/.test(problem) ? "not installed" : "not signed in") : undefined}
            onPick={() => setTaskAgent(id)}
          />
        );
      })}
    </Pick>
  );
}

/** Where a task will run, said before it starts and changed in place: the
 *  machine and repository, the branch it starts from, and the Python if the person
 *  chose one. Once *sent*, it stays where it was sent. */
export function WhereBar({ repo, onRepo, sent }: { repo: string; onRepo: (path: string) => void; sent?: boolean }) {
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
  const hosts = [...new Set(projects.map((r) => r.host))];
  const using = env?.chosen ? env.pythons.find((p) => p.id === env.chosen) : undefined;
  return (
    <div className="where-bar" role="group" aria-label="Where it runs">
      {here && (
        <Pick
          icon={here.alias ? <Server /> : <Laptop />}
          label={
            <>
              {here.name.split("/").pop()}
              {branch && <span className="wb-branch"> / {branch}</span>}
            </>
          }
          disabled={sent}
          title={`Runs on ${here.alias ?? "this Mac"}: a change gets a new worktree that starts from ${branch || "here"}, with your uncommitted edits. Your own files stay as they are.`}
        >
          {hosts.map((host, i) => (
            <div key={host}>
              {i > 0 && <DropdownMenuSeparator />}
              <DropdownMenuLabel>{host}</DropdownMenuLabel>
              {projects
                .filter((r) => r.host === host)
                .map((r) => (
                  <Choice key={r.path} on={r.path === repo} label={r.name} onPick={() => r.path !== repo && onRepo(r.path)} />
                ))}
            </div>
          ))}
        </Pick>
      )}
      {using && (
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
