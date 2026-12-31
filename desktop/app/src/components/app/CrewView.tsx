// Several agents on one goal, on one clock: a line for each shows when it
// worked and when it edited, and the last row the one change they make. The order comes from the code (codenib/annotations/crew_plan.py),
// so each wait can name the line it is for.

import { useAnswer } from "./AskBox";
import { GitMerge, Play, RotateCw, Square, UserRound, X } from "lucide-react";
import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { message, type WriterId } from "@/lib/backend";
import { clock, short, useCrew, working, type Crew, type CrewLink, type CrewPart } from "@/lib/crew";
import { hearsAtOnce, sendLater, takeBack, useWaiting, workingHint } from "@/lib/followUp";
import { agentName, taskNeed, type Need, type Task } from "@/lib/model";
import { useStore } from "@/lib/store";
import { cn } from "@/lib/utils";
import { Composer } from "./Composer";
import { StatusMark } from "./StatusMark";
import { TalkPlace } from "./Pictures";
import { Checks, StepList, TaskView, useTaskEvents } from "./TaskPane";

/** The step the board has for the whole: planning before, joining after. */
const WHOLE = "whole";

const SAID: Record<CrewPart["state"], string> = {
  waiting: "Waiting",
  running: "At work",
  joining: "Joining",
  fixing: "Settling a conflict",
  in: "In",
  failed: "Not in",
  stopped: "Stopped",
  blocked: "Blocked",
};

/** Words with `code` in them. */
function Words({ text }: { text: string }) {
  return (
    <>
      {text.split("`").map((bit, i) => (
        <Fragment key={i}>{i % 2 ? <code className="mono">{bit}</code> : bit}</Fragment>
      ))}
    </>
  );
}

/** The service's clock, kept running between two answers. */
function useNow(crew: Crew, live: boolean): number {
  const at = useRef({ server: 0, here: 0 });
  const [, tick] = useState(0);
  const server = Date.parse(crew.now);
  // Its times are whole seconds: never step back to one.
  if (server !== at.current.server) {
    const ran = at.current.here ? at.current.server + (performance.now() - at.current.here) : 0;
    at.current = { server: live && ran > server && ran - server < 3000 ? ran : server, here: performance.now() };
  }
  useEffect(() => {
    if (!live) return;
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const timer = window.setInterval(() => tick((n) => n + 1), still ? 1000 : 100);
    return () => window.clearInterval(timer);
  }, [live]);
  return live ? at.current.server + (performance.now() - at.current.here) : server;
}

/** A row of the chart and the bar in it, as crew.css draws them. */
const ROW = 32;
const BAR = 18;
const STEPS = [5, 10, 15, 30, 60, 120, 300, 600, 1200, 3600];
const MARK: Partial<Record<CrewPart["state"], Need>> = {
  running: "working",
  joining: "working",
  fixing: "working",
  in: "done",
  failed: "failed",
};

/** "1, 2 and 3". */
const listed = (ns: number[]) => (ns.length < 2 ? ns.join("") : `${ns.slice(0, -1).join(", ")} and ${ns[ns.length - 1]}`);

/** Lines added and taken away, a side with none left out. */
function Count({ files }: { files: { added: number; deleted: number }[] }) {
  const added = files.reduce((n, f) => n + f.added, 0);
  const deleted = files.reduce((n, f) => n + f.deleted, 0);
  return (
    <span className="cw-count mono">
      {added > 0 && <span className="is-add">+{added}</span>}
      {deleted > 0 && <span className="is-del">−{deleted}</span>}
    </span>
  );
}

/** A Gantt chart: a bar for each agent on one clock, an arrow from the part
 *  one had to wait for, and under them the change they join. Before the start
 *  the same rows show the order instead of the time. */
function Tracks({
  crew,
  lead,
  picked,
  onPick,
  left,
  setLeft,
}: {
  crew: Crew;
  lead: Task;
  picked: string;
  onPick: (id: string) => void;
  left: Set<string>;
  setLeft: (ids: Set<string>) => void;
}) {
  const planning = lead.stage === "planning";
  const choosing = lead.stage === "ready";
  const live = !!lead.stage && !choosing;
  const now = useNow(crew, live);
  const zero = Date.parse(planning ? crew.planning.started || crew.now : crew.started || crew.now);
  const last = crew.finished ? Date.parse(crew.finished) : now;
  const passed = Math.max(0, (last - zero) / 1000);
  // Room ahead while there is work ahead.
  const span = live ? Math.max(20, passed * 1.18) : Math.max(5, passed);
  /** How far along the lane a moment is, in percent. */
  const at = (ms: number) => Math.min(100, (Math.max(0, ms - zero) / 1000 / span) * 100);
  const x = (iso: string) => at(Date.parse(iso));
  const waves = Math.max(1, ...crew.parts.map((p) => p.wave + 1));
  const step = STEPS.find((s) => span / s <= 5) ?? 3600;
  const ticks = choosing ? [] : Array.from({ length: Math.floor(span / step) + 1 }, (_, i) => i * step);
  const number = (id: string) => crew.parts.findIndex((p) => p.id === id) + 1;
  // Each part's bar, from and to, in percent; a planned one stands in its turn.
  const bars = crew.parts.map((p) => {
    if (choosing) return { from: (p.wave / waves) * 100, to: ((p.wave + 1) / waves) * 100 };
    if (!p.run?.started) return null;
    const from = x(p.run.started);
    return { from, to: Math.max(from, working(p) || !p.run.finished ? at(last) : x(p.run.finished)) };
  });
  // Of all a part waits for, the one that was in last held it: one arrow each.
  const held = crew.parts.flatMap((p, i) => {
    const mine = bars[i];
    if (!mine) return [];
    const before = crew.links
      .filter((l) => l.to === p.id && l.kind !== "beside")
      .map((l) => number(l.from) - 1)
      .filter((k) => k >= 0 && bars[k] && bars[k]!.to <= mine.from + 0.5)
      .sort((a, b) => bars[b]!.to - bars[a]!.to || b - a)[0];
    return before === undefined ? [] : [{ i, before, from: bars[before]!.to, to: mine.from }];
  });
  const whole = lead.stage
    ? choosing
      ? crew.summary
      : ""
    : lead.status === "failed"
      ? lead.error
      : lead.checks?.summary || crew.summary;
  return (
    <div className="cw-tracks" data-stage={lead.stage || "done"}>
      <div className="cw-row cw-axis">
        <span className="cw-name">{choosing ? "In this order" : planning ? "Planning" : "Agents"}</span>
        <span className="cw-lane" aria-hidden="true">
          {ticks.map((s) => (
            <span key={s} className="cw-time" style={{ left: `${at(zero + s * 1000)}%` }}>
              {clock(s)}
            </span>
          ))}
        </span>
      </div>
      <div className="cw-chart" aria-hidden="true">
        {ticks.map((s) => (
          <i key={s} className="cw-grid" style={{ left: `${at(zero + s * 1000)}%` }} />
        ))}
        {held.map((h) => (
          <i
            key={h.i}
            className={cn("cw-held", h.before > h.i && "is-up", (left.has(crew.parts[h.i].id) || left.has(crew.parts[h.before].id)) && "is-left")}
            style={{
              // From the end of the one bar to just inside the start of the other.
              left: `calc(${h.from}% - ${choosing ? 8 : 0}px)`,
              width: `calc(${Math.max(0, h.to - h.from)}% + ${choosing ? 17 : 9}px)`,
              top: Math.min(h.i, h.before) * ROW + ROW / 2 + (h.before > h.i ? BAR / 2 : 0),
              height: Math.abs(h.i - h.before) * ROW - BAR / 2,
            }}
          />
        ))}
      </div>
      {crew.parts.map((p, i) => {
        const run = p.run?.started ? p.run : undefined;
        const on = working(p);
        const waits = [...new Set(crew.links.filter((l) => l.to === p.id && l.kind !== "beside").map((l) => number(l.from)))].sort((a, b) => a - b);
        const says =
          p.state === "waiting"
            ? waits.length > 0
              ? `after ${listed(waits)}`
              : ""
            : p.state === "in"
              ? ""
              : on
                ? p.state === "running"
                  ? (p.run?.progress || "Starting").replace(/^[^:]{1,20}: /, "")
                  : SAID[p.state]
                : [SAID[p.state], p.note].filter(Boolean).join(". ");
        const { from, to } = bars[i] ?? { from: 0, to: 0 };
        const took = run && clock(Math.max(0, ((on || !run.finished ? last : Date.parse(run.finished)) - Date.parse(run.started)) / 1000));
        // Inside its bar when there is room for it.
        const inside = to - from > 14;
        const edits = run?.marks.filter((m) => m.kind === "edit") ?? [];
        const names = p.symbols.length ? p.symbols.map((s) => s.split(":").pop()) : [...p.files, ...p.creates].map((f) => f.split("/").pop());
        const mark = MARK[p.state];
        return (
          <div key={p.id} className={cn("cw-row-box", left.has(p.id) && "is-left")}>
            <button
              type="button"
              className="cw-row cw-part"
              data-node={p.id}
              data-state={p.state}
              aria-pressed={picked === p.id}
              onClick={() => onPick(p.id)}
              title={[p.title, [...p.files, ...p.creates].join(", ")].filter(Boolean).join("\n")}
            >
              <span className="cw-name">
                {mark ? <StatusMark status={mark} /> : <i className="cw-idle" />}
                <span className="cw-num">{i + 1}</span>
                <span className="cw-title">{p.title}</span>
                <span className="cw-says">
                  <Words text={says} />
                </span>
                <Count files={p.run?.files ?? []} />
              </span>
              <span className="cw-lane">
                {choosing && (
                  <span className="cw-bar is-planned" style={{ left: `${from}%`, width: `calc(${to - from}% - 8px)` }}>
                    {names.join(", ")}
                  </span>
                )}
                {!choosing && run && (
                  <>
                    <span className="cw-bar" style={{ left: `${from}%`, width: `${to - from}%` }}>
                      {inside && took}
                    </span>
                    {edits.map((m, k) => (
                      <i key={k} className="cw-edit" style={{ left: `${Math.min(to, x(m.at))}%` }} />
                    ))}
                    {on && <i className="cw-now" style={{ left: `${to}%` }} />}
                    {crew.alerts
                      .filter((a) => a.told === p.id)
                      .map((a, k) => (
                        <i key={k} className="cw-met" title={`Both edited ${a.path}:${a.line}`} style={{ left: `${x(a.at)}%` }} />
                      ))}
                    {!inside && (
                      <span className="cw-took" style={{ left: `${to}%` }}>
                        {took}
                      </span>
                    )}
                  </>
                )}
              </span>
            </button>
            {choosing && (
              <button
                type="button"
                className="cw-leave"
                onClick={() => {
                  const next = new Set(left);
                  if (!next.delete(p.id)) next.add(p.id);
                  setLeft(next);
                }}
                aria-pressed={left.has(p.id)}
                aria-label={left.has(p.id) ? `Put “${p.title}” back` : `Leave “${p.title}” out`}
                title={left.has(p.id) ? "Put it back" : "Leave this part out"}
              >
                {left.has(p.id) ? <RotateCw /> : <X />}
              </button>
            )}
          </div>
        );
      })}
      <button
        type="button"
        className="cw-row cw-main"
        data-node={WHOLE}
        data-state={live ? "live" : crew.finished ? (lead.status === "failed" ? "failed" : "in") : "waiting"}
        aria-pressed={picked === WHOLE}
        onClick={() => onPick(WHOLE)}
        title={whole}
      >
        <span className="cw-name">
          <GitMerge aria-hidden="true" />
          <span className="cw-title">{planning ? "Reading the code" : "The change"}</span>
          {/* How long the tests took, and which ran, is told with the steps. */}
          <span className="cw-says">{whole.replace(/ in [\d.]+ ?s\b.*$/, "")}</span>
          {!lead.stage && <Count files={lead.diff?.files ?? []} />}
        </span>
        <span className="cw-lane">
          {!choosing && <span className="cw-trunk" style={{ width: `${at(last)}%` }} />}
          {planning && <i className="cw-now" style={{ left: `${at(last)}%` }} />}
          {!choosing &&
            crew.parts.map((p, i) => p.joined && <i key={p.id} className="cw-joined" title={`${i + 1} joined`} style={{ left: `${x(p.joined)}%` }} />)}
        </span>
      </button>
    </div>
  );
}

/** What was measured so far, in one quiet line. */
function Figures({ crew }: { crew: Crew }) {
  const { usage, agent_seconds: agents, wall_seconds: wall } = crew.measured;
  const tokens = (usage.input_tokens ?? 0) + (usage.output_tokens ?? 0);
  const more = [
    `${crew.parts.filter((p) => p.state === "in").length} of ${crew.parts.length} parts in`,
    tokens ? `${short(tokens)} tokens read and written, planning included` : "",
    wall > 0 && agents > 0 ? `${clock(agents)} of agents' work in ${clock(wall)}` : "",
  ];
  return (
    <span className="cw-figures" title={more.filter(Boolean).join("\n")}>
      <span>{clock(wall)}</span>
      {!!usage.cost_usd && <span>${usage.cost_usd.toFixed(2)}</span>}
    </span>
  );
}

/** Beside the steps: for the whole, why the parts stand in this order; for a
 *  part, the code it changes and what uses it. Each line names its place. */
function Facts({ crew, part }: { crew: Crew; part?: CrewPart }) {
  const index = (id: string) => crew.parts.findIndex((p) => p.id === id);
  const mine = crew.links.filter((l) => !part || l.from === part.id || l.to === part.id);
  // Several waits of one part for one reason are said once.
  const links: { to: string; from: number[]; kind: CrewLink["kind"]; why: string }[] = [];
  for (const l of mine) {
    const same = links.find((g) => g.to === l.to && g.why === l.why && g.kind === l.kind);
    if (same) same.from.push(index(l.from) + 1);
    else links.push({ to: l.to, from: [index(l.from) + 1], kind: l.kind, why: l.why });
  }
  const alerts = crew.alerts.filter((a) => !part || a.parts.includes(part.id));
  const held = new Set(part?.places.map((p) => p.path));
  return (
    <aside className="cw-facts" aria-label={part ? "What this part changes" : "Why this order"}>
      {part ? (
        <>
          <h3>Its code</h3>
          <ul className="cw-code mono">
            {part.places.map((p) => (
              <li key={`${p.path}:${p.name}`}>
                <b>{p.name}</b>
                <span>
                  {p.path}:{p.start}
                </span>
                {p.uses.slice(0, 4).map((u) => (
                  <span key={`${u.path}:${u.line}`} className="cw-use">
                    ↳ {u.path}:{u.line}
                    {u.in ? ` ${u.in}` : ""}
                  </span>
                ))}
                {p.uses.length + p.more > 4 && <span className="cw-use">↳ {p.uses.length + p.more - 4} more</span>}
              </li>
            ))}
            {part.files
              .filter((f) => !held.has(f))
              .map((f) => (
                <li key={f}>
                  <span>{f}</span>
                </li>
              ))}
            {part.creates.map((f) => (
              <li key={f}>
                <span>
                  {f} <em>new</em>
                </span>
              </li>
            ))}
          </ul>
          <h3>Its task</h3>
          <p>{part.text}</p>
        </>
      ) : (
        <>
          <h3>Goal</h3>
          <p>{crew.goal}</p>
        </>
      )}
      {crew.parts.length > 0 && (!part || links.length + alerts.length > 0) && <h3>{part ? "Beside the others" : "Why this order"}</h3>}
      {!part && <p>{crew.verdict.why}</p>}
      <ul className="cw-links">
        {alerts.map((a, i) => (
          <li key={`a${i}`} data-kind="alert">
            <span>
              {listed(a.parts.map((id) => index(id) + 1))} both edited{" "}
              <code className="mono">
                {a.path}:{a.line}
              </code>
              {a.told ? `; ${index(a.told) + 1} was told` : ""}
            </span>
          </li>
        ))}
        {links.map((l) => (
          <li key={`${l.from}-${l.to}-${l.kind}`}>
            <b>
              {index(l.to) + 1} {l.kind === "beside" ? "beside" : "after"} {listed(l.from)}
            </b>
            {/* The plan's own order has no line of code to name. */}
            {l.kind !== "after" && (
              <span>
                <Words text={l.why} />
              </span>
            )}
          </li>
        ))}
        {!part &&
          (crew.verdict.notes ?? []).map((n) => (
            <li key={n}>
              <span>
                <Words text={n} />
              </span>
            </li>
          ))}
      </ul>
    </aside>
  );
}

/** One agent's steps as they happen, and a line to it. */
function Steps({ repo, lead, part }: { repo: string; lead: Task; part?: CrewPart }) {
  const { data, call, go } = useStore();
  const id = part ? part.task : lead.id;
  const { task, events, missing, running, asks, reading, saying, doing } = useTaskEvents(repo, id || undefined);
  const [text, setText] = useState("");
  const box = useRef<HTMLTextAreaElement>(null);
  const waiting = useWaiting(repo, id);
  const onAnswer = useAnswer(repo, task);
  const talkPlace = useMemo(() => ({ repo, task: id || undefined, worktree: task?.worktree }), [repo, id, task?.worktree]);
  const live = part ? running : !!lead.stage && lead.stage !== "ready" && running;
  return (
    <section className="cw-steps" aria-label={part ? `Steps of ${part.title}` : "Steps of the whole"}>
      {part && !part.task ? (
        <p className="cw-ahead">
          {part.state === "waiting"
            ? part.after.length
              ? "It starts on top of the parts it waits for, once they are in."
              : "It starts on your go, in a worktree of its own."
            : SAID[part.state]}
        </p>
      ) : (
        <TalkPlace.Provider value={talkPlace}>
        <StepList
          className="ag-steps cw-log"
          events={events} saying={saying} doing={doing}
          missing={missing}
          running={live}
          reading={reading}
          waiting={part ? `${agentName(task?.agent)} is reading its part` : `${agentName(lead.agent)} is reading the code`}
          since={task?.started}
          agent={task?.agent}
          onAnswer={onAnswer}
          onPage={(page) => go({ kind: "page", repo, page })}
        />
        </TalkPlace.Provider>
      )}
      {task && part && !running && (
        <button type="button" className="cb-chip cw-open" onClick={() => go({ kind: "task", repo, task: task.id })}>
          Open its thread
        </button>
      )}
      {!part && lead.checks && lead.stage !== "ready" && <Checks checks={lead.checks} />}
      {part && task && running && (
        <Composer
          className="cw-box"
          repo={repo}
          agent={(task.agent as WriterId | undefined) ?? "claude-code"}
          text={text}
          setText={setText}
          box={box}
          placeholder={workingHint(task, agentName(task.agent))}
          running={running}
          hears={hearsAtOnce(task)}
          asks={asks}
          onSend={() => {
            if (text.trim()) sendLater(repo, task.id, text.trim());
            setText("");
          }}
          waiting={waiting}
          onTakeBack={() =>
            void takeBack(call, data[repo], repo, task.id).then((back) => {
              if (back) setText((t) => [back, t].filter(Boolean).join("\n\n"));
            })
          }
        />
      )}
    </section>
  );
}

export function CrewView({ repo, lead }: { repo: string; lead: Task }) {
  const { data, call, refreshNotes } = useStore();
  const { crew, setCrew, missing, base } = useCrew(repo, lead);
  const stage = lead.stage ?? "";
  // Who opened it once it was done came for the change; who watched it work
  // keeps the board, and goes on when they choose to.
  const [tab, setTab] = useState<"crew" | "change">(stage ? "crew" : "change");
  const [chosen, setChosen] = useState<string | null>(null);
  const [left, setLeft] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  // Without a choice, the board follows the work.
  const picked =
    chosen ?? (stage === "running" ? (crew?.parts.find(working)?.id ?? crew?.parts[0]?.id ?? WHOLE) : WHOLE);
  const part = crew?.parts.find((p) => p.id === picked);
  const kept = (crew?.parts.length ?? 0) - left.size;
  const act = async (path: string, body?: unknown) => {
    if (busy || !base) return;
    setBusy(true);
    try {
      const now = await call<Crew | Task>(repo, "POST", `${base}/${path}`, body);
      if ("parts" in now) setCrew(now);
      setChosen(null);
      await refreshNotes(repo);
    } catch (e) {
      toast.error(message(e));
    } finally {
      setBusy(false);
    }
  };
  useEffect(() => setChosen(null), [lead.id]);

  if (!stage && tab === "change" && (lead.status === "needs_review" || lead.status === "done" || lead.status === "running"))
    return (
      <TaskView repo={repo} taskId={lead.id} switcher={<Tabs tab={tab} setTab={setTab} />} />
    );

  const need = taskNeed(lead, data[repo]?.notes?.annotations ?? []);
  const lost = crew?.parts.filter((p) => ["failed", "stopped", "blocked"].includes(p.state)) ?? [];
  const solo = !!crew?.verdict.solo;
  const said =
    stage === "planning"
      ? lead.progress || "Planning"
      : stage === "ready"
        ? solo
          ? "One agent does this best"
          : `${crew?.parts.length ?? ""} parts. ${crew?.verdict.why ?? ""}`
        : stage
          ? lead.progress || "Working"
          : lead.status === "failed"
            ? lead.error
            : lead.error || "Every part is in: one change to review";
  return (
    <section className="cw" aria-label="The crew">
      <header className="tv-head cw-head">
        <StatusMark status={need} />
        <span className="tp-sub" title={said}>
          {said}
        </span>
        {crew?.started && <Figures crew={crew} />}
        <span className="cw-actions">
          {!stage && lead.status !== "failed" && <Tabs tab={tab} setTab={setTab} />}
          {stage === "ready" && (
            <>
              {(!solo || (crew?.parts.length ?? 0) > 1) && (
                <Button
                  size="sm"
                  variant={solo ? "outline" : "default"}
                  disabled={busy || kept < 1}
                  onClick={() => void act("start", { drop: [...left] })}
                  title="Each part starts in a worktree of its own"
                >
                  <Play />
                  Start {kept} {kept === 1 ? "agent" : "agents"}
                </Button>
              )}
              <Button
                size="sm"
                variant={solo ? "default" : "outline"}
                disabled={busy}
                onClick={() => void act("solo")}
                title="One agent does the whole goal, with what the planning found"
              >
                <UserRound />
                One agent instead
              </Button>
            </>
          )}
          {(stage === "planning" || stage === "running") && (
            <Button size="sm" variant="outline" disabled={busy || crew?.stopping} onClick={() => void act("stop")} title="Stop every agent; the parts already in stay">
              <Square />
              Stop
            </Button>
          )}
          {!stage && lost.length > 0 && lead.worktree && (
            <Button size="sm" variant="outline" disabled={busy} onClick={() => void act("retry")} title="Run the parts that are not in once more, on top of those that are">
              <RotateCw />
              Try {lost.length === 1 ? "it" : `${lost.length} parts`} again
            </Button>
          )}
        </span>
      </header>
      {crew ? (
        <>
          <Tracks crew={crew} lead={lead} picked={picked} onPick={setChosen} left={left} setLeft={setLeft} />
          <div className="cw-low">
            <Steps key={part?.id ?? WHOLE} repo={repo} lead={lead} part={part} />
            <Facts crew={crew} part={part} />
          </div>
        </>
      ) : (
        <p className="tp-empty">{missing ? "This crew could not be read. Trying again…" : "Reading the crew…"}</p>
      )}
    </section>
  );
}

function Tabs({ tab, setTab }: { tab: "crew" | "change"; setTab: (tab: "crew" | "change") => void }) {
  return (
    <div className="seg cw-tabs" role="radiogroup" aria-label="Show">
      {(
        [
          ["crew", "Crew"],
          ["change", "Change"],
        ] as const
      ).map(([id, label]) => (
        <button
          key={id}
          type="button"
          role="radio"
          aria-checked={tab === id}
          className={cn("seg-option", tab === id && "is-on")}
          onClick={() => setTab(id)}
        >
          {label}
        </button>
      ))}
    </div>
  );
}
