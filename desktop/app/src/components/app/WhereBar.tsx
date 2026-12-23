import { Bot, Check, ChevronDown, Laptop, Server, SquareTerminal } from "lucide-react";
import { useEffect, useState, type ReactNode, type RefObject } from "react";
import { toast } from "sonner";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { message, type WriterId } from "@/lib/backend";
import { agentName } from "@/lib/model";
import { repoPath, useStore } from "@/lib/store";
import { agentProblem } from "./WikiView";

interface Python {
  id: string;
  name: string;
  version: string;
}

/** What a task started in the repository runs in. */
interface Environment {
  /** The one in use, by its id in `pythons`. */
  python: string;
  /** The one the person chose; "" when CodeNib found it. */
  chosen: string;
  pythons: Python[];
  /** Whether the project has Python in it; absent from an older CodeNib. */
  uses_python?: boolean;
  /** Where the proxy comes from; "" without one. */
  proxy: string;
}

/** With *box*, a choice leaves the words being written in focus, so Enter
 *  still sends them. */
export function Pick({ icon, label, title, children, box }: { icon: ReactNode; label: ReactNode; title: string; children: ReactNode; box?: RefObject<HTMLElement | null> }) {
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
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

const pythonName = (p: Python) => (p.version ? `${p.name} · ${p.version}` : p.name);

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
 *  machine and repository, the branch it starts from and the Python it finds. */
export function WhereBar({ repo, onRepo }: { repo: string; onRepo: (path: string) => void }) {
  const { repos, data, checkouts, call } = useStore();
  const here = repos.find((r) => r.path === repo);
  const path = here?.status === "ready" ? repoPath(data[repo], "/environment") : null;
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
  }, [repo, path]);
  const choose = (python: string) => {
    if (!path) return;
    call<Environment>(repo, "POST", path, { python })
      .then(setEnv)
      .catch((e) => toast.error(message(e)));
  };
  const branch = (checkouts[repo] ?? []).find((c) => c.kind === "source")?.branch;
  const hosts = [...new Set(repos.map((r) => r.host))];
  const using = env?.pythons.find((p) => p.id === env.python);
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
          title={`Runs on ${here.alias ?? "this Mac"}: a change gets a new worktree that starts from ${branch || "here"}, with your uncommitted edits. Your own files stay as they are.`}
        >
          {hosts.map((host, i) => (
            <div key={host}>
              {i > 0 && <DropdownMenuSeparator />}
              <DropdownMenuLabel>{host}</DropdownMenuLabel>
              {repos
                .filter((r) => r.host === host)
                .map((r) => (
                  <Choice key={r.path} on={r.path === repo} label={r.name} onPick={() => r.path !== repo && onRepo(r.path)} />
                ))}
            </div>
          ))}
        </Pick>
      )}
      {env && env.uses_python !== false && env.pythons.length > 0 && (
        <Pick
          icon={<SquareTerminal />}
          label={using ? pythonName(using) : "Environment"}
          title={`The Python the agent's commands and tests run on${env.proxy ? `. Proxy from ${env.proxy}` : ""}`}
        >
          <DropdownMenuLabel>Python for commands and tests</DropdownMenuLabel>
          <Choice on={!env.chosen} label="Automatic" detail={env.pythons.some((p) => /^\.?venv$/.test(p.name)) ? "the project's own" : "no .venv in the project yet"} onPick={() => choose("")} />
          {env.pythons.map((p) => (
            <Choice key={p.id} on={env.chosen === p.id} label={p.name} detail={p.version} onPick={() => choose(p.id)} />
          ))}
          <DropdownMenuSeparator />
          <p className="wb-note">{env.proxy ? `Proxy from ${env.proxy}` : "No proxy set"}</p>
        </Pick>
      )}
    </div>
  );
}
