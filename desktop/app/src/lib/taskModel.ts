import { useSyncExternalStore } from "react";
import type { WriterId } from "./backend";

/** The models a task can run on, per agent, as each agent's `--model` takes
 *  them; "" leaves the choice to the agent (its own default or setting). */
export const MODELS: Record<WriterId, { id: string; label: string }[]> = {
  "claude-code": [
    { id: "", label: "Default model" },
    { id: "opus", label: "Opus" },
    { id: "sonnet", label: "Sonnet" },
    { id: "haiku", label: "Haiku" },
  ],
  codex: [{ id: "", label: "Default model" }],
};

const KEY = "codenib.task-model:";
const listeners = new Set<() => void>();

function subscribe(l: () => void) {
  listeners.add(l);
  return () => listeners.delete(l);
}

/** The model chosen last for an agent, kept on this Mac. */
export function taskModel(agent: WriterId | string): string {
  try {
    const id = localStorage.getItem(KEY + agent) ?? "";
    return (MODELS[agent as WriterId] ?? []).some((m) => m.id === id) ? id : "";
  } catch {
    return "";
  }
}

export function setTaskModel(agent: WriterId, model: string) {
  try {
    localStorage.setItem(KEY + agent, model);
  } catch {
    // The choice holds for this send only.
  }
  for (const l of listeners) l();
}

export function useTaskModel(agent: WriterId): string {
  return useSyncExternalStore(subscribe, () => taskModel(agent));
}

/** How hard each agent can be asked to think, as its `--effort` (Claude
 *  Code) or `model_reasoning_effort` (Codex) takes it; "" for its default. */
export const EFFORTS: Record<WriterId, { id: string; label: string }[]> = {
  "claude-code": [
    { id: "", label: "Default effort" },
    { id: "low", label: "Low effort" },
    { id: "medium", label: "Medium effort" },
    { id: "high", label: "High effort" },
    { id: "xhigh", label: "Extra high effort" },
    { id: "max", label: "Max effort" },
  ],
  codex: [
    { id: "", label: "Default effort" },
    { id: "low", label: "Low effort" },
    { id: "medium", label: "Medium effort" },
    { id: "high", label: "High effort" },
  ],
};

const EFFORT_KEY = "codenib.task-effort:";

/** The effort chosen last for an agent, kept on this Mac. */
export function taskEffort(agent: WriterId | string): string {
  try {
    const id = localStorage.getItem(EFFORT_KEY + agent) ?? "";
    return (EFFORTS[agent as WriterId] ?? []).some((m) => m.id === id) ? id : "";
  } catch {
    return "";
  }
}

export function setTaskEffort(agent: WriterId, effort: string) {
  try {
    localStorage.setItem(EFFORT_KEY + agent, effort);
  } catch {
    // The choice holds for this send only.
  }
  for (const l of listeners) l();
}

export function useTaskEffort(agent: WriterId): string {
  return useSyncExternalStore(subscribe, () => taskEffort(agent));
}

/** "Opus · high effort", for a task that names either. */
export function modelLabel(model?: string, effort?: string): string {
  const parts = [];
  if (model) parts.push(model[0].toUpperCase() + model.slice(1));
  if (effort) parts.push(`${effort === "xhigh" ? "extra high" : effort} effort`);
  return parts.join(" · ");
}

export type TaskMode = "" | "plan";

/** How a change is worked on: editing at once, or with a plan to agree first. */
export const MODES: { id: TaskMode; label: string }[] = [
  { id: "", label: "Edit at once" },
  { id: "plan", label: "Plan first" },
];

const MODE_KEY = "codenib.task-mode";

/** The way changes started last, kept on this Mac. */
export function taskMode(): TaskMode {
  try {
    const id = localStorage.getItem(MODE_KEY) ?? "";
    return MODES.find((m) => m.id === id)?.id ?? "";
  } catch {
    return "";
  }
}

export function setTaskMode(mode: string) {
  try {
    localStorage.setItem(MODE_KEY, mode);
  } catch {
    // The choice holds for this send only.
  }
  for (const l of listeners) l();
}

export function useTaskMode(): TaskMode {
  return useSyncExternalStore(subscribe, taskMode);
}

const LEAD_KEY = "codenib.task-lead";

/** Whether an agent can hand parts of its work to others; only Claude Code
 *  so far. */
export function canLead(agent: WriterId | string): boolean {
  return agent === "claude-code";
}

/** Whether changes are sent with Orchestrator on, kept on this Mac. */
export function taskLead(agent: WriterId | string): boolean {
  try {
    return canLead(agent) && localStorage.getItem(LEAD_KEY) === "on";
  } catch {
    return false;
  }
}

export function setTaskLead(on: boolean) {
  try {
    localStorage.setItem(LEAD_KEY, on ? "on" : "");
  } catch {
    // The choice holds for this send only.
  }
  for (const l of listeners) l();
}

export function useTaskLead(agent: WriterId): boolean {
  return useSyncExternalStore(subscribe, () => taskLead(agent));
}
