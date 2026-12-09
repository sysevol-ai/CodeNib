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
