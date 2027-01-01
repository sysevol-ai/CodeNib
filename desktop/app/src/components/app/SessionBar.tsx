import { Laptop, Plug, Server } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { agentName, type Task, type TaskEvent } from "@/lib/model";
import { repoPath, useStore } from "@/lib/store";
import { cn } from "@/lib/utils";
import type { Goal } from "./GoalPart";
import type { TaskEnv } from "./TaskList";

/** What a task's agent works with, as its own runs said. */
interface Session {
  known: boolean;
  model: string | null;
  version: string | null;
  cwd: string | null;
  context: number | null;
  window: number | null;
  compacted: number;
  mcp: { name: string; status: string; calls: number }[];
  skills: string[];
  skills_used: Record<string, number>;
  tools: Record<string, number>;
  instructions: { name: string; path: string; of: string }[];
  memory: { path: string; notes: string[] }[];
  goal?: Goal | null;
}

interface IndexStatus {
  indexes: { index_type: "bm25" | "vector" | "symbol_graph"; state: "built" | "missing" | "stale" | "failed" }[];
}

const INDEX = { symbol_graph: "Symbol graph", bm25: "Search by words", vector: "Search by meaning" };
const STATE = { built: "ready", missing: "not built", stale: "behind the code", failed: "failed" };

/** What is wrong with a server, where something is. Claude Code lists them as
 *  a run starts, when most are still connecting ("pending"): that says nothing. */
const SERVER: Record<string, string> = { "needs-auth": "needs a sign-in", failed: "did not start", disabled: "turned off" };
const fromAccount = (m: { name: string }) => m.name.startsWith("claude.ai ");

const short = (n: number) => (n >= 999_500 ? `${+(n / 1e6).toFixed(1)}M` : n >= 1000 ? `${Math.round(n / 1000)}k` : `${n}`);
const times = (n: number) => `${n} ${n === 1 ? "call" : "calls"}`;

/** The session, read again as the agent works. */
export function useSession(repo: string, task: Task | undefined, steps: number): Session | null {
  const { data, call } = useStore();
  const [session, setSession] = useState<Session | null>(null);
  const path = task ? repoPath(data[repo], `/tasks/${task.id}/session`) : null;
  const running = task?.status === "running";
  // A step at a time would ask too often of a busy agent.
  const beat = running ? Math.floor(steps / 4) : steps;
  useEffect(() => {
    if (!path) return;
    let live = true;
    const timer = window.setTimeout(
      () =>
        call<Session>(repo, "GET", path)
          .then((s) => live && setSession(s))
          .catch(() => undefined),
      running ? 600 : 0,
    );
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
  }, [call, repo, path, running, beat]);
  return session;
}

function Ring({ part }: { part: number }) {
  const round = 2 * Math.PI * 5;
  return (
    <svg className={cn("ss-ring", part > 0.8 && "is-full")} viewBox="0 0 14 14" aria-hidden="true">
      <circle cx="7" cy="7" r="5" />
      <circle cx="7" cy="7" r="5" strokeDasharray={`${Math.max(0.6, round * Math.min(1, part))} ${round}`} />
    </svg>
  );
}

function Row({ name, title, children, off }: { name: ReactNode; title?: string; children?: ReactNode; off?: boolean }) {
  return (
    <div className={cn("ss-row", off && "is-off")} title={title}>
      <span className="ss-name">{name}</span>
      {children && <span className="ss-what">{children}</span>}
    </div>
  );
}

function Part({ title, note, children }: { title: string; note?: string; children: ReactNode }) {
  return (
    <section className="ss-part">
      <h3>
        {title}
        {note && <span>{note}</span>}
      </h3>
      {children}
    </section>
  );
}

function Panel({ repo, task, where, session, events }: { repo: string; task: Task; where: TaskEnv | null; session: Session | null; events: TaskEvent[] }) {
  const { data, call, go, repos, checkouts } = useStore();
  const alias = where?.host ?? repos.find((r) => r.path === repo)?.alias ?? null;
  const [index, setIndex] = useState<IndexStatus | null>(null);
  const [allSkills, setAllSkills] = useState(false);
  const [allServers, setAllServers] = useState(false);
  const servers = session?.mcp ?? [];
  const accounts = servers.filter((m) => fromAccount(m) && !m.calls);
  const status = repoPath(data[repo], "/index-status");
  useEffect(() => {
    if (!status) return;
    let live = true;
    call<IndexStatus>(repo, "GET", status)
      .then((s) => live && setIndex(s))
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [call, repo, status]);
  const s = session;
  const agent = agentName(task.agent);
  const given = events.filter((e) => e.kind === "given" && e.text);
  const folder = task.worktree || s?.cwd || "";
  const used = Object.entries(s?.skills_used ?? {}).sort((a, b) => b[1] - a[1]);
  const idle = (s?.skills ?? []).filter((name) => !(name in (s?.skills_used ?? {})));
  const tools = Object.entries(s?.tools ?? {}).filter(([name]) => name !== "Skill");
  const checkout = checkouts[repo]?.find((c) => c.task === task.id)?.key;
  return (
    <div className="ss-panel">
      <Part title="Runs on">
        <Row name={alias ? `${alias}, over SSH` : "This Mac"}>{alias ? "a remote machine" : "not in the cloud"}</Row>
        {folder && <Row name={task.worktree ? "Its own worktree" : "Your checkout"} title={folder}><bdi className="mono ss-path">{folder}</bdi></Row>}
        {where && <Row name="Branch" title={where.label}><bdi className="mono ss-path">{where.label}</bdi></Row>}
        <Row name={agent}>{[s?.model?.replace(/^claude-/, ""), s?.version].filter(Boolean).join(" · ") || "default model"}</Row>
      </Part>
      <Part title="Context" note={s?.context && s.window ? `${short(s.context)} of ${short(s.window)}` : undefined}>
        {s?.context ? (
          <>
            {s.window && (
              <div className={cn("ss-bar", s.context / s.window > 0.8 && "is-full")}>
                <span style={{ width: `${Math.min(100, Math.max(0.5, (100 * s.context) / s.window))}%` }} />
              </div>
            )}
            {!s.window && <Row name={`${short(s.context)} tokens`} />}
            {s.compacted > 0 && <Row name={`Summed up ${s.compacted === 1 ? "once" : `${s.compacted} times`} to make room`} />}
          </>
        ) : (
          <p className="ss-none">{agent} has not said how full it is.</p>
        )}
      </Part>
      <Part title="From CodeNib's index">
        {given.map((e) => (
          <p key={e.seq} className="ss-none">
            Sent along {e.text!.replace(/[`*]/g, "")}
          </p>
        ))}
        {index?.indexes.map((x) => (
          <Row key={x.index_type} name={INDEX[x.index_type]} off={x.state === "missing"}>
            {x.state === "missing" && x.index_type !== "vector" && data[repo]?.notes?.worktree?.state === "updating" ? "being built" : STATE[x.state]}
          </Row>
        ))}
        {!given.length && !index && <p className="ss-none">Nothing was sent along.</p>}
      </Part>
      <Part title="Memory and instructions">
        {s?.instructions.map((i) =>
          i.path ? (
            <button
              key={i.name}
              type="button"
              className="ss-row ss-link"
              onClick={() => go({ kind: "files", repo, page: "", file: i.path, checkout: task.worktree ? checkout : undefined })}
            >
              <span className="ss-name mono">{i.name}</span>
              <span className="ss-what">project</span>
            </button>
          ) : (
            <Row key={i.name} name={<span className="mono">{i.name}</span>}>
              yours
            </Row>
          ),
        )}
        {s?.memory.map((m) => (
          <Row key={m.path} name="Saved memories" title={[m.path, ...m.notes].join("\n")} off={!m.notes.length}>
            {m.notes.length ? `${m.notes.length} ${m.notes.length === 1 ? "file" : "files"}` : "none yet"}
          </Row>
        ))}
        {!s?.instructions.length && !s?.memory.length && <p className="ss-none">No instruction file or saved memory.</p>}
      </Part>
      <Part title="Connected tools (MCP)">
        {servers.filter((m) => !fromAccount(m) || m.calls > 0 || allServers).map((m) => (
          <Row
            key={m.name}
            name={
              <>
                <Plug aria-hidden="true" />
                {m.name.replace(/^claude\.ai /, "")}
              </>
            }
            title={fromAccount(m) ? "A connector of your claude.ai account" : "Set up in Claude Code on this machine or in the project"}
            off={m.status === "failed" || m.status === "disabled"}
          >
            {[SERVER[m.status] ?? "", m.calls ? times(m.calls) : SERVER[m.status] ? "" : "not used"].filter(Boolean).join(" · ")}
          </Row>
        ))}
        {!allServers && accounts.length > 0 && (
          <button
            type="button"
            className="ss-row ss-link"
            onClick={() => setAllServers(true)}
            title="Tools you connected on claude.ai. The agent can call them; none of these was."
          >
            <span className="ss-name">
              {accounts.length} {accounts.length === 1 ? "connector" : "connectors"} from your claude.ai account
            </span>
            <span className="ss-what">not used</span>
          </button>
        )}
        {!s?.mcp.length && <p className="ss-none">None.</p>}
      </Part>
      <Part title="Skills" note={s?.skills.length ? `${s.skills.length} available` : undefined}>
        {used.map(([name, n]) => (
          <Row key={name} name={name}>
            {n === 1 ? "used once" : `used ${n} times`}
          </Row>
        ))}
        {!used.length && <p className="ss-none">None used.</p>}
        {allSkills ? (
          <p className="ss-none ss-all">{idle.join(", ")}</p>
        ) : (
          idle.length > 0 && (
            <button type="button" className="ss-row ss-link" onClick={() => setAllSkills(true)}>
              <span className="ss-name">Show the others</span>
            </button>
          )
        )}
      </Part>
      {tools.length > 0 && (
        <Part title="Tools used">
          <p className="ss-none">{tools.map(([name, n]) => `${name} ${n}`).join(" · ")}</p>
        </Part>
      )}
    </div>
  );
}

/** Where a task runs and how full its agent's context is, at the foot of its
 *  conversation; it opens all the session works with. */
export function SessionBar({ repo, task, where, events, session }: { repo: string; task: Task; where: TaskEnv | null; events: TaskEvent[]; session: Session | null }) {
  const { repos } = useStore();
  const alias = where?.host ?? repos.find((r) => r.path === repo)?.alias ?? null;
  // The forward to its service dropped, and the app is opening it again.
  const lost = repos.some((r) => r.path === repo && r.alias === alias && r.status === "ready" && !!r.error);
  const part = session?.context && session.window ? session.context / session.window : null;
  const percent = part === null ? "" : part < 0.01 ? "<1%" : `${Math.round(part * 100)}%`;
  return (
    <Popover>
      <PopoverTrigger asChild>
        <button type="button" className="ss-open" title="Where it runs, its context, memory, MCP servers and skills">
          {alias ? <Server aria-hidden="true" /> : <Laptop aria-hidden="true" />}
          {/* This Mac is the usual place: a narrow bar shows its mark alone. */}
          <span className="ss-machine" data-default={alias ? undefined : ""}>
            {alias ? (lost ? `${alias} · reconnecting…` : `${alias} (SSH)`) : "This Mac"}
          </span>
          {part !== null && (
            <span className="ss-context" aria-label={`${percent} of its context used`}>
              <Ring part={part} />
              {percent}
            </span>
          )}
        </button>
      </PopoverTrigger>
      <PopoverContent side="top" align="end" className="ss-pop">
        <Panel repo={repo} task={task} where={where} session={session} events={events} />
      </PopoverContent>
    </Popover>
  );
}
