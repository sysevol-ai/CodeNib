import { Pencil, Trash2 } from "lucide-react";
import { useState } from "react";
import { IconButton } from "./IconButton";

/** What `/goal` set for a task, as Claude Code checks it. */
export interface Goal {
  text: string;
  met: boolean;
  checks: number;
  /** What its last check said. */
  said: string;
}

/** The goal a task works towards, first in the panel beside it: it is what
 *  the agent is held to, long after the words scrolled away. */
export function GoalPart({ goal, running, busy, onEdit, onClear }: { goal: Goal; running: boolean; busy: boolean; onEdit: () => void; onClear: () => void }) {
  const [whole, setWhole] = useState(false);
  const checked = goal.checks ? `${goal.checks} ${goal.checks === 1 ? "check" : "checks"}` : "";
  const long = goal.text.length + goal.said.length > 150;
  return (
    <section className="tv-files tv-goal" data-whole={whole ? "yes" : "no"} data-met={goal.met ? "yes" : "no"}>
      <h3>
        {goal.met ? "Goal reached" : "Goal"}
        <span className="tv-goal-tools">
          <IconButton label="Edit the goal" onClick={onEdit}>
            <Pencil />
          </IconButton>
          {!goal.met && (
            <IconButton label={running ? "Stop the agent and clear the goal" : "Clear the goal"} disabled={busy} onClick={onClear}>
              <Trash2 />
            </IconButton>
          )}
        </span>
      </h3>
      <p className="tv-goal-text">{goal.text}</p>
      <p className="tv-goal-said">
        {checked || (running ? "Checked each time the agent stops" : "Not checked yet")}
        {goal.said && ` · ${goal.met ? "" : "last: "}${goal.said}`}
      </p>
      {long && (
        <button type="button" className="sb-link" onClick={() => setWhole((w) => !w)}>
          {whole ? "Show less" : "Show more"}
        </button>
      )}
    </section>
  );
}
