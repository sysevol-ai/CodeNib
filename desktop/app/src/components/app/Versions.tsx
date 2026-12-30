// The versions tried, a row each: the time it saves as a bar from the code
// before, toward the least the chip allows. One chip at a time, since what is
// quick on one may be slow on another.

import { useState } from "react";
import type { Need } from "@/lib/model";
import { isSame, ms, percent, type Chip, type Move, type Result, type Trials } from "@/lib/trials";
import { cn } from "@/lib/utils";
import { StatusMark } from "./StatusMark";

const MARK: Partial<Record<Result["state"], Need>> = { wrong: "failed", measuring: "working" };

/** Words with the names of the code in them, `like this`, in the code's font. */
export function Named({ text }: { text: string }) {
  return text.split("`").map((part, i) => (i % 2 ? <code key={i}>{part}</code> : part));
}

/** What another chip says of a version, where it says the opposite. */
function elsewhere(trials: Trials, chip: Chip, on: Record<string, Result>): string {
  const here = on[chip.id]?.saved;
  const other = here !== undefined && trials.chips.find((c) => (on[c.id]?.saved ?? 0) * here < 0);
  if (!other) return "";
  const there = on[other.id].saved!;
  return `${there > 0 ? "saves" : "costs"} ${percent(there)} on the ${other.name}`;
}

/** A share of the time with its sign, as a range needs it. */
const signed = (share: number) => `${share < 0 ? "−" : ""}${percent(share)}`;

/** From where to where the lane runs, with room at its end for words. */
function span(trials: Trials, chip: Chip): [number, number] {
  const all = trials.versions.flatMap((v) => [v.on[chip.id]?.saved ?? 0, ...(v.on[chip.id]?.range ?? [])]);
  const most = Math.max(0.05, ...all, chip.limit && chip.before ? 1 - chip.limit.ms / chip.before : 0);
  const words = trials.versions.some((v) => (v.on[chip.id]?.saved ?? 0) > 0 && elsewhere(trials, chip, v.on));
  return [Math.min(0, ...all) * 1.04, most * (words ? 2 : 1.04)];
}

export function Versions({ trials, picked, onPick }: { trials: Trials; picked?: string; onPick: (version: string) => void }) {
  const [on, setOn] = useState(trials.chips[0]?.id);
  const chip = trials.chips.find((c) => c.id === on) ?? trials.chips[0];
  if (!chip) return null;
  const [lo, hi] = span(trials, chip);
  const some = trials.versions.some((v) => v.on[chip.id]);
  /** How far along the lane a share of time saved is, in percent. */
  const x = (saved: number) => ((saved - lo) / (hi - lo)) * 100;
  const before = chip.before;
  const limit = chip.limit && before ? 1 - chip.limit.ms / before : undefined;
  const told = chip.told;
  // One kernel at several sizes: the size alone tells them apart.
  const one = trials.chips.every((c) => c.told && c.told.kernel === told?.kernel && c.told.device === told.device);
  return (
    <section className="vs" aria-label="The versions tried">
      <header className={cn("vs-head", told && "is-told")}>
        <h3>
          Time saved
          {told && (
            <>
              {" in "}
              <code>{told.kernel}</code> on {told.device}
            </>
          )}
        </h3>
        {trials.chips.length > 1 && (
          <span className="seg" role="radiogroup" aria-label="On which chip">
            {trials.chips.map((c) => (
              <button key={c.id} type="button" role="radio" aria-checked={c === chip} className={cn("seg-option", c === chip && "is-on")} onClick={() => setOn(c.id)}>
                {one ? c.told!.size : c.name}
              </button>
            ))}
          </span>
        )}
        <span className="vs-lane vs-axis">
          {before !== undefined && (
            <span style={{ left: `${x(0)}%` }} title={`Before${chip.input ? `, on ${chip.input}` : ""}`}>
              {ms(before)}
            </span>
          )}
          {!some && <span className="vs-says">Not measured on the {chip.name} yet</span>}
          {chip.limit && limit !== undefined && (
            <span className="is-limit" style={{ left: `${x(limit)}%` }} title={chip.limit.why}>
              {chip.limit.name} {ms(chip.limit.ms)}
            </span>
          )}
        </span>
      </header>
      <div className="vs-rows">
        <div className="vs-lines" aria-hidden="true">
          <span className="vs-lane">
            {before !== undefined && <i style={{ left: `${x(0)}%` }} />}
            {limit !== undefined && <i className="is-limit" style={{ left: `${x(limit)}%` }} />}
          </span>
        </div>
        {trials.versions.map((v, i) => {
          const r: Result = v.on[chip.id] ?? { state: "none" };
          const saved = r.saved ?? 0;
          const says =
            r.state === "wrong" || r.state === "none"
              ? (r.note ?? (some ? "Not measured" : ""))
              : r.state === "timed"
                ? elsewhere(trials, chip, v.on)
                : "";
          // Its time stands in the bar where the range leaves it room.
          const clear = r.range ? Math.min(Math.abs(r.range[0]), Math.abs(r.range[1]), Math.abs(saved)) : Math.abs(saved);
          const mark = MARK[r.state] ?? (v.id === trials.now ? "done" : undefined);
          return (
            <button key={v.id} type="button" className="vs-row" data-state={r.state} aria-pressed={picked === v.id} title={v.why.replace(/`/g, "")} onClick={() => onPick(v.id)}>
              {mark ? <StatusMark status={mark} /> : <i className="vs-idle" />}
              <span className="vs-num">{i + 1}</span>
              <span className="vs-title">
                <Named text={v.title} />
              </span>
              <span className="vs-saved" title={r.turns ? "Turns taken against the code before" : (r.note ?? (isSame(r) ? "No difference these runs can tell" : undefined))}>
                {r.turns ? `${r.turns[0]} of ${r.turns[1]}` : isSame(r) ? "Same" : r.saved !== undefined && signed(saved)}
              </span>
              <span className="vs-lane">
                {r.saved !== undefined && (
                  <span className={cn("vs-bar", saved < 0 && "is-slower")} style={{ left: `${x(Math.min(0, saved))}%`, width: `${x(Math.abs(saved)) - x(0)}%` }}>
                    {before !== undefined && r.state === "timed" && clear / (hi - lo) > 0.16 && ms(before * (1 - saved))}
                  </span>
                )}
                {r.range && r.range[1] - r.range[0] > (hi - lo) * 0.03 && (
                  <i className="vs-range" style={{ left: `${x(r.range[0])}%`, width: `${x(r.range[1]) - x(r.range[0])}%` }} title={`Between ${signed(r.range[0])} and ${signed(r.range[1])}`} />
                )}
                {says && (
                  <span className="vs-says" style={{ left: `${Math.max(x(0), r.range ? x(r.range[1]) : 0, x(saved))}%` }}>
                    {says}
                  </span>
                )}
              </span>
            </button>
          );
        })}
      </div>
    </section>
  );
}

/** Over the lines of a diff: where the marks beside them end. */
export function DataPathHead({ stops, again }: { stops: string[]; again?: boolean }) {
  return (
    <span className="diff-row dp-head" aria-hidden="true">
      <span className="dp">
        {again && <span className="dp-again">first at</span>}
        {stops.map((s, i) => (
          <span key={s} style={{ "--to": i + 1 } as React.CSSProperties}>
            {s}
          </span>
        ))}
      </span>
    </span>
  );
}

/** Beside a line of code: how far from the unit that computes its data goes,
 *  hollow where only the chip's counters could tell. What it reads a second
 *  time names the line that had it. */
export function DataPath({ moves, stops }: { moves: Move[]; stops: string[] }) {
  return (
    <span className="dp" data-moves={moves.length || undefined}>
      {stops.map((s, i) => (
        <i key={s} className="dp-stop" style={{ "--to": i + 1 } as React.CSSProperties} />
      ))}
      {moves.map((m, i) => {
        const sure = m.sure ?? m.to;
        const said = m.said ?? `${m.what} ${m.way === "out" ? "to" : "from"} ${stops[sure - 1]}${sure < m.to ? `, or as far as ${stops[m.to - 1]}: the chip's counters would tell` : ""}`;
        return (
          <i
            key={i}
            className={cn("dp-move", m.lost ? "is-lost" : m.way === "out" ? "is-out" : "is-in", m.to === 1 && "is-near")}
            style={{ "--sure": sure, "--to": m.to } as React.CSSProperties}
            role="img"
            aria-label={said}
            title={said}
          >
            {sure < m.to && <i className="dp-maybe" />}
          </i>
        );
      })}
      {moves.map((m) => m.again && (
        <span key="again" className={cn("dp-again", m.again.new && "is-new")} title={m.said}>
          {m.again.at}
        </span>
      ))}
    </span>
  );
}
