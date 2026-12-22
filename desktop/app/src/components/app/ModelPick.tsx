import type { ReactNode } from "react";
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

/** A select as wide as the choice it shows. WebKit makes one as wide as its
 *  widest choice, so an unseen copy of the words sets the width. */
function Fit({ shows, children }: { shows?: string; children: ReactNode }) {
  return (
    <span className="pick-fit">
      <span className="model-pick" aria-hidden="true">
        {shows}
      </span>
      {children}
    </span>
  );
}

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
        <Fit shows={models.find((m) => m.id === model)?.label ?? models[0]?.label}>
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
        </Fit>
      )}
      {efforts.length > 1 && (
        <Fit shows={efforts.find((m) => m.id === effort)?.label ?? efforts[0]?.label}>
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
        </Fit>
      )}
      {change && (
        <Fit shows={MODES.find((m) => m.id === mode)?.label ?? MODES[0]?.label}>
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
        </Fit>
      )}
    </span>
  );
}
