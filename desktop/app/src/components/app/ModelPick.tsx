import { Brain, Check, ChevronDown, ChevronRight, ShieldAlert, ShieldCheck, Sparkle } from "lucide-react";
import { useState, type ReactNode } from "react";
import { toast } from "sonner";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { useOffers, type AgentModel } from "@/lib/agentOffers";
import { AGENT_IDS, message, type WriterId } from "@/lib/backend";
import { agentName, type Task } from "@/lib/model";
import { repoPath, useStore } from "@/lib/store";
import { agentProblem } from "@/lib/agentProblem";
import { useAgentsAt } from "@/lib/machines";
import {
  COMMON_EFFORTS,
  EFFORTS,
  effortLabel,
  modeOf,
  MODELS,
  modesOf,
  setTaskEffort,
  setTaskMode,
  setTaskModel,
  useTaskEffort,
  useTaskMode,
  useTaskModel,
} from "@/lib/taskModel";
import { AgentLogo } from "./AgentLogo";

/** What an agent runs with, and how to change it. */
export interface Settings {
  agent: WriterId;
  model: string;
  effort: string;
  mode: string;
  /** Whether a mode means anything: it does for a change. */
  modes: boolean;
  set: (change: { model?: string; effort?: string; mode?: string }) => void;
  /** Have another agent go on with the thread, where it can. */
  setAgent?: (agent: WriterId) => void;
}

/** What the next new task runs with, kept on this Mac. */
export function useNextSettings(agent: WriterId, modes = true): Settings {
  return {
    agent,
    model: useTaskModel(agent),
    effort: useTaskEffort(agent),
    mode: useTaskMode(agent),
    modes,
    set: ({ model, effort, mode }) => {
      if (model !== undefined) setTaskModel(agent, model);
      if (effort !== undefined) setTaskEffort(agent, effort);
      if (mode !== undefined) setTaskMode(mode);
    },
  };
}

/** What a task's next turn runs with. */
export function useTaskSettings(repo: string, task: Task | undefined, fallback: Settings): Settings {
  const { repos, data, call, refreshNotes, setAccountsOpen } = useStore();
  const agents = useAgentsAt(repo);
  if (!task) return fallback;
  const rests = task.kind === "change" && task.status !== "running" && task.status !== "queued";
  const planning = task.mode === "plan" && !task.approved;
  const send = async (change: object) => {
    const path = repoPath(data[repo], `/tasks/${task.id}/settings`);
    if (!path) return;
    await call(repo, "POST", path, change);
    await refreshNotes(repo);
  };
  return {
    setAgent:
      rests && !planning
        ? (agent) => {
            const problem = agentProblem(agents, agent);
            if (problem) {
              setAccountsOpen(true);
              toast.error(problem);
              return;
            }
            void send({ agent }).catch((e) => toast.error(message(e)));
          }
        : undefined,
    agent: (task.agent ?? "claude-code") as WriterId,
    model: task.model ?? "",
    effort: task.effort ?? "",
    // A plan the person agreed to is over: its agent works as usual.
    mode: task.mode === "plan" && task.approved ? "" : (task.mode ?? ""),
    modes: task.kind === "change" && !repos.find((r) => r.path === repo)?.home,
    set: (change) => {
      const path = repoPath(data[repo], `/tasks/${task.id}/settings`);
      if (!path) return;
      void call(repo, "POST", path, change)
        .then(() => refreshNotes(repo))
        .then(() => {
          if (task.status === "running" && change.mode !== undefined) toast("From its next turn on");
        })
        .catch((e) => toast.error(message(e)));
    },
  };
}

/** The models to choose from: the agent's own list, once it has given it. */
export function modelsOf(agent: WriterId, listed: AgentModel[] | undefined): AgentModel[] {
  if (listed?.length) return listed;
  return (MODELS[agent] ?? []).map((m) => ({ ...m, description: "", efforts: [], older: false }));
}

export function modelName(agent: WriterId, id: string, listed?: AgentModel[]): string {
  const found = modelsOf(agent, listed).find((m) => m.id === id);
  if (found) return found.label.replace(/ \(recommended\)$/, "");
  return id ? id[0].toUpperCase() + id.slice(1) : "Default";
}

/** The efforts a model takes; a model that says none takes no effort. */
export function effortsOf(agent: WriterId, model: string, listed?: AgentModel[]): string[] {
  const all = EFFORTS[agent] ?? [];
  const found = listed?.find((m) => m.id === model);
  return found ? ["", ...all.filter((e) => e && found.efforts.includes(e))] : (COMMON_EFFORTS[agent] ?? []);
}

/** What choosing a model sets: an effort it does not take would stop the
 *  task, so that goes back to the default. */
export function withModel(s: Pick<Settings, "agent" | "effort">, id: string, listed?: AgentModel[]): { model: string; effort?: string } {
  return effortsOf(s.agent, id, listed).includes(s.effort) ? { model: id } : { model: id, effort: "" };
}

/** `shown`: the words on the button when the choice alone would not say what
 *  it is a choice of, as "Default" does not. `asCame`: nothing was chosen, so
 *  a narrow bar may show its mark alone. */
function Pick({ name, title, icon, label, shown, asCame, onOpen, children }: { name: string; title: string; icon: ReactNode; label: string; shown?: string; asCame?: boolean; onOpen?: () => void; children: ReactNode }) {
  return (
    <DropdownMenu onOpenChange={(open) => open && onOpen?.()}>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          className="wb-pick mp-pick"
          data-default={asCame ? "yes" : undefined}
          aria-label={`${name}: ${label}`}
          title={title}
        >
          {icon}
          <span className="wb-label">{shown ?? label}</span>
          <ChevronDown className="wb-chev" aria-hidden="true" />
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="wb-menu mp-menu" aria-label={name}>
        {children}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

function Choice({ on, icon, label, says, onPick }: { on: boolean; icon?: ReactNode; label: string; says?: string; onPick: () => void }) {
  return (
    <DropdownMenuItem onSelect={onPick} className="mp-item" data-chosen={on ? "yes" : undefined}>
      <Check className="wb-check" data-on={on ? "yes" : "no"} />
      {icon}
      <span className="mp-words">
        <span>{label}</span>
        {says && <span className="mp-says">{says}</span>}
      </span>
    </DropdownMenuItem>
  );
}

/** The model, how hard it thinks and what it may do unasked: one quiet
 *  button each, whose list says what each choice means. */
export function SettingPicks({ repo, settings, plain = false }: { repo: string; settings: Settings; plain?: boolean }) {
  const { agent, model, effort, mode, modes, set, setAgent } = settings;
  // Opening the list asks for the models again when they are from a while ago.
  const [looks, setLooks] = useState(0);
  const listed = useOffers(repo, agent, true, looks)?.models;
  const [older, setOlder] = useState(false);
  const models = modelsOf(agent, listed);
  const efforts = effortsOf(agent, model, listed);
  const now = modeOf(agent, mode);
  // In a thread's bar the choices are words in a row. The model and the
  // effort keep their icons there, hidden until the bar is narrow.
  const icon = (what: ReactNode) => (plain ? null : what);
  return (
    <span className="model-picks">
      {setAgent && (
        <Pick name="Agent" title="Who goes on with this thread" icon={<AgentLogo id={agent} />} label={agentName(agent)}>
          {AGENT_IDS.map((id) => (
            <Choice
              key={id}
              on={id === agent}
              icon={<AgentLogo id={id} />}
              label={agentName(id)}
              says={id === agent ? "Goes on in its own session" : "Takes over in the same files, and is told what it has not heard"}
              onPick={() => id !== agent && setAgent(id)}
            />
          ))}
        </Pick>
      )}
      {modes && (
        <Pick
          name="Mode"
          title={`${now.label}: ${now.says}`}
          icon={icon(now.id === "bypassPermissions" ? <ShieldAlert /> : <ShieldCheck />)}
          label={now.label}
        >
          {modesOf(agent).map((m) => (
            <Choice key={m.id} on={m === now} label={m.label} says={m.says} onPick={() => m !== now && set({ mode: m.id })} />
          ))}
        </Pick>
      )}
      {models.length > 1 && (
        <Pick
          name="Model"
          title="The model it runs on"
          icon={<Sparkle />}
          label={modelName(agent, model, listed)}
          shown={model ? undefined : "Default model"}
          asCame={!model}
          onOpen={() => setLooks((n) => n + 1)}
        >
          {models
            .filter((m) => !m.older || older || m.id === model)
            .map((m) => (
              <Choice key={m.id} on={m.id === model} label={m.label} says={m.description} onPick={() => m.id !== model && set(withModel(settings, m.id, listed))} />
            ))}
          {!older && models.some((m) => m.older && m.id !== model) && (
            <DropdownMenuItem
              className="mp-item mp-more"
              onSelect={(e) => {
                e.preventDefault();
                setOlder(true);
              }}
            >
              <ChevronRight className="wb-check" /> Earlier models
            </DropdownMenuItem>
          )}
        </Pick>
      )}
      {efforts.length > 1 && (
        <Pick
          name="Effort"
          title="How hard it thinks: more is slower and costs more"
          icon={<Brain />}
          label={effort ? effortLabel(effort) : "Effort"}
          shown={effort ? `${effortLabel(effort)} effort` : "Default effort"}
          asCame={!effort}
        >
          {efforts.map((e) => (
            <Choice key={e} on={e === effort} label={effortLabel(e)} onPick={() => e !== effort && set({ effort: e })} />
          ))}
        </Pick>
      )}
    </span>
  );
}

/** The same for the next new task. */
export function ModelPick({ repo, agent, change = false }: { repo: string; agent: WriterId; change?: boolean }) {
  return <SettingPicks repo={repo} settings={useNextSettings(agent, change)} />;
}
