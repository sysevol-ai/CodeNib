import type { WriterId } from "@/lib/backend";
import { MODELS, setTaskModel, useTaskModel } from "@/lib/taskModel";

/** Which model the agent runs the task on, beside the agent's name. */
export function ModelPick({ agent }: { agent: WriterId }) {
  const model = useTaskModel(agent);
  const options = MODELS[agent] ?? [];
  if (options.length < 2) return null;
  return (
    <select
      className="model-pick"
      aria-label="Model"
      title="The model the agent runs this on"
      value={model}
      onChange={(e) => setTaskModel(agent, e.target.value)}
    >
      {options.map((m) => (
        <option key={m.id} value={m.id}>
          {m.label}
        </option>
      ))}
    </select>
  );
}
