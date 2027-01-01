// The way down: every version an agent tried of a kernel, in the order it tried
// them, each turn CodeNib timed as a dot, and the time its data needs to move
// at all, below which nothing goes. Under it, how much of that time each one
// waits for memory. It fills while the agent works.

import { X } from "lucide-react";
import { useMemo, type CSSProperties } from "react";
import { atItsLeast, baselineOf, BEFORE, calledOf, descent, ms, type Chip, type Step, type Trials } from "@/lib/trials";

const TALL = 148;
/** Room above the slowest and below the quickest, in px. */
const EDGE = 16;
/** Turns there are at most (codenib/tune/judge.py), so that a turn has a place. */
const TURNS = 18;
/** Two names at the edge need this much between them, in px. */
const LINE = 18;
/** Places there are at least: the first versions do not fill the sheet. */
const PLACES = 8;
/** What moving the data takes is a line in the chart up to this many times
 *  below the quickest version. Further down it would flatten all the rest. */
const NEAR = 12;
/** The slowest and the quickest shown are at least this many times apart, so
 *  that chance does not look like a fall. */
const APART = 1.5;

const part = (n: number) => `${Math.round(n * 100)}%`;
const times = (n: number) => `${n.toFixed(n < 9.95 ? 1 : 0)}×`;

/** What the instrument reads of one version: three numbers, whatever it is of. */
function readings(chip: Chip, steps: Step[], one: Step, trials: Trials): [string, string][] {
  const before = chip.before!;
  const r = trials.versions.find((v) => v.id === one.id)?.on[chip.id];
  const name = one.id === BEFORE ? baselineOf(chip) : `version ${calledOf(trials, one.id)}`;
  if (one.state === "wrong") return [["Wrong", `${name}, so it is not timed`], ["", ""], ["", ""]];
  if (one.state === "failed") return [["Not timed", r?.stage ? `${name} stopped at ${r.stage}` : name], ["", ""], ["", ""]];
  if (one.ms === undefined) return [["…", one.state === "measuring" ? `${name}: ${trials.source ? "being measured" : "checking its answer"}` : `${name} was not measured`], ["", ""], ["", ""]];
  const lead = [...steps].reverse().find((s) => s.led)?.id ?? BEFORE;
  const live = one.state === "measuring" && r?.turns;
  return [
    [ms(one.ms), one.id === lead && one.id !== BEFORE ? `${name}, the quickest so far` : name],
    one.id === BEFORE ? ["1×", "what every version is timed against"] : [times(before / one.ms), one.ms <= before ? `as quick as ${baselineOf(chip)}` : "of the speed there was"],
    live
      ? [`${live[0]} of ${live[1]}`, `turns taken, quicker in ${one.turns.filter((t) => t < before).length}`]
      : r?.timing
        ? [r.timing, "it is timed at this size too"]
        : chip.limit && atItsLeast(one.ms, chip.limit.ms)
        ? ["At the floor", "moving its data once takes as long"]
        : one.waits !== undefined
          ? [part(one.waits), "of it waits for memory"]
          : chip.limit && steps.every((s) => s.waits === undefined)
            ? [times(one.ms / chip.limit.ms), "what moving its data once takes"]
            : ["", ""],
  ];
}

export function Descent({
  trials,
  chip,
  picked,
  over,
  onOver,
  onPick,
  working,
}: {
  trials: Trials;
  chip: Chip;
  picked: string;
  /** The version pointed at, here or in the rows below. */
  over?: string;
  onOver: (version?: string) => void;
  onPick: (version: string) => void;
  /** The agent is at it: the place of its next version is kept. */
  working?: boolean;
}) {
  const steps = useMemo(() => descent(trials, chip), [trials, chip]);
  if (!steps.length) return null;
  const known = steps.flatMap((s) => (s.ms === undefined ? [] : [s.ms]));
  const quickest = Math.min(...known);
  const least = chip.limit?.ms;
  const near = least !== undefined && quickest / least <= NEAR;
  const top = Math.max(...known);
  const bottom = Math.min(near ? least : quickest, top / APART);
  // The name of what lies below the chart has a line of its own at its foot.
  const low = least !== undefined && !near ? EDGE + LINE : EDGE;
  const y = (n: number) => EDGE + Math.min(1.06, Math.max(-0.06, Math.log(top / n) / Math.log(top / bottom))) * (TALL - EDGE - low);
  const waiting = steps.some((s) => s.waits !== undefined);
  const live = steps.find((s) => s.state === "measuring");
  const shown = steps.find((s) => s.id === over) ?? live ?? steps.find((s) => s.id === picked) ?? steps[0];
  const next = working && !live && !trials.looking && !trials.versions.some((v) => v.on[chip.id]?.timing);
  const places = Math.max(PLACES, steps.length + (next ? 1 : 0));
  const every = Math.ceil(places / 16);
  const best = steps[steps.length - 1].best;
  // Names at the edge, from the top down, none over another.
  const names = [
    { key: "before", at: y(chip.before!), took: ms(chip.before!), what: chip.baseline ? chip.baseline.replace(/^the /, "") : "before", title: chip.baseline ? `What ${chip.baseline} takes` : "What the code took before" },
    ...(best < chip.before! ? [{ key: "best", at: y(best), took: ms(best), what: "best", title: "The quickest version so far" }] : []),
    ...(least ? [{ key: "least", at: near ? y(least) : TALL - EDGE, took: `${near ? "" : "↓ "}${ms(least)}`, what: "data alone", title: `${chip.limit!.why}: ${ms(least)}` }] : []),
  ].sort((a, b) => a.at - b.at);
  names.forEach((n, i) => (n.at = Math.max(n.at, i ? names[i - 1].at + LINE : 0)));
  return (
    <div className="vs-dial" onPointerLeave={() => onOver()}>
      <dl className="vs-read">
        {readings(chip, steps, shown, trials).map(([value, what], i) => (
          <div key={i} data-state={i ? undefined : shown.state} data-live={shown === live}>
            <dd>{value}</dd>
            <dt>{what}</dt>
          </div>
        ))}
      </dl>
      {/* The rows below say the same in words, and take the keyboard. */}
      <div className="vs-fall" data-waits={waiting} style={{ "--tall": `${TALL}px`, "--places": places } as CSSProperties} aria-hidden="true">
        {near && <i className="vs-floor" style={{ top: y(least) }} />}
        <div className="vs-cols">
          {steps.map((s, i) => {
            const was = steps[Math.max(0, i - 1)].best;
            return (
              <button
                key={s.id}
                type="button"
                tabIndex={-1}
                className="vs-col"
                data-state={s.state}
                data-verdict={s.verdict}
                data-led={s.led}
                data-on={s === shown}
                title={s.title.replace(/`/g, "")}
                onPointerEnter={() => onOver(s.id)}
                onClick={() => onPick(s.id)}
              >
                <i className="vs-best" style={{ top: y(s.best) }} />
                {s.led && <i className="vs-drop" style={{ top: y(was), height: y(s.best) - y(was) }} />}
                {s.turns.map((t, k) => (
                  <i key={k} className="vs-turn" data-won={t < chip.before!} style={{ top: y(t), left: `${8 + (k / (TURNS - 1)) * 84}%` }} />
                ))}
                {s.ms !== undefined && <i className="vs-mid" style={{ top: y(s.ms) }} />}
                {s.waits !== undefined && <i className="vs-waits" style={{ "--share": s.waits } as CSSProperties} />}
                {(s.state === "wrong" || s.state === "failed") && <X className="vs-not" style={{ top: y(s.best) }} />}
                <span>{i % every ? "" : s.id === BEFORE ? (chip.baseline ? "" : "before") : calledOf(trials, s.id)}</span>
              </button>
            );
          })}
          {Array.from({ length: places - steps.length }, (_, k) => (
            <span key={`free-${k}`} className="vs-col" title={next && !k ? "The agent is at its next version" : undefined}>
              <span>{next && !k && steps.length % every === 0 ? steps.length : ""}</span>
            </span>
          ))}
        </div>
        <div className="vs-names">
          {names.map((n) => (
            <span key={n.key} data-name={n.key} style={{ top: n.at }} title={n.title}>
              <span className="vs-at">{n.took}</span> {n.what}
            </span>
          ))}
          {waiting && (
            <span data-name="waits" title="The share of its time that a version waits for memory">
              {shown.waits !== undefined && <span className="vs-at">{part(shown.waits)}</span>} waiting
            </span>
          )}
        </div>
      </div>
    </div>
  );
}
