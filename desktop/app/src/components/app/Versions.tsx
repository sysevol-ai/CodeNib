// A kernel being made faster, on one sheet: how long it takes and why, the
// versions tried, a bar each on one scale of time, and the lines the time
// goes to in the one picked. One chip at a time, since what is quick on one
// may be slow on another.

import { CornerDownLeft } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import type { Need } from "@/lib/model";
import type { Move } from "@/lib/dataPath";
import { atItsLeast, atOtherSizes, baselineOf, BEFORE, calledOf, measuredBy, ms, percent, slowerAt, versionNamed, type Chip, type Held, type Result, type Seen, type Trials } from "@/lib/trials";
import { cn } from "@/lib/utils";
import { IconButton } from "./IconButton";
import { CodeLine } from "./CodeLines";
import { Descent } from "./Descent";
import { StatusMark } from "./StatusMark";

const MARK: Partial<Record<Result["state"], Need>> = { wrong: "failed", failed: "failed", measuring: "working" };

/** Words with the names of the code in them, `like this`, in the code's font. */
export function Named({ text }: { text: string }) {
  return text.split("`").map((part, i) => (i % 2 ? <code key={i}>{part}</code> : part));
}

/** What another chip says of a version, where it says the opposite. */
function elsewhere(trials: Trials, chip: Chip, on: Record<string, Result>): string {
  const here = on[chip.id]?.saved;
  const other = here !== undefined && trials.chips.find((c) => (on[c.id]?.saved ?? 0) * here < 0);
  if (!other) return "";
  const there = on[other.id]!.saved!;
  return `It ${there > 0 ? "saves" : "costs"} ${percent(there)} on the ${other.name}.`;
}

/** Time as a length: what it computes, then what it waits for memory. */
function Bar({ took, seen, x }: { took: number; seen?: Seen; x: (ms: number) => number }) {
  const [computing, waiting] = seen?.split ?? [took, 0];
  const all = computing + waiting || 1;
  return (
    <span className="vs-bar" style={{ width: `${x(took)}%` }}>
      <i style={{ flexGrow: computing / all }} title={seen?.split && `Computing and reading what is close by, ${ms((took * computing) / all)}`} />
      {waiting / all > 0.005 && <i className="is-waiting" style={{ flexGrow: waiting / all }} title={`Waiting for memory, ${ms((took * waiting) / all)}`} />}
    </span>
  );
}

/** Words of an agent or of a service, as a sentence that another may follow. */
const sentence = (words = "") => (/[\p{L}\p{N})`%]$/u.test(words) ? `${words}.` : words);

/** What was found of a version, in words. */
function said(trials: Trials, chip: Chip, id: string): string[] {
  const was = trials.before?.[chip.id]?.split;
  if (id === BEFORE) {
    // Nothing is timed yet: who measures is all there is to say.
    if (chip.before === undefined) return measuredBy(trials, chip);
    const share = was && was[1] / (was[0] + was[1]);
    return [
      share === undefined
        ? ""
        : share > 0.5
          ? `It waits for memory ${percent(share)} of the time.`
          : share > 0.05
            ? `It waits for memory ${percent(share)} of the time, and computes or reads what is close by for the rest.`
            : "It does not wait for memory: with its data close by it takes as long.",
      chip.limit ? `Moving its data alone takes ${ms(chip.limit.ms)}.` : "",
      ...measuredBy(trials, chip),
    ];
  }
  const v = trials.versions.find((one) => one.id === id);
  const r = v?.on[chip.id];
  if (!v || !r) return [];
  const why = sentence(v.why);
  const note = sentence(r.note);
  // In a service's search: who made it, from which, and what the service calls it.
  const made = [v.by && `by ${v.by}`, v.parent && `from ${versionNamed(trials, v.parent)}`].filter(Boolean).join(" ");
  const there = trials.source ? [made && `Made ${made}.`, `${trials.source.service} calls it \`${v.id}\`${r.evidence ? `, measured as \`${r.evidence}\`` : ""}.`] : [];
  if (r.state === "wrong") return [why, `Its answer is wrong. ${note}`, ...there];
  if (r.state === "failed") return [why, `It was not timed${r.stage ? `: it stopped at ${r.stage}` : ""}. ${note}`, ...there];
  if (r.state !== "timed" || r.saved === undefined) return [why, note, ...there];
  const [low, high] = r.range ?? [r.saved, r.saved];
  const wide = percent(low) !== percent(high);
  const between = `between ${percent(Math.min(Math.abs(low), Math.abs(high)))} and ${percent(Math.max(Math.abs(low), Math.abs(high)))}`;
  // A service need not count turns.
  const verdict =
    r.verdict === "same"
      ? `No gain that could be told from chance${r.won ? ` in ${r.won[1]} turns` : ""}.`
      : `It takes ${percent(r.saved)} ${r.saved > 0 ? "less" : "more"} time${wide ? `, ${between},` : ""}${r.won ? ` and was quicker in ${r.won[0]} of ${r.won[1]} turns` : ""}.`;
  const best = r.over && `${versionNamed(trials, r.over.id)}, the best until then`;
  const over = !r.over
    ? ""
    : r.over.verdict === "same"
      ? `Beside ${best}, ${r.over.won ? `it was quicker in ${r.over.won[0]} of ${r.over.won[1]} turns: ` : ""}no real gain.`
      : r.over.won || r.over.saved !== undefined
        ? `It takes ${percent(r.over.saved ?? 0)} ${(r.over.saved ?? 0) > 0 ? "less" : "more"} than ${best}.`
        : "";
  const time = (chip.before ?? 0) * (1 - r.saved);
  const least = chip.limit && r.saved > 0 && atItsLeast(time, chip.limit.ms) ? "That is about what moving its data once takes, so little is left to win." : "";
  const right = `Its answer is right${trials.source ? "" : " on new data"}${r.checked && r.checked > 1 ? ` at ${r.checked} sets of sizes` : ""}.`;
  const again =
    r.again?.state === "timed" && r.again.saved !== undefined
      ? `Measured again as you kept it: ${percent(r.again.saved)} ${r.again.saved > 0 ? "less" : "more"} time.`
      : "";
  return [why, verdict, over, ...atOtherSizes(chip, r), least, elsewhere(trials, chip, v.on), right, again, ...there];
}

/** The time of day something was read at, as the person's clock has it. */
const clock = (read?: string) => (read ? new Date(read).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "it was first shown");

export function Versions({
  trials,
  picked,
  onPick,
  onOpen,
  onLine,
  onPoint,
  onKeep,
  working = false,
  unread = "",
}: {
  trials: Trials;
  picked?: string;
  onPick: (version: string) => void;
  /** Read the change a version makes. */
  onOpen?: (version: string) => void;
  /** Open a line of the kernel's file. */
  onLine?: (path: string, line: number) => void;
  /** Say something to the agent about a line. */
  onPoint?: (held: Held) => void;
  /** Make a version what the change holds. */
  onKeep?: (version: string) => Promise<void>;
  /** The agent is still at it: keeping a version ends its turn. */
  working?: boolean;
  /** Why a search a service holds could not be read again, where it could not. */
  unread?: string;
}) {
  const [on, setOn] = useState(trials.chips[0]?.id);
  const [keeping, setKeeping] = useState("");
  const [over, setOver] = useState<string>();
  const chip = trials.chips.find((c) => c.id === on) ?? trials.chips[0];
  if (!chip) return null;
  const before = chip.before;
  // The worktree holds none of what a service measured.
  const now = trials.source ? "" : (trials.now ?? BEFORE);
  const id = picked ?? (now || BEFORE);
  const took = (r?: Result) => (before === undefined || r?.saved === undefined ? undefined : before * (1 - r.saved));
  const most = Math.max(before ?? 1, ...trials.versions.map((v) => took(v.on[chip.id]) ?? 0));
  const x = (n: number) => Math.min(100, (n / most) * 100);
  const seen: Seen | undefined = id === BEFORE ? trials.before?.[chip.id] : trials.versions.find((v) => v.id === id)?.on[chip.id];
  const probes = (trials.probes ?? []).filter((p) => p.of === id);
  // What a service holds cannot be kept from here yet: its files are with it.
  const mayKeep = trials.source ? undefined : onKeep;
  const keep = (version: string) => {
    if (!mayKeep || keeping) return;
    setKeeping(version);
    void mayKeep(version).finally(() => setKeeping(""));
  };
  const rows = [
    { id: BEFORE, title: baselineOf(chip).replace(/^./, (c) => c.toUpperCase()), r: before === undefined ? undefined : ({ state: "timed", saved: 0, ...trials.before?.[chip.id] } as Result) },
    ...trials.versions.map((v) => ({ id: v.id, title: v.title, r: v.on[chip.id] })),
  ];
  return (
    <section className="vs" aria-label="Where the time goes, and the versions tried">
      <header className="vs-head">
        <h3>
          {trials.kernel ? <code>{trials.kernel.function}</code> : "Time"} on the {chip.name}
        </h3>
        {trials.chips.length > 1 && (
          <span className="seg" role="radiogroup" aria-label="On which chip">
            {trials.chips.map((c) => (
              <button key={c.id} type="button" role="radio" aria-checked={c === chip} className={cn("seg-option", c === chip && "is-on")} onClick={() => setOn(c.id)}>
                {c.name}
              </button>
            ))}
          </span>
        )}
        {trials.source && (
          <span className="vs-from" data-unread={!!unread}>
            {trials.source.service}
            {unread ? `, not read again since ${clock(trials.source.read)}` : trials.state === "running" ? ", still searching" : ""}
          </span>
        )}
        <span className="vs-input">{chip.input}</span>
      </header>
      <Descent trials={trials} chip={chip} picked={id} over={over} onOver={setOver} onPick={onPick} working={working} />
      <div className="vs-rows" onPointerLeave={() => setOver(undefined)}>
        {rows.map(({ id: one, title, r }) => {
          const time = took(r);
          const again = r?.again && r.again.state === undefined;
          const mark: Need | undefined =
            keeping === one || again || r?.timing || (one === BEFORE && trials.looking) ? "working" : (MARK[r?.state ?? "none"] ?? (one === now ? "done" : undefined));
          const slower = slowerAt(r);
          const turns = again ? r?.again?.turns : r?.state === "measuring" ? r.turns : undefined;
          const counted = turns ? `${turns[0]} of ${turns[1]}` : "";
          const says =
            r?.state === "wrong" ? "Wrong answer"
            : r?.state === "failed" ? (r.stage ? `Stopped at ${r.stage}` : "Not timed")
            : trials.looking && one === BEFORE ? "Measuring it as it is"
            : r?.state === "measuring" ? (counted ? `${counted} turns` : trials.source ? "Being measured" : "Checking its answer")
            : (r?.note ?? (trials.source && one === BEFORE ? "Not timed yet" : "Not measured"));
          return (
            <div key={one} className="vs-row" data-state={r?.state ?? "none"} data-verdict={r?.verdict} data-over={r?.over?.verdict} data-lit={over === one} aria-current={id === one} onPointerEnter={() => setOver(one)}>
              <button type="button" className="vs-pick" aria-pressed={id === one} onClick={() => onPick(one)}>
                {mark ? <StatusMark status={mark} /> : <i className="vs-idle" />}
                <span className="vs-id">{one !== BEFORE && calledOf(trials, one)}</span>
                <span className="vs-title" title={title.replace(/`/g, "")}>
                  <Named text={title} />
                </span>
                <span className="vs-lane">
                  {time !== undefined && <Bar took={time} seen={r} x={x} />}
                  {chip.limit && time !== undefined && <i className="vs-least" style={{ left: `${x(chip.limit.ms)}%` }} title={`${chip.limit.why}: ${ms(chip.limit.ms)}`} />}
                  {time === undefined && <span className="vs-says" title={says}>{says}</span>}
                </span>
                <span className="vs-ms">{time !== undefined && ms(time)}</span>
                <span className="vs-saved">
                  {counted
                    ? time !== undefined && counted
                    : one !== BEFORE && r?.state === "timed" && r.saved !== undefined
                      ? r.verdict === "same"
                        ? "no gain"
                        : `${r.saved > 0 ? "−" : "+"}${percent(r.saved)}`
                      : ""}
                </span>
                {!!slower.length && <span className="vs-there">Slower at {slower.map((t) => `${t.at}, +${percent(t.saved)}`).join("; ")}</span>}
              </button>
              {mayKeep && (working ? one !== BEFORE : one !== now) && (one === BEFORE ? trials.versions.length > 0 : r?.state === "timed") && (
                <Button
                  variant="ghost"
                  size="sm"
                  className="vs-keep"
                  disabled={!!keeping}
                  title={working ? "Stops the agent, and measures this version once more" : undefined}
                  onClick={() => keep(one)}
                >
                  {keeping === one ? "Measuring" : one === BEFORE ? "Go back" : "Keep"}
                </Button>
              )}
            </div>
          );
        })}
      </div>
      <p className="vs-why">
        {unread && <span>It could not be read again: {unread.replace(/[.\s]*$/, ".")} </span>}
        {said(trials, chip, id)
          .filter(Boolean)
          .map((t, i) => (
            <span key={i}>
              <Named text={t} />{" "}
            </span>
          ))}
        {onOpen && id !== BEFORE && !trials.source && (
          <button type="button" className="sb-link" onClick={() => onOpen(id)}>
            See its change
          </button>
        )}
      </p>
      {!!probes.length && (
        <ol className="vs-held" aria-label="Experiments">
          {probes.map((p, i) => (
            <li key={i}>
              <span className="vs-line is-probe" title={`${p.title}: an experiment, whose answer need not be right`}>
                {p.share === undefined ? <StatusMark status="working" /> : <span className="vs-share">{percent(p.share)}</span>}
                <span className="vs-part">
                  <i style={{ flexGrow: Math.min(1, p.share ?? 0) }} />
                  <i className="is-rest" style={{ flexGrow: 1 - Math.min(1, p.share ?? 0) }} />
                </span>
                <span className="vs-probe">
                  <span className="vs-what">{p.title}</span>
                  {p.ms !== undefined && <span className="vs-n">{ms(p.ms)}</span>}
                </span>
              </span>
            </li>
          ))}
        </ol>
      )}
      {!!seen?.lines?.length && (
        <ol className="vs-held" aria-label="The lines the time goes to">
          {seen.lines.slice(0, 5).map((h, _, all) => (
            <li key={`${h.path}:${h.line}`}>
              <button type="button" className="vs-line" disabled={!onLine} title={`Open ${h.path}:${h.line}`} onClick={() => onLine?.(h.path, h.line)}>
                <span className="vs-share">{Math.round(h.share * 100)}%</span>
                <span className="vs-part" title={h.waiting ? `Waiting for memory ${percent(h.waiting / h.share)} of it` : undefined}>
                  <i style={{ flexGrow: (h.share - (h.waiting ?? 0)) / all[0].share }} />
                  <i className="is-waiting" style={{ flexGrow: (h.waiting ?? 0) / all[0].share }} />
                  <i className="is-rest" style={{ flexGrow: 1 - h.share / all[0].share }} />
                </span>
                <span className="vs-n">{h.line}</span>
                <span className="vs-code">
                  <CodeLine text={h.text} lang={h.path} />
                </span>
              </button>
              {onPoint && (
                <IconButton label="Say something about this line" onClick={() => onPoint(h)}>
                  <CornerDownLeft />
                </IconButton>
              )}
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

/** Beside a line of code: its share of the time. */
export function Share({ share }: { share?: number }) {
  return (
    <span className="lt" title={share ? `${percent(share)} of the time` : undefined}>
      {share !== undefined && share >= 0.005 && (
        <>
          <i style={{ width: Math.max(2, share * 46) }} />
          <b>{Math.round(share * 100)}%</b>
        </>
      )}
    </span>
  );
}

/** Over the lines of a diff: where the marks beside them end. */
export function DataPathHead({ stops, again }: { stops: string[]; again?: boolean }) {
  return (
    <span className="diff-row mv-head" aria-hidden="true">
      <span className="mv">
        {again && <span className="mv-again">first at</span>}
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
    <span className="mv" data-moves={moves.length || undefined}>
      {stops.map((s, i) => (
        <i key={s} className="mv-stop" style={{ "--to": i + 1 } as React.CSSProperties} />
      ))}
      {moves.map((m, i) => {
        const sure = m.sure ?? m.to;
        const said = m.said ?? `${m.what} ${m.way === "out" ? "to" : "from"} ${stops[sure - 1]}${sure < m.to ? `, or as far as ${stops[m.to - 1]}: the chip's counters would tell` : ""}`;
        return (
          <i
            key={i}
            className={cn("mv-move", m.lost ? "is-lost" : m.way === "out" ? "is-out" : "is-in", m.to === 1 && "is-near")}
            style={{ "--sure": sure, "--to": m.to } as React.CSSProperties}
            role="img"
            aria-label={said}
            title={said}
          >
            {sure < m.to && <i className="mv-maybe" />}
          </i>
        );
      })}
      {moves.map((m) => m.again && (
        <span key="again" className={cn("mv-again", m.again.new && "is-new")} title={m.said}>
          {m.again.at}
        </span>
      ))}
    </span>
  );
}
