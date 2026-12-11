import type { WriterId } from "@/lib/backend";
import {
  EFFORTS,
  MODELS,
  MODES,
  setTaskEffort,
  setTaskMode,
  setTaskModel,
  useTaskEffort,
  useTaskMode,
  useTaskModel,
} from "@/lib/taskModel";

/** Which model the agent runs the task on, how hard it thinks and, for a
 *  change, whether it plans first: beside the agent's name. */
export function ModelPick({ agent, change = false }: { agent: WriterId; change?: boolean }) {
  const model = useTaskModel(agent);
  const effort = useTaskEffort(agent);
  const mode = useTaskMode();
  const models = MODELS[agent] ?? [];
  const efforts = EFFORTS[agent] ?? [];
  return (
    <span className="model-picks">
      {models.length > 1 && (
        <select
          className="model-pick"
          aria-label="Model"
          title="The model the agent runs this on"
          value={model}
          onChange={(e) => setTaskModel(agent, e.target.value)}
        >
          {models.map((m) => (
            <option key={m.id} value={m.id}>
              {m.label}
            </option>
          ))}
        </select>
      )}
      {efforts.length > 1 && (
        <select
          className="model-pick"
          aria-label="Effort"
          title="How hard the agent thinks: more effort is slower and costs more"
          value={effort}
          onChange={(e) => setTaskEffort(agent, e.target.value)}
        >
          {efforts.map((m) => (
            <option key={m.id} value={m.id}>
              {m.label}
            </option>
          ))}
        </select>
      )}
      {change && (
        <select
          className="model-pick"
          aria-label="How it starts"
          title="Plan first: the agent reads and writes a plan; it changes code once you tell it to go ahead"
          value={mode}
          onChange={(e) => setTaskMode(e.target.value)}
        >
          {MODES.map((m) => (
            <option key={m.id} value={m.id}>
              {m.label}
            </option>
          ))}
        </select>
      )}
    </span>
  );
}
