import type { AgentStatus, WriterId } from "./backend";

/** Why the chosen agent cannot take a task now, or null when it can. */
export function agentProblem(agents: AgentStatus[] | null, id: WriterId): string | null {
  const agent = agents?.find((a) => a.id === id);
  if (!agents || !agent) return null;
  if (agent.host) return agent.installed && agent.signed_in ? null : `${agent.name} is not ${agent.installed ? "signed in" : "installed"} on ${agent.host}.`;
  if (!agent.installed) return `${agent.name} is not installed on this Mac. Open Accounts to install it.`;
  if (!agent.signed_in) return `${agent.name} is not signed in. Open Accounts to sign in.`;
  return null;
}
