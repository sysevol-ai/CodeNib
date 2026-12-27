// What the agent itself lists: its slash commands and skills, and the models
// of the person's account. Asked for once per repository and agent.

import { useEffect, useState } from "react";
import type { WriterId } from "./backend";
import { repoPath, useStore } from "./store";

/** One of the agent's own commands or skills, as Claude Code or Codex lists it. */
export interface AgentCommand {
  name: string;
  /** What goes into the box: `/name` for Claude Code, `$name` for a Codex skill. */
  insert: string;
  kind: "command" | "skill";
  description: string;
  /** What it takes, as `<condition>`. */
  hint?: string;
  aliases?: string[];
  source?: string;
}

export interface AgentModel {
  /** What `--model` takes; "" for the agent's default. */
  id: string;
  label: string;
  description: string;
  efforts: string[];
  /** An earlier one, listed after the others. */
  older: boolean;
}

export interface Offers {
  commands: AgentCommand[];
  models: AgentModel[];
}

const NONE: Offers = { commands: [], models: [] };
const asked = new Map<string, Promise<Offers>>();
const known = new Map<string, Offers>();

/** The agent's offers for this repository; null while they are asked for. None
 *  in a folder without git, where no agent works yet. */
export function useOffers(repo: string, agent: WriterId, wanted = true): Offers | null {
  const { data, call, repos } = useStore();
  const gitless = !!repos.find((r) => r.path === repo)?.no_git;
  const path = gitless ? null : repoPath(data[repo], `/agent-commands?agent=${agent}`);
  const key = `${repo}\0${agent}`;
  const [found, setFound] = useState<{ key: string; offers: Offers } | null>(null);
  useEffect(() => {
    if (!wanted || !path || known.has(key)) return;
    let live = true;
    let ask = asked.get(key);
    if (!ask) {
      ask = call<Partial<Offers>>(repo, "GET", path)
        .then((r) => ({ commands: r.commands ?? [], models: r.models ?? [] }))
        .catch(() => NONE);
      asked.set(key, ask);
      // An empty answer (the agent was still starting) is asked again later.
      void ask.then((found) => (found.commands.length || found.models.length ? known.set(key, found) : asked.delete(key)));
    }
    void ask.then((offers) => live && setFound({ key, offers }));
    return () => {
      live = false;
    };
  }, [wanted, path, repo, key, call]);
  if (gitless) return NONE;
  return known.get(key) ?? (found?.key === key ? found.offers : null);
}
