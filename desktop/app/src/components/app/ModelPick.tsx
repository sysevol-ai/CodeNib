import type { WriterId } from "@/lib/backend";
import { EFFORTS, MODELS, setTaskEffort, setTaskModel, useTaskEffort, useTaskModel } from "@/lib/taskModel";

/** Which model the agent runs the task on, and how hard it thinks, beside
 *  the agent's name. */
export function ModelPick({ agent }: { agent: WriterId }) {
  const model = useTaskModel(agent);
  const effort = useTaskEffort(agent);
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
    </span>
  );
}
