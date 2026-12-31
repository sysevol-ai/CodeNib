import { useSyncExternalStore } from "react";
import type { WriterId } from "./backend";

/** The models to choose from until the agent has listed its own (see
 *  `useOffers`), as its `--model` takes them; "" leaves the choice to it. */
export const MODELS: Record<WriterId, { id: string; label: string }[]> = {
  "claude-code": [
    { id: "", label: "Default" },
    { id: "opus", label: "Opus" },
    { id: "sonnet", label: "Sonnet" },
    { id: "haiku", label: "Haiku" },
  ],
  codex: [{ id: "", label: "Default" }],
  antigravity: [{ id: "", label: "Default" }],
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
    return localStorage.getItem(KEY + agent) ?? "";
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
 *  Code), `model_reasoning_effort` (Codex) or thinking level (Antigravity)
 *  takes it; "" for its default. */
export const EFFORTS: Record<WriterId, string[]> = {
  "claude-code": ["", "low", "medium", "high", "xhigh", "max"],
  codex: ["", "low", "medium", "high", "xhigh", "max", "ultra", "persistent"],
  antigravity: ["", "none", "low", "medium", "high", "xhigh", "max"],
};

/** What to offer until the agent has said what its models take. */
export const COMMON_EFFORTS: Record<WriterId, string[]> = {
  "claude-code": EFFORTS["claude-code"],
  codex: ["", "low", "medium", "high"],
  antigravity: ["", "low", "medium", "high"],
};

export const effortLabel = (effort: string) =>
  effort === "" ? "Default" : effort === "xhigh" ? "Extra high" : effort[0].toUpperCase() + effort.slice(1);

const EFFORT_KEY = "codenib.task-effort:";

/** The effort chosen last for an agent, kept on this Mac. */
export function taskEffort(agent: WriterId | string): string {
  try {
    const id = localStorage.getItem(EFFORT_KEY + agent) ?? "";
    return (EFFORTS[agent as WriterId] ?? []).includes(id) ? id : "";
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

/** What a change's agent may do without asking, as Claude Code's own modes. */
export type TaskMode = "" | "plan" | "manual" | "acceptEdits" | "auto" | "bypassPermissions";

export const MODES: { id: TaskMode; label: string; says: string }[] = [
  { id: "manual", label: "Manual", says: "Asks before each edit and command" },
  { id: "acceptEdits", label: "Accept edits", says: "Edits files freely; asks before commands" },
  { id: "plan", label: "Plan", says: "Writes a plan first, and starts once you agree" },
  { id: "auto", label: "Auto", says: "Works on its own; risky steps are held back" },
  { id: "bypassPermissions", label: "Bypass permissions", says: "Never asks and is never held back" },
];
const CODEX_MODES: typeof MODES = [
  { id: "", label: "Auto", says: "Works on its own, inside its sandbox" },
  { id: "plan", label: "Plan", says: "Writes a plan first, and starts once you agree" },
];

/** Antigravity asks as Claude Code does; left alone, its sandbox decides. */
const ANTIGRAVITY_MODES: typeof MODES = [
  ...MODES.filter((m) => m.id === "manual" || m.id === "acceptEdits"),
  ...CODEX_MODES.filter((m) => m.id === "plan"),
  { id: "", label: "Auto", says: "Works on its own; on a Mac, inside a sandbox" },
];

export const modesOf = (agent: WriterId | string) =>
  agent === "codex" ? CODEX_MODES : agent === "antigravity" ? ANTIGRAVITY_MODES : MODES;

/** The mode to show as chosen: left alone, Claude Code works on its own. */
export const modeOf = (agent: WriterId | string, mode: string) => {
  const modes = modesOf(agent);
  return modes.find((m) => m.id === mode) ?? modes.find((m) => m.label === "Auto")!;
};

const MODE_KEY = "codenib.task-mode";

/** The mode changes started in last, kept on this Mac. */
export function taskMode(agent: WriterId | string): TaskMode {
  try {
    const mode = localStorage.getItem(MODE_KEY) ?? "";
    // "" and not "auto": a service may be set to another default.
    return mode !== "auto" && modesOf(agent).some((m) => m.id === mode) ? (mode as TaskMode) : "";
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

export function useTaskMode(agent: WriterId): TaskMode {
  return useSyncExternalStore(subscribe, () => taskMode(agent));
}
