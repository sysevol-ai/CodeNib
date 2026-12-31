import { SystemBoard } from "./ade/SystemBoard";
import type { SystemData, Experiment } from "./ade/model";
import type { Pipeline } from "@/lib/pipeline";
import { useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { ArrowRight, Cpu, GitFork, MessagesSquare, ScanLine } from "lucide-react";
import {
  estimate,
  type Scope,
  type Workload,
  iteration,
  label,
  median,
  mib,
  unit,
  value,
  type Entry,
  type Metric,
  type Pair,
  type Point,
  type Series,
} from "@/lib/kernelPair";

const series: Series[] = ["base", "candidate", "copy_us"];
const metrics: Metric[] = ["Cost", "Latency", "Bandwidth"];
const count = (n: number) => n.toLocaleString("en-US");
const precise = (n: number) => n.toFixed(n < 10 ? 2 : n < 100 ? 1 : 0);
const recordKey = (pair: Pair | Pipeline) => JSON.stringify([pair.at, pair.source]);

function Plot({ pair, entry, at, pick }: { pair: Pair; entry: Entry; at: Point; pick: (side: number) => void }) {
  const [metric, setMetric] = useState<Metric>("Cost");
  const [width, setWidth] = useState(740);
  const host = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const observer = new ResizeObserver(([item]) => setWidth(Math.max(260, item.contentRect.width)));
    observer.observe(host.current!);
    return () => observer.disconnect();
  }, []);
  const { points, step } = entry;
  const left = 54,
    right = width - 30,
    bottom = 211,
    top = 28;
  const largest = pair.sides[pair.sides.length - 1];
  const x = (side: number) => left + ((right - left) * Math.log2(side / pair.sides[0])) / Math.log2(largest / pair.sides[0]);
  const max = Math.max(...points.flatMap((p) => series.map((k) => value(metric, p, k))));
  const power = 10 ** Math.floor(Math.log10(max / 4));
  const tick = power * ([1, 1.25, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].find((n) => n * power * 4 >= max) ?? 10);
  const y = (n: number) => bottom - (n / (4 * tick)) * (bottom - top);
  const xy = (p: Point, key: Series) => `${x(p.side)},${y(value(metric, p, key))}`;
  const axis = pair.sides.filter((s) => Number.isInteger(Math.log2(s / pair.sides[0])));
  const stepX = step && x(Math.sqrt(step.to / 8));
  const pointIndex = points.indexOf(at);
  return (
    <div className="ka-plot" ref={host}>
      <div className="ka-row">
        <div className="seg" role="group" aria-label="Plot metric">
          {metrics.map((m) => (
            <button
              type="button"
              key={m}
              className={`seg-option ${m === metric ? "is-on" : ""}`}
              onClick={() => setMetric(m)}
              aria-pressed={m === metric}
            >
              {m}
            </button>
          ))}
        </div>
        <div className="ka-legend">
          {series.map((k) => (
            <span key={k}>
              <i className={k} />
              {k === "copy_us" ? "Copy" : label(pair[k].file)}
            </span>
          ))}
        </div>
      </div>
      <svg
        width="100%"
        height="250"
        role="slider"
        tabIndex={0}
        aria-label={`Working set in MiB, ${unit[metric]}`}
        aria-valuemin={0}
        aria-valuemax={points.length - 1}
        aria-valuenow={pointIndex}
        aria-valuetext={`${mib(at.side)} MiB, ${precise(value(metric, at, "candidate"))} ${unit[metric]}`}
        onKeyDown={(e) => {
          const delta = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
          if (delta) {
            e.preventDefault();
            pick(points[Math.max(0, Math.min(points.length - 1, pointIndex + delta))].side);
          }
        }}
        onPointerMove={(e) => {
          const px = e.clientX - e.currentTarget.getBoundingClientRect().left;
          pick(points.reduce((near, p) => (Math.abs(x(p.side) - px) < Math.abs(x(near.side) - px) ? p : near)).side);
        }}
      >
        <text x={left} y={16}>
          {unit[metric]}
        </text>
        {[0, 1, 2, 3, 4].map((n) => (
          <g key={n}>
            <line className="ka-grid" x1={left} x2={right} y1={y(n * tick)} y2={y(n * tick)} />
            <text x={left - 10} y={y(n * tick) + 4} textAnchor="end">
              {Number((n * tick).toPrecision(4))}
            </text>
          </g>
        ))}
        {axis.map(
          (s, i) =>
            (width > 470 || i % 2 === 0) && (
              <text key={s} x={x(s)} y={bottom + 25} textAnchor="middle">
                {mib(s)} MiB
              </text>
            ),
        )}
        {step && stepX && width > 520 && stepX > 290 && stepX < right - 114 && (
          <g>
            <line x1={stepX} x2={stepX} y1="4" y2={bottom} className="ka-step" />
            <text x={stepX - 11} y={16} textAnchor="end">
              Before rise
            </text>
            <text x={stepX + 11} y={16}>
              Cost ×{step.times.toFixed(2)}
            </text>
          </g>
        )}
        {points.map((p, i) => {
          const q = points[i - 1];
          if (!q || q.verdict !== p.verdict || p.verdict === "overlap") return null;
          return (
            <polygon key={p.side} className={p.verdict} points={`${xy(q, "base")} ${xy(p, "base")} ${xy(p, "candidate")} ${xy(q, "candidate")}`} />
          );
        })}
        {(["copy_us", "base", "candidate"] as Series[]).map((k) => (
          <polyline key={k} className={k} points={points.map((p) => xy(p, k)).join(" ")} />
        ))}
        <line className="ka-cursor" x1={x(at.side)} x2={x(at.side)} y1={top} y2={bottom} />
        {points.map((p) => (
          <circle key={p.side} cx={x(p.side)} cy={y(value(metric, p, "candidate"))} r={at === p ? 5 : 3} />
        ))}
        <circle className="base" cx={x(at.side)} cy={y(value(metric, at, "base"))} r={4} />
      </svg>
      <div className="ka-samples">
        <span>
          {at.side} × {at.side}
        </span>
        {series.map((k) => (
          <span key={k}>
            {k === "base" ? "Base" : k === "candidate" ? "Edit" : "Copy"} <b>{precise(value(metric, at, k))}</b>
          </span>
        ))}
        <span>{unit[metric]}</span>
      </div>
      <div className="ka-row dp-quiet">
        <span>
          {entry.wins} faster · {points.length - entry.wins - entry.losses} inconclusive · {entry.losses} slower
        </span>
        <span>
          Median of {pair.runs} runs · {at.repeats} launches per run
        </span>
      </div>
    </div>
  );
}

/** The rows retain their own controls. Comparing across unpaired runs would
 * assign driver or clock differences to the source edit. */
function Comparisons({
  pairs,
  pair,
  entry,
  at,
  choose,
}: {
  pairs: Pair[];
  pair: Pair;
  entry: Entry;
  at: Point;
  choose: (item: Pair, side: number) => void;
}) {
  const rows = pairs.filter(
    (item) =>
      item.chip === pair.chip &&
      item.sides.join() === pair.sides.join() &&
      item.kernels.some((k) => k.name === entry.name) &&
      (item === pair || (item.complete && item.verdict !== "rejected")),
  );
  const visible = rows.slice(0, 5);
  if (!visible.includes(pair)) visible[visible.length - 1] = pair;
  return (
    <div className="ka-matrix" aria-label="Speedup by edit and size">
      {visible.map((item) => {
        const k = item.kernels.find((k) => k.name === entry.name)!;
        const title = `${label(item.base.file)} → ${label(item.candidate.file)}`;
        return (
          <div key={recordKey(item)} className="ka-matrix-row">
            <button
              className="ka-revision"
              type="button"
              aria-pressed={item === pair}
              title={`${title} · ${item.measured}`}
              onClick={() => choose(item, at.side)}
            >
              {title}
            </button>
            <div className="ka-strip" aria-label={title}>
              {item.sides.map((side, i) => {
                const p = k.points[i];
                const text = p ? `${title} · ${side}² · ${p.ratio.toFixed(3)}× · ${p.verdict === "overlap" ? "inconclusive" : p.verdict}` : "Pending";
                return (
                  <button
                    type="button"
                    key={side}
                    disabled={!p}
                    data-picked={item === pair && side === at.side}
                    data-verdict={p?.verdict}
                    title={text}
                    aria-label={text}
                    onClick={() => choose(item, side)}
                  >
                    <i style={{ opacity: !p || p.verdict === "overlap" ? 1 : Math.min(1, 0.46 + Math.abs(Math.log2(p.ratio)) / 2) }} />
                  </button>
                );
              })}
            </div>
            <span className="mono" data-status={k.verdict}>
              {k.points.find((p) => p.side === at.side)?.ratio.toFixed(2) ?? "–"}×
            </span>
          </div>
        );
      })}
    </div>
  );
}

function Profile({ entry, pair }: { entry: Entry; pair: Pair }) {
  const a = entry.base.counters,
    b = entry.candidate.counters;
  return (
    <section className="ka-profile" aria-label="Hardware counters">
      <div className="ka-row">
        <h3>
          <ScanLine /> Hardware counters
        </h3>
        <span className="dp-quiet">
          {a && b ? `Nsight Compute · ${pair.sides[pair.sides.length - 1]}² · separate launches` : pair.profile_error || "No profile recorded"}
        </span>
      </div>
      {a && b && (
        <>
          <div className="ka-bars">
            {(
              [
                ["dram", "DRAM"],
                ["l2", "L2"],
                ["sm", "SM"],
                ["occupancy", "Occupancy"],
              ] as const
            ).map(([key, name]) => (
              <div key={key}>
                <div className="ka-row">
                  {name}
                  <span>
                    {a[key].toFixed(1)} → <b>{b[key].toFixed(1)}%</b>
                  </span>
                </div>
                <div className="ka-bar">
                  <i style={{ width: `${Math.min(a[key], 100)}%` }} />
                </div>
                <div className="ka-bar">
                  <i className="candidate" style={{ width: `${Math.min(b[key], 100)}%` }} />
                </div>
              </div>
            ))}
          </div>
          <div className="ka-row">
            <span>Shared load bank conflicts</span>
            <span className="mono">
              {count(a.conflicts)} → <b>{count(b.conflicts)}</b>
            </span>
          </div>
        </>
      )}
      <div className="ka-row dp-quiet">
        <span>
          Shared bytes / block{" "}
          <b>
            {entry.base.shared} → {entry.candidate.shared}
          </b>
        </span>
        <span>
          Registers / thread{" "}
          <b>
            {entry.base.registers} → {entry.candidate.registers}
          </b>
        </span>
        <span>{entry.base.sass === entry.candidate.sass ? "Same disassembly" : "Disassembly changed"}</span>
      </div>
    </section>
  );
}

function SystemEstimate({ pair, entry, at, work, change }: { pair: Pair; entry: Entry; at: Point; work: Workload; change: (w: Workload) => void }) {
  const model = estimate(pair, entry, at, work);
  const scope = entry.step || work.scope === "all" ? work.scope : "selected";
  const clamp = (x: number) => Math.max(0, Math.min(1e6, Math.round(x) || 0));
  return (
    <details className="ka-system">
      <summary>
        <span>Serial workload estimate</span>
        {model && (
          <span className="mono">
            {precise(model.base)} → {precise(model.edit)} µs · {(model.base / model.edit).toFixed(2)}×
          </span>
        )}
      </summary>
      <div className="ka-run">
        <select aria-label="Workload sizes" value={scope} onChange={(e) => change({ ...work, scope: e.target.value as Scope })}>
          <option value="selected">Selected size</option>
          {entry.step && <option value="small">Before rise</option>}
          {entry.step && <option value="large">After rise</option>}
          <option value="all">All sizes</option>
        </select>
        {pair.kernels.map((k) => (
          <label key={k.name}>
            {k.name} ×
            <input
              type="number"
              min={0}
              max={1000000}
              value={work.calls[k.name] ?? 1}
              onChange={(e) => change({ ...work, calls: { ...work.calls, [k.name]: clamp(e.target.valueAsNumber) } })}
            />
          </label>
        ))}
        <label>
          Other µs
          <input type="number" min={0} max={1000000} value={work.other} onChange={(e) => change({ ...work, other: clamp(e.target.valueAsNumber) })} />
        </label>
      </div>
      {model ? (
        <>
          <div className="ka-bars ka-model">
            <div className="ka-bar">
              <i style={{ width: `${(100 * model.base) / Math.max(model.base, model.edit)}%` }} />
            </div>
            <div className="ka-bar">
              <i className="candidate" style={{ width: `${(100 * model.edit) / Math.max(model.base, model.edit)}%` }} />
            </div>
          </div>
          <p>
            Calls per size × {model.sizes.length} sizes, plus fixed time once. The observed extremes give {model.lower.toFixed(3)}–
            {model.upper.toFixed(3)}×. Assumes no overlap or interaction between launches.
          </p>
        </>
      ) : (
        <p>Add calls or fixed work to estimate elapsed time.</p>
      )}
    </details>
  );
}

interface Props {
  pairs: Pair[];
  pipelines?: Pipeline[];
  systems?: SystemData[];
  experiments?: Experiment[];
  gpu?: import("./ade/model").Gpu;
  failure?: string;
  running?: boolean;
  canReplay?: boolean;
  showPairs?: boolean;
  header?: ReactNode;
  replay?: ReactNode;
  action?: ReactNode;
  onLine?: (pair: Pair | Pipeline, file: string, line: number) => void;
  onDraft?: (text: string) => void;
}

export function KernelLab({
  pairs,
  pipelines = [],
  experiments = [],
  systems,
  gpu,
  failure,
  running,
  canReplay,
  showPairs,
  header,
  replay,
  action,
  onLine,
  onDraft,
}: Props) {
  const [page, setPage] = useState<"mega" | "pair">(showPairs ? "pair" : "mega");
  const mega = page === "mega" && (!!experiments.length || canReplay || !!failure || running);
  const [key, setKey] = useState("");
  const [name, setName] = useState("");
  const [side, pick] = useState(0);
  const pair = pairs.find((item) => recordKey(item) === key) ?? pairs[0];
  const entry = pair?.kernels.find((k) => k.name === name) ?? pair?.kernels[0];
  const worst = entry?.points.filter((p) => p.verdict === "slower").sort((a, b) => a.ratio - b.ratio)[0];
  const at = entry?.points.find((p) => p.side === side) ?? worst ?? entry?.points[entry.points.length - 1];
  const [work, change] = useState<Workload>({ scope: "selected", calls: {}, other: 0 });
  const scenario = pair && at && estimate(pair, entry, at, work);
  const [notes, setNotes] = useState(false);
  const done = pair?.kernels.reduce((n, k) => n + k.points.length, 0);
  const prompt = pair && entry ? [iteration(pair, entry, at), scenario && scenario.description].filter(Boolean).join("\n") : "";
  if (mega)
    return (
      <SystemBoard
        gpu={gpu}
        experiments={experiments.map((e) => ({
          ...e,
          evidence: systems?.find((sys) => sys.chip === e.chip.name && sys.arch === e.arch && sys.program.sha256 === e.digest),
        }))}
        running={running}
        failure={failure}
        onPair={
          pairs.length || action
            ? (e) => {
                const match = pairs.find((p) => e?.source === p.source && e?.at === p.at);
                setKey(match ? recordKey(match) : "");
                setPage("pair");
              }
            : undefined
        }
        onDraft={onDraft}
        onLine={
          onLine &&
          ((e, f, n) => {
            const r = [...pipelines, ...pairs].find((p) => p.source === e.source && p.at === e.at);
            if (r) onLine(r, f, n);
          })
        }
        replay={replay}
        header={header}
      />
    );
  return (
    <section className="ka" aria-label="Kernel ADE">
      <header className="ka-row">
        <h1>Kernel ADE</h1>
        {experiments.length > 0 && (
          <div className="ka-tabs">
            <button aria-pressed={false} onClick={() => setPage("mega")}>
              System ADE
            </button>
            <button aria-pressed={true} onClick={() => setPage("pair")}>
              Kernel pairs
            </button>
          </div>
        )}
        {pair && (
          <span className="ka-device">
            <Cpu />
            {pair.chip}
          </span>
        )}
        {header}
        {!pipelines.length && replay}
        {action}
      </header>
      {!pair ? (
        <p>Compare two CUDA files to see which kernels changed and where the edit pays off.</p>
      ) : (
        <>
          <div className="ka-row ka-history">
            <select
              value={recordKey(pair)}
              aria-label="Comparison history"
              onChange={(e) => {
                setKey(e.target.value);
                pick(0);
                change({ scope: "selected", calls: {}, other: 0 });
              }}
            >
              {pairs.map((item) => (
                <option key={recordKey(item)} value={recordKey(item)}>
                  {label(item.base.file)} → {label(item.candidate.file)} · {item.chip} · {item.measured.slice(0, 19).replace("T", " ")} UTC{" "}
                  {item.branch && " · " + item.branch}
                </option>
              ))}
            </select>
            <strong data-status={pair.verdict}>
              {pair.complete ? pair.verdict : `${done} / ${pair.sides.length * pair.kernels.length} points · incomplete`}
            </strong>
            {onDraft && (
              <button type="button" className="dp-ask" onClick={() => onDraft(prompt)}>
                <MessagesSquare /> Draft next iteration
              </button>
            )}
          </div>
          {!pair.current && <p className="dp-warn">The project files differ or are missing. Showing the saved comparison.</p>}
          <div className="ka-impact">
            <div>
              {entry.links.map((link) => (
                <button
                  key={link.symbol}
                  className="ka-link"
                  disabled={!pair.current || !onLine}
                  onClick={() => onLine?.(pair, pair[link.side].file, link.line)}
                  title={link.code}
                >
                  <GitFork />
                  {link.symbol}
                  <span>
                    {label(pair[link.side].file)}:{link.line}
                  </span>
                </button>
              ))}
              {!entry.links.length && <span>Build change without a source anchor</span>}
            </div>
            <ArrowRight />
            <div className="ka-entries">
              {pair.kernels.map((k) => (
                <button type="button" key={k.name} aria-pressed={entry === k} onClick={() => setName(k.name)}>
                  {k.name}
                </button>
              ))}
            </div>
            {pair.skipped.length > 0 && (
              <span className="dp-quiet" title={pair.skipped.join(", ")}>
                {pair.skipped.length} skipped
              </span>
            )}
          </div>
          {entry.failed && <p className="dp-bad">Rejected · {entry.failed}</p>}
          {at && !entry.failed && (
            <>
              <div className="ka-metrics">
                <div>
                  <span>Base / edit · {mib(at.side)} MiB</span>
                  <strong data-status={at.verdict}>{at.ratio.toFixed(2)}×</strong>
                  <span>
                    {at.verdict === "overlap" ? "No clear difference" : at.verdict === "faster" ? "Faster beyond spread" : "Slower beyond spread"}
                  </span>
                </div>
                <div>
                  <span>Effective bandwidth</span>
                  <strong>
                    {count(Math.round(value("Bandwidth", at, "candidate")))} <small>GB/s</small>
                  </strong>
                  <span>Input + output bytes</span>
                </div>
                <div>
                  <span>Time / plain copy</span>
                  <strong>{(median(at.candidate) / median(at.copy_us)).toFixed(2)}×</strong>
                  <span>{precise(median(at.candidate))} µs per launch</span>
                </div>
              </div>
              <Plot pair={pair} entry={entry} at={at} pick={pick} />
              <Comparisons
                pairs={pairs}
                pair={pair}
                entry={entry}
                at={at}
                choose={(item, size) => {
                  setKey(recordKey(item));
                  pick(size);
                }}
              />
            </>
          )}
          {at && pair.complete && pair.verdict !== "rejected" && <SystemEstimate pair={pair} entry={entry} at={at} work={work} change={change} />}
          <Profile entry={entry} pair={pair} />
          <details>
            <summary>
              Source and checks · {entry.failed ? "output mismatch" : `${entry.points.length} sizes matched`} · {pair.runs} runs
            </summary>
            {entry.links.map((link) => (
              <p key={link.symbol} className="mono">
                {pair[link.side].file}:{link.line} · {link.code} · {entry.name} at line {link.call}
              </p>
            ))}
            <p>
              {pair.skipped.length ? `Skipped ${pair.skipped.join(", ")}. ` : ""}Exact output agreement with the baseline is checked before timing
              each size. Green and red require disjoint run ranges and a median ratio above 1.03× in either direction.
            </p>
            {at && (
              <p>
                Selected launch ranges in µs · base {Math.min(...at.base).toFixed(3)}–{Math.max(...at.base).toFixed(3)} · edit{" "}
                {Math.min(...at.candidate).toFixed(3)}–{Math.max(...at.candidate).toFixed(3)}
              </p>
            )}
            <p>
              DRAM, L2 and SM show throughput relative to sustained peak. Occupancy shows active warps relative to peak. A rise in cost alone cannot
              identify a cache boundary.
            </p>
            <p>
              {Object.entries(pair.environment)
                .map(([k, v]) => `${k} ${v}`)
                .join(" · ")}
            </p>
            <p className="mono">
              {pair.source} · {pair.base.sha256.slice(0, 12)} → {pair.candidate.sha256.slice(0, 12)}
            </p>
          </details>
          {!onDraft && (
            <>
              <button className="dp-add" onClick={() => setNotes(!notes)}>
                <MessagesSquare /> Next iteration
              </button>
              {notes && <pre>{prompt}</pre>}
            </>
          )}
        </>
      )}
    </section>
  );
}
