// Several agents on one goal, on one clock: a track for each shows what it
// read, ran and edited and when, where it left the change and where it joined
// it again. The order comes from the code (codenib/annotations/crew_plan.py),
// so each wait can name the line it is for.

import { useAnswer } from "./AskCard";
import { ArrowRight, GitMerge, Play, RotateCw, Square, UserRound, X } from "lucide-react";
import { Fragment, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { message, type WriterId } from "@/lib/backend";
import { clock, short, useCrew, working, type Crew, type CrewLink, type CrewPart, type Mark } from "@/lib/crew";
import { hearsAtOnce, sendLater, takeBack, useWaiting, workingHint } from "@/lib/followUp";
import { agentName, taskNeed, type Task } from "@/lib/model";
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

const hue = (index: number) => `var(--area-${(index % 5) + 1})`;
const two = (n: number) => String(n).padStart(2, "0");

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

const ROW = 58;
const TOP = 26;
const STEPS = [5, 10, 15, 30, 60, 120, 300, 600, 1200, 3600];

/** The strokes of a track: a read is a hair, a command a line, an edit a
 *  block as tall as what it changed. */
function Strokes({ marks, x, y, end }: { marks: Mark[]; x: (at: string) => number; y: number; end: number }) {
  // Steps of one second stand side by side, not on top of each other.
  const seen = new Map<string, number>();
  return marks.map((m, i) => {
    const nth = seen.get(m.at) ?? 0;
    seen.set(m.at, nth + 1);
    const left = Math.min(x(m.at) + 5 + nth * 4, end - 4);
    const tall = m.kind === "edit" ? 8 + Math.min(16, Math.log2(1 + m.lines) * 2.6) : m.kind === "run" ? 12 : 6;
    return (
      <rect key={i} className="cw-stroke" data-kind={m.kind} x={left} y={y - tall / 2} width={m.kind === "edit" ? 3 : 1.5} height={tall} rx={0.75}>
        <title>{`${m.kind} ${m.what}${m.lines ? `, ${m.lines} lines` : ""}`}</title>
      </rect>
    );
  });
}

/** Every agent on a track of its own, on one clock: it leaves the change it
 *  starts from, works, and joins it again. One that waits for another leaves
 *  only after that one is in, as its branch does. Before the start the same
 *  picture shows the order instead of the time. */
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
  const lane = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {
    const el = lane.current;
    if (!el) return;
    const see = () => setWidth(el.clientWidth);
    see();
    const watch = new ResizeObserver(see);
    watch.observe(el);
    return () => watch.disconnect();
  }, []);
  const planning = lead.stage === "planning";
  const choosing = lead.stage === "ready";
  const live = !!lead.stage && !choosing;
  const now = useNow(crew, live);
  const zero = Date.parse(planning ? crew.planning.started || crew.now : crew.started || crew.now);
  const last = crew.finished ? Date.parse(crew.finished) : now;
  const passed = Math.max(0, (last - zero) / 1000);
  // Room ahead while there is work ahead.
  const span = live ? Math.max(20, passed * 1.18) : Math.max(5, passed);
  const pad = 14;
  const inner = Math.max(0, width - pad - 44);
  const at = (ms: number) => pad + (Math.max(0, ms - zero) / 1000 / span) * inner;
  const x = (iso: string) => at(Date.parse(iso));
  const waves = Math.max(1, ...crew.parts.map((p) => p.wave + 1));
  const wide = inner / waves;
  const rows = crew.parts.length;
  const main = TOP + ROW / 2;
  const mid = (i: number) => TOP + ROW * (i + 1) + ROW / 2;
  const height = TOP + ROW * (rows + 1);
  const step = STEPS.find((s) => (s / span) * inner > 64) ?? 3600;
  const grid = choosing ? [] : Array.from({ length: Math.floor(span / step) + 1 }, (_, i) => i * step);
  const nowX = at(last);
  const whole =
    (!lead.stage && (lead.status === "failed" ? lead.error : lead.checks?.summary)) || crew.summary || crew.goal;
  // Lines that leave or join at one moment run side by side, the lower track's
  // outside, so each can be followed.
  const joinX = new Map<string, number>();
  const leaveX = new Map<string, number>();
  crew.parts.forEach((p, i) => {
    if (!p.run?.started) return;
    const later = crew.parts.slice(i + 1).filter((q) => q.run?.started === p.run?.started).length;
    // It starts from the change as it is then: after all that had joined.
    const start = p.run.started;
    const based = Math.max(0, ...crew.parts.filter((q) => q.joined && q.joined <= start).map((q) => (joinX.get(q.id) ?? 0) + 10));
    leaveX.set(p.id, Math.max(x(p.run.started), based) + later * 5);
    if (!p.joined) return;
    const before = crew.parts.slice(0, i).filter((q) => q.joined === p.joined).length;
    joinX.set(p.id, Math.max(x(p.joined), x(p.run.finished || crew.now)) + 12 + before * 11);
  });
  /** From the main line down to a track, and back. */
  const leave = (a: number, y: number) => `M${a},${main} V${y - 8} Q${a},${y} ${a + 8},${y}`;
  const join = (a: number, b: number, y: number) => `M${a},${y} H${Math.max(a, b - 8)} Q${b},${y} ${b},${y - 8} V${main}`;
  return (
    <div className="cw-tracks" style={{ gridAutoRows: ROW }} data-stage={lead.stage || "done"}>
      <div className="cw-axis" style={{ height: TOP }}>
        <span>{choosing ? "Planned order" : planning ? "Planning" : "Agents"}</span>
        {!choosing && (
          <span className="cw-key" aria-hidden="true">
            <i data-kind="read" /> read <i data-kind="run" /> run <i data-kind="edit" /> edit
          </span>
        )}
      </div>
      <button type="button" className="cw-row cw-main" data-node={WHOLE} data-state={live ? "live" : crew.finished ? (lead.status === "failed" ? "failed" : "in") : "waiting"} aria-pressed={picked === WHOLE} onClick={() => onPick(WHOLE)}>
        <GitMerge aria-hidden="true" />
        <span className="cw-title">The change</span>
        <span className="cw-says">{whole}</span>
      </button>
      {crew.parts.map((p, i) => {
        const files = p.run?.files ?? [];
        const added = files.reduce((n, f) => n + f.added, 0);
        const deleted = files.reduce((n, f) => n + f.deleted, 0);
        const wait = crew.links.find((l) => l.to === p.id && l.kind !== "beside");
        const first = crew.parts.findIndex((q) => q.id === wait?.from);
        const says =
          p.state === "waiting" && wait && first >= 0
            ? `after ${two(first + 1)}: ${wait.why}`
            : p.note || (working(p) ? (p.run?.progress || "Starting").replace(/^[^:]{1,20}: /, "") : [...p.files, ...p.creates].join(", ") || p.text);
        return (
          <div key={p.id} className={cn("cw-row-box", left.has(p.id) && "is-left")} style={{ "--hue": hue(i) } as React.CSSProperties}>
            <button type="button" className="cw-row cw-part" data-node={p.id} data-state={p.state} aria-pressed={picked === p.id} onClick={() => onPick(p.id)} title={p.title}>
              <span className="cw-num mono">{two(i + 1)}</span>
              <span className="cw-title">{p.title}</span>
              <span className="cw-count mono">
                {added + deleted > 0 && (
                  <>
                    <span className="is-add">+{added}</span> <span className="is-del">−{deleted}</span>
                  </>
                )}
              </span>
              <span className="cw-says">
                {!["waiting", "running", "in"].includes(p.state) && <b>{SAID[p.state]}. </b>}
                <Words text={says} />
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
      <div className="cw-lane" ref={lane} style={{ gridRow: `1 / span ${rows + 2}` }}>
        {width > 0 && (
          <svg width={width} height={height} role="img" aria-label="When each agent worked, and when its part joined the change">
            {grid.map((s) => (
              <g key={s}>
                <line className="cw-grid" x1={at(zero + s * 1000)} x2={at(zero + s * 1000)} y1={TOP} y2={height} />
                <text className="cw-time" x={at(zero + s * 1000) + 4} y={17}>
                  {clock(s)}
                </text>
              </g>
            ))}
            {[-1, ...crew.parts.keys()].map((i) => (
              <rect
                key={i}
                className="cw-hit"
                data-on={picked === (i < 0 ? WHOLE : crew.parts[i].id)}
                x={0}
                y={TOP + ROW * (i + 1)}
                width={width}
                height={ROW}
                onClick={() => onPick(i < 0 ? WHOLE : crew.parts[i].id)}
              />
            ))}
            <line className="cw-trunk" data-live={live} x1={pad} x2={choosing ? width - pad : Math.max(nowX, ...joinX.values()) + (live ? 0 : 12)} y1={main} y2={main} />
            {planning && <Strokes marks={crew.planning.marks} x={x} y={main} end={nowX} />}
            {crew.parts.map((p, i) => {
              const y = mid(i);
              const color = { "--hue": hue(i) } as React.CSSProperties;
              if (choosing) {
                const row = crew.parts.filter((q) => q.wave === p.wave);
                const nth = row.indexOf(p);
                const start = pad + p.wave * wide + 12;
                const a = start + (row.length - 1 - nth) * 5;
                const b = start + wide - 30 - row.length * 11;
                const c = b + 12 + nth * 11;
                const names = p.symbols.length ? p.symbols.map((s) => s.split(":").pop()) : [...p.files, ...p.creates].map((f) => f.split("/").pop());
                return (
                  <g key={p.id} style={color} className={cn("cw-run is-planned", left.has(p.id) && "is-left")}>
                    <path className="cw-branch" d={leave(a, y)} />
                    <path className="cw-branch" d={join(b, c, y)} />
                    <circle className="cw-joined" cx={c} cy={main} r={4} />
                    <rect className="cw-bar" x={start + row.length * 5 + 8} y={y - 14} width={Math.max(0, b - start - row.length * 5 - 8)} height={28} rx={3} />
                    <path className="cw-branch" d={`M${a + 8},${y} H${start + row.length * 5 + 8}`} />
                    <svg x={start + row.length * 5 + 18} y={y - 14} width={Math.max(0, b - start - row.length * 5 - 28)} height={28}>
                      <text className="cw-names" x={0} y={18.5}>
                        {names.join("  ")}
                      </text>
                    </svg>
                  </g>
                );
              }
              if (!p.run?.started) return null;
              const on = working(p);
              const a = leaveX.get(p.id) ?? 0;
              const b = Math.max(a + 14, on || !p.run.finished ? nowX : x(p.run.finished));
              const joined = joinX.get(p.id);
              return (
                <g key={p.id} style={color} className="cw-run" data-state={p.state}>
                  <path className="cw-branch" d={leave(a, y)} />
                  {joined && <path className="cw-branch" d={join(b, Math.max(b + 8, joined), y)} />}
                  <rect className="cw-bar" x={a + 8} y={y - 14} width={Math.max(4, b - a - 8)} height={28} rx={3} />
                  <Strokes marks={p.run.marks} x={(iso) => Math.max(a + 6, x(iso) + 8)} y={y} end={b} />
                  {on && <line className="cw-now" x1={b} x2={b} y1={y - 17} y2={y + 17} />}
                  {joined && <circle className="cw-joined" cx={Math.max(b + 8, joined)} cy={main} r={4} />}
                </g>
              );
            })}
            {crew.alerts.map((a, k) => {
              const i = crew.parts.findIndex((p) => p.id === a.told);
              return i < 0 || choosing ? null : (
                <g key={k} className="cw-met">
                  <circle cx={x(a.at)} cy={mid(i) - 20} r={4} />
                  <title>{`Both edited ${a.path}:${a.line}`}</title>
                </g>
              );
            })}
          </svg>
        )}
      </div>
    </div>
  );
}

/** What was measured so far, in one quiet line. */
function Figures({ crew }: { crew: Crew }) {
  const { usage, agent_seconds: agents, wall_seconds: wall } = crew.measured;
  const tokens = (usage.input_tokens ?? 0) + (usage.output_tokens ?? 0);
  const cells: { label: string; value: string; title: string }[] = [
    { label: "in", value: `${crew.parts.filter((p) => p.state === "in").length}/${crew.parts.length}`, title: "Parts joined into the one change" },
    { label: "", value: clock(wall), title: "Since the crew started" },
    {
      label: "side by side",
      value: wall > 0 && agents > 0 ? `${(agents / wall).toFixed(1)}×` : "",
      title: "The agents' working time together, over the time that passed. It is not how much sooner the work is done: one agent would have done it differently.",
    },
    { label: "tokens", value: tokens ? short(tokens) : "", title: "Read and written by every agent, planning included" },
    { label: "", value: usage.cost_usd ? `$${usage.cost_usd.toFixed(2)}` : "", title: "As the agents report it" },
  ];
  return (
    <span className="cw-figures">
      {cells
        .filter((c) => c.value)
        .map((c) => (
          <span key={c.title} title={c.title}>
            <b className="mono">{c.value}</b> {c.label}
          </span>
        ))}
    </span>
  );
}

/** Beside the steps: for the whole, why the parts stand in this order; for a
 *  part, the code it changes and what uses it. Each line names its place. */
function Facts({ crew, part }: { crew: Crew; part?: CrewPart }) {
  const index = (id: string) => crew.parts.findIndex((p) => p.id === id);
  const Tag = ({ id }: { id: string }) => (
    <span className="cw-tag mono" style={{ "--hue": hue(index(id)) } as React.CSSProperties} title={crew.parts[index(id)]?.title}>
      {two(index(id) + 1)}
    </span>
  );
  const pair = (l: CrewLink) => (
    <span className="cw-pair">
      <Tag id={l.from} />
      {l.kind === "beside" ? <span className="cw-dim">beside</span> : <ArrowRight aria-label="before" />}
      <Tag id={l.to} />
    </span>
  );
  const links = crew.links.filter((l) => !part || l.from === part.id || l.to === part.id);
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
            <span className="cw-pair">
              <Tag id={a.parts[0]} />
              <span>met</span>
              <Tag id={a.parts[1]} />
            </span>
            <span>
              both edited{" "}
              <code className="mono">
                {a.path}:{a.line}
              </code>
              {a.told ? `; ${two(index(a.told) + 1)} was told` : ""}
            </span>
          </li>
        ))}
        {links.map((l) => (
          <li key={`${l.from}-${l.to}`}>
            {pair(l)}
            <span>
              <Words text={l.why} />
            </span>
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
  const { task, events, missing, running, reading, saying } = useTaskEvents(repo, id || undefined);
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
          events={events} saying={saying}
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
          {!stage && lead.status === "needs_review" && (
            <Button size="sm" onClick={() => setTab("change")}>
              Look at the change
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
