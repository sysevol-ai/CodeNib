import { useSyncExternalStore } from "react";
import { agentProblem } from "./agentProblem";
import { AGENT_IDS, type AgentStatus, type WriterId } from "./backend";
import type { Maker } from "./model";
import { worksAlone } from "./takes";
import { taskEffort, taskMode, taskModel } from "./taskModel";

/** Who reads the versions of a card against each other, as the person set it
 *  for every new card. */
export interface CompareBy {
  /** Whether that is done by itself, once the versions are done. */
  on: boolean;
  /** "" for one that made none of them, where there is one. */
  agent: WriterId | "";
  model: string;
  effort: string;
}

const KEY = "codenib.compare-by";
const USUAL: CompareBy = { on: true, agent: "", model: "", effort: "" };
const listeners = new Set<() => void>();
let kept: { text: string | null; value: CompareBy } | null = null;

export function compareBy(): CompareBy {
  let text: string | null = null;
  try {
    text = localStorage.getItem(KEY);
    if (!kept || kept.text !== text) {
      const { on, agent, model, effort } = { ...USUAL, ...(JSON.parse(text ?? "{}") as Partial<CompareBy>) };
      const known = agent && AGENT_IDS.includes(agent);
      kept = { text, value: { on: on !== false, agent: known ? agent : "", model: known ? model : "", effort: known ? effort : "" } };
    }
  } catch {
    return kept?.value ?? USUAL;
  }
  return kept.value;
}

export function setCompareBy(change: Partial<CompareBy>) {
  const value = { ...compareBy(), ...change };
  const text = JSON.stringify(value);
  try {
    localStorage.setItem(KEY, text);
  } catch {
    // It holds until the app is closed.
  }
  kept = { text, value };
  for (const l of listeners) l();
}

export function useCompareBy(): CompareBy {
  return useSyncExternalStore((l) => {
    listeners.add(l);
    return () => listeners.delete(l);
  }, compareBy);
}

/** An agent as it compares: with what was set for that, else with what the
 *  person last chose for it, and never in a mode that stops to ask. */
export function comparing(agent: WriterId, by: CompareBy = compareBy()): Maker {
  const mode = taskMode(agent);
  const own = by.agent === agent;
  return {
    agent,
    model: own ? by.model : taskModel(agent),
    effort: own ? by.effort : taskEffort(agent),
    mode: worksAlone(mode) ? mode : agent === "claude-code" ? "auto" : "",
  };
}

/** Who can compare what *made* made, the one to take first: the one that was
 *  set, then those that made none of it and have nothing of theirs to favour. */
export function comparers(made: string[], agents: AgentStatus[] | null, by: CompareBy = compareBy()): WriterId[] {
  // Not known yet who is signed in: one that made a version can work.
  const able = AGENT_IDS.filter((id) => (agents ? !agentProblem(agents, id) : id === by.agent || made.includes(id)));
  const rank = (id: WriterId) => (id === by.agent ? 0 : made.includes(id) ? 2 : 1);
  return [...able].sort((a, b) => rank(a) - rank(b));
}
