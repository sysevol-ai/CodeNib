import { useLayoutEffect, useRef, useState } from "react";
import { ArrowUpRight, Braces, MessagesSquare } from "lucide-react";
import { median } from "@/lib/kernelPair";

import type { Control, Schedule, Mode, Trial, Pipeline } from "@/lib/pipeline";

const modes: Mode[] = ["eager", "graph"];
const schedules: Schedule[] = ["split", "fused", "matched", "persistent"];
const name = { split: "Separate", fused: "Fused", matched: "Capped grid", persistent: "Persistent" };
const modeName = { eager: "CuPy eager", graph: "CUDA Graph" };
const stageName: Record<string, string> = { residual: "Add", rms: "RMSNorm", transpose_stage: "Transpose", residual_rms: "Add + RMSNorm" };
const explanation = {
  split: "Four independent launches. The residual sum is written to a temporary array.",
  fused: "Add and the first RMSNorm share one launch. Transpose and the second RMSNorm run separately.",
  matched: "Same three kernels as Fused. Each uses the persistent grid size, isolating the effect of capping the grid.",
};
const bytes = (n: number) => (n / 2 ** 20).toFixed(1);
const duration = (trial: Trial, mode: Mode, key: Schedule) => median(trial[mode][key]).toFixed(2);
const status = { faster: "Faster", overlap: "Inconclusive", slower: "Slower" };

function SpeedPlot({ trials, base, index, select }: { trials: Trial[]; base: Control; index: number; select: (n: number) => void }) {
  const host = useRef<HTMLDivElement>(null);
  const [width, resize] = useState(800);
  useLayoutEffect(() => {
    const observer = new ResizeObserver(([item]) => resize(item.contentRect.width));
    observer.observe(host.current!);
    return () => observer.disconnect();
  }, []);
  const left = 61,
    right = width - 24,
    top = 19,
    bottom = 193;
  const values = trials.flatMap((t) => modes.map((m) => t.against[base][m].ratio));
  const step = Math.max(0.1, Math.ceil(Math.max(...values.map((x) => Math.abs(x - 1))) * 2.5) / 10);
  const lo = 1 - Math.max(1, Math.ceil((1 - Math.min(...values)) / step)) * step;
  const hi = 1 + Math.max(1, Math.ceil((Math.max(...values) - 1) / step)) * step;
  const x = (n: number) => left + ((right - left) * Math.log2(trials[n].side / 128)) / 5;
  const y = (value: number) => bottom - ((bottom - top) * (value - lo)) / (hi - lo);
  const trial = trials[index];
  return (
    <div ref={host} className="mk-plot">
      <svg
        width="100%"
        height={231}
        tabIndex={0}
        role="slider"
        aria-label="Matrix side in elements"
        aria-valuenow={index}
        aria-valuemin={0}
        aria-valuemax={trials.length - 1}
        aria-valuetext={String(trial.side)}
        onKeyDown={(e) => {
          if (!["ArrowRight", "ArrowLeft", "Home", "End"].includes(e.key)) return;
          e.preventDefault();
          select(
            e.key === "Home"
              ? 0
              : e.key === "End"
                ? trials.length - 1
                : Math.max(0, Math.min(trials.length - 1, index + (e.key === "ArrowLeft" ? -1 : 1))),
          );
        }}
        onPointerMove={(e) => {
          const px = e.clientX - e.currentTarget.getBoundingClientRect().left;
          select(trials.reduce((near, _, n) => (Math.abs(x(n) - px) < Math.abs(x(near) - px) ? n : near), 0));
        }}
      >
        {Array.from({ length: Math.round((hi - lo) / step) + 1 }, (_, i) => lo + i * step).map((v) => (
          <g key={v}>
            <line x1={left} x2={right} y1={y(v)} y2={y(v)} className={Math.abs(v - 1) < 0.001 ? "mk-parity" : "ka-grid"} />
            <text x={left - 12} y={y(v) + 4} textAnchor="end">
              {v.toFixed(1)}×
            </text>
          </g>
        ))}
        {trials.map((t, i) => (
          <g key={t.side}>
            <line x1={x(i)} x2={x(i)} y1={top} y2={bottom} className="mk-guide" />
            {Number.isInteger(Math.log2(t.side)) && (
              <text x={x(i)} y={bottom + 26} textAnchor="middle">
                {t.side}
              </text>
            )}
          </g>
        ))}
        {Array.from({ length: 101 }, (_, i) => (
          <line
            key={i}
            x1={left + ((right - left) * i) / 100}
            x2={left + ((right - left) * i) / 100}
            y1={bottom}
            y2={bottom + (i % 10 === 0 ? 8 : 3)}
            className="mk-tick"
          />
        ))}
        <line x1={x(index)} x2={x(index)} y1={top - 6} y2={bottom + 9} className="mk-cursor" />
        {modes.map((m) => (
          <g key={m} className={m}>
            <polyline points={trials.map((t, i) => `${x(i)},${y(t.against[base][m].ratio)}`).join(" ")} />
            {trials.map((t, i) => (
              <circle key={t.side} cx={x(i)} cy={y(t.against[base][m].ratio)} r={i === index ? 5 : 3} />
            ))}
          </g>
        ))}
      </svg>
    </div>
  );
}

/** One cell per block of capacity, grouped by SM count. This is the launch
 * envelope, not an observation of where a block was scheduled. */
function Capacity({ run, trial }: { run: Pipeline; trial: Trial }) {
  const total = run.sms * run.resident;
  return (
    <div className="mk-capacity">
      <div className="ka-row">
        <span>Cooperative grid</span>
        <b>
          {trial.blocks} / {total} blocks
        </b>
      </div>
      <svg
        width="100%"
        height={32}
        preserveAspectRatio="none"
        viewBox={`0 0 ${run.sms * 3} ${run.resident * 4}`}
        aria-label={`${trial.blocks} blocks launched`}
      >
        {Array.from({ length: total }, (_, n) => (
          <rect
            key={n}
            x={3 * (n % run.sms)}
            y={4 * Math.floor(n / run.sms)}
            width={2}
            height={3}
            fill={n < trial.blocks ? "var(--nib)" : "var(--line-strong)"}
          />
        ))}
      </svg>
      <span className="dp-quiet">
        {run.sms} SMs × {run.resident} resident blocks · capacity
      </span>
    </div>
  );
}

function PipelineRows({ run, trial, base, compare }: { run: Pipeline; trial: Trial; base: Control; compare: (b: Control) => void }) {
  return (
    <div className="mk-schedules">
      <div className="mk-lane mk-label">
        <span>Schedule</span>
        <span>Launch boundaries</span>
        <span>Eager · µs</span>
        <span>Graph · µs</span>
      </div>
      {schedules.map((k) => {
        const stages = run.stages[k];
        return (
          <button
            type="button"
            key={k}
            className="mk-lane"
            disabled={k === "persistent"}
            aria-pressed={base === k}
            data-persistent={k === "persistent"}
            onClick={() => k !== "persistent" && compare(k)}
          >
            <span>{name[k]}</span>
            <span className="mk-sequence">
              {stages.map((stage, i) => (
                <span
                  className="mk-stage"
                  key={i}
                  title={stage}
                  style={{ gridColumn: `span ${stage === "residual_rms" ? 2 : stage === "persistent_rms" ? 4 : 1}` }}
                >
                  {stage === "persistent_rms" ? (
                    <>
                      <span>Add + RMSNorm</span>
                      <span>Transpose</span>
                      <span>RMSNorm</span>
                    </>
                  ) : (
                    stageName[stage]
                  )}
                </span>
              ))}
            </span>
            {modes.map((m) => (
              <b key={m}>{duration(trial, m, k)}</b>
            ))}
          </button>
        );
      })}
      <p className="dp-quiet">{explanation[base]} Persistent uses one launch with two grid barriers.</p>
    </div>
  );
}

interface Props {
  runs: Pipeline[];
  run: Pipeline;
  onSelect: (run: Pipeline) => void;
  onDraft?: (text: string) => void;
  onOpen?: () => void;
}

export function Megakernel({ runs, run, onSelect, onDraft, onOpen }: Props) {
  const [index, select] = useState(3);
  const [base, compare] = useState<Control>("fused");
  const [notes, setNotes] = useState(false);
  const trial = run.trials[index];
  const device = run.resources.persistent_rms;
  const prompt = [
    `Investigate the persistent path in @${run.program.file} on ${run.chip}. Check SHA-256 ${run.program.sha256} against ${run.source} before editing.`,
    `At ${trial.side}² relative to ${name[base]}, ${modes.map((m) => modeName[m] + " " + duration(trial, m, base) + " → " + duration(trial, m, "persistent") + " µs (" + status[trial.against[base][m].verdict] + ")").join(", ")}.`,
    `Preserve the split, fused and capped-grid controls. Test one hypothesis about the grid, barriers or intermediate traffic. Keep both grid.sync calls uniform and recompute the residency cap after compilation.`,
    "Re-run python -m codenib.lens.pipeline --profile. Check FP64 reference error at every size, report both submission modes, and retain time distributions and any regressions.",
  ].join("\n");
  return (
    <div className="mk">
      <div className="ka-row mk-head">
        <div>
          <h2>Persistent megakernel</h2>
          <span className="dp-quiet">Residual add → RMSNorm → transpose → RMSNorm</span>
        </div>
        {onDraft ? (
          <button className="dp-ask" onClick={() => onDraft(prompt)}>
            <MessagesSquare /> Draft next iteration
          </button>
        ) : (
          <button className="dp-add" onClick={() => setNotes(!notes)}>
            <Braces /> Iteration brief
          </button>
        )}
      </div>
      {notes && <pre>{prompt}</pre>}
      {!run.current && <p className="dp-warn">The source is missing or has changed since this run.</p>}
      <div className="ka-metrics mk-readings">
        <div>
          <span>Matrix side · FP32</span>
          <strong>
            {trial.side} <small>×</small> {trial.side}
          </strong>
          <span>{trial.repeats} passes per sample</span>
        </div>
        {modes.map((m) => {
          const d = trial.against[base][m];
          return (
            <div key={m} className={m}>
              <span className="mk-legend">{modeName[m]}</span>
              <strong>{d.ratio.toFixed(2)}×</strong>
              <span data-status={d.verdict}>{status[d.verdict]}</span>
              <span> · {duration(trial, m, "persistent")} µs</span>
            </div>
          );
        })}
        <Capacity run={run} trial={trial} />
      </div>
      <div className="ka-row mk-title">
        <h3>Speedup over {name[base]}</h3>
        <div className="seg" role="group" aria-label="Reference schedule">
          {(["split", "fused", "matched"] as Control[]).map((k) => (
            <button type="button" aria-pressed={k === base} key={k} className={`seg-option ${base === k ? "is-on" : ""}`} onClick={() => compare(k)}>
              {name[k]}
            </button>
          ))}
        </div>
      </div>
      <SpeedPlot trials={run.trials} base={base} index={index} select={select} />
      <div className="mk-results">
        {modes.map((mode) => (
          <div key={mode}>
            <span>{modeName[mode]}</span>
            <div className="ka-strip">
              {run.trials.map((t, i) => (
                <button
                  key={t.side}
                  data-verdict={t.against[base][mode].verdict}
                  data-picked={index === i}
                  onClick={() => select(i)}
                  aria-label={`${modeName[mode]} ${t.side}² · ${status[t.against[base][mode].verdict]}`}
                >
                  <i />
                </button>
              ))}
            </div>
            <b>
              {run.trials.filter((t) => t.against[base][mode].verdict === "faster").length} / {run.trials.length} faster
            </b>
          </div>
        ))}
      </div>
      <PipelineRows run={run} trial={trial} base={base} compare={compare} />
      {runs.length > 1 && (
        <div className="mk-history">
          <div className="mk-lane mk-label">
            <span>{trial.side}²</span>
            <span>Run · speedup over {name[base]}</span>
            <span>Eager</span>
            <span>Graph</span>
          </div>
          {runs.map((item) => (
            <button
              key={JSON.stringify([item.at, item.source])}
              className="mk-lane"
              aria-pressed={item === run}
              title={[item.branch, item.source, item.program.sha256].filter(Boolean).join(" · ")}
              onClick={() => onSelect(item)}
            >
              <span>{item.measured.slice(11, 19)} UTC</span>
              <span>{item.measured.slice(0, 10)} · {item.chip} · {item.program.sha256.slice(0, 8)} {item.branch}</span>
              {modes.map((m) => (
                <b key={m}>{item.trials[index].against[base][m].ratio.toFixed(2)}×</b>
              ))}
            </button>
          ))}
        </div>
      )}
      <div className="ka-row mk-hardware">
        <h3>Hardware counters</h3>
        <span className="dp-quiet">Nsight Compute · 4096² · separate replay</span>
      </div>
      {run.profile_error ? (
        <p className="dp-warn">{run.profile_error}</p>
      ) : (
        <div className="mk-table">
          <div>
            <span>Launch</span>
            <span>Regs / thread</span>
            <span>Active warps</span>
            <span>DRAM read</span>
            <span>DRAM write</span>
          </div>
          {([base, "persistent"] as Schedule[]).map((k) =>
            run.counters[k]?.map((c, i) => {
              const stage = run.stages[k][i];
              return (
                <div key={k + i} data-persistent={k === "persistent"}>
                  <span>{stage}</span>
                  <b>{run.resources[stage].registers}</b>
                  <b>{c.active.toFixed(1)}%</b>
                  <b>{bytes(c.read)} MiB</b>
                  <b>{bytes(c.write)} MiB</b>
                </div>
              );
            }),
          )}
          {!run.counters.persistent && <p>No counters recorded.</p>}
        </div>
      )}
      <div className="ka-row mk-footer">
        <span>
          {device.registers} registers / thread · {device.shared} shared bytes / block · {device.local} local bytes / thread
        </span>
        <button disabled={!onOpen || !run.current} onClick={onOpen}>
          {run.program.file}
          {onOpen && <ArrowUpRight />}
        </button>
      </div>
      <details>
        <summary>
          Measurement protocol · {run.runs} samples · maximum absolute error {Math.max(...run.trials.map((t) => t.error)).toExponential(2)}
        </summary>
        <p>
          Each point times the full chain on a CUDA stream. Eager includes gaps between CuPy submissions. Graph replays one captured chain per pass.
          Green or red requires disjoint observed ranges and a median ratio beyond 1.03× in either direction. Grey is inconclusive.
        </p>
        <p>
          The two grid barriers make intermediate arrays visible to every block. Reported DRAM bytes cover all traffic of each profiled launch. They
          do not isolate temporary arrays or time the barriers.
        </p>
        <p>
          All four schedules were checked at each size against a float64 array calculation. Absolute error limit 2e−5. Source SHA-256{" "}
          {run.program.sha256}.
        </p>
        <p>{Object.values(run.environment).join(" · ")}</p>
        <p>{run.measured} · {run.source} {run.branch}</p>
      </details>
    </div>
  );
}
