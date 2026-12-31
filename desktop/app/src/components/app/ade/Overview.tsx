import { memo, useLayoutEffect, useRef, type KeyboardEvent, type ReactNode } from "react";
import { ExperimentFigure } from "./ExperimentLayout";
import { fmt, kb, mb, occupancy, short, us, workLabel, type Selection } from "./model";

/** Round ratios to read the plot by, as many as stand apart from 1× and from each other. */
const ROUND = [0.25, 0.5, 0.6, 0.7, 0.8, 0.85, 0.9, 0.95, 1.05, 1.1, 1.2, 1.5, 2, 2.5, 3, 4, 6, 8];
function ticksOf(low: number, high: number, y: (v: number) => number) {
  const kept = [1];
  for (const r of [...ROUND].sort((a, b) => Math.abs(Math.log2(b)) - Math.abs(Math.log2(a)))) {
    const v = Math.log2(r);
    if (v >= low && v <= high && kept.every((k) => Math.abs(y(Math.log2(k)) - y(v)) >= 30)) kept.push(r);
  }
  return kept;
}

const TALL = 176,
  HEAD = 32;
export function Sweep({ s, pick, over, onOver }: { s: Selection; pick: (idx: number) => void; over?: number; onOver?: (idx?: number) => void }) {
  const { e, points, i, c, b, ref, field, timingRef } = s;
  const barList = useRef<HTMLDivElement>(null);
  const log = Math.log2,
    margin = log(1 + e.margin);
  // The medians and the margin set the scale; one run far off does not flatten the rest.
  const values = points.map((p) => log(p.ratio));
  const high = Math.max(margin * 1.6, ...values.map((v) => v * 1.08)),
    low = Math.min(-margin * 1.6, ...values.map((v) => v * 1.08));
  const y = (v: number) => HEAD + ((high - Math.max(low, Math.min(high, v))) / (high - low)) * (TALL - HEAD - 8);
  const ranges: { start: number; span: number; fit: boolean }[] = [];
  if (e.chip.l2)
    for (const p of points) {
      const fit = c.footprint[p.i] <= e.chip.l2,
        last = ranges[ranges.length - 1];
      if (last && last.fit === fit) last.span++;
      else ranges.push({ start: p.i, span: 1, fit });
    }
  function keys(event: KeyboardEvent) {
    const idx = ({ ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: points.length - 1 } as Record<string, number>)[event.key];
    if (idx == null) return;
    event.preventDefault();
    const next = Math.max(0, Math.min(points.length - 1, idx));
    pick(next);
    barList.current?.querySelectorAll("button")[next]?.focus({ preventScroll: true });
  }
  const columns = { gridTemplateColumns: "repeat(" + points.length + ", minmax(0,1fr))" };
  const stride = 2;
  const kinds = (["faster", "slower", "even", "unclear"] as const).filter((k) => s.tally[k]);
  return (
    <ExperimentFigure
      title="By size"
      subtitle={
        <>
          <span data-ref={timingRef()}>
            {short(b.label)} time ÷ {short(c.label)} time · the bar is how far the runs reach
          </span>
          <span className="ade-tally" data-ref={ref("margin", "Even: all runs of both stay within " + fmt(e.margin * 100) + "%. Unclear: the runs lie too far apart to say.")}>
            {kinds.map((k) => (
              <span key={k}>
                <i data-verdict={k} />
                <b>{s.tally[k]}</b> {k}
                {k === "even" && ", within " + fmt(e.margin * 100) + "%"}
              </span>
            ))}
          </span>
        </>
      }
    >
      <div className="ade-sweep" style={{ height: TALL + 36 }} onKeyDown={keys} onPointerLeave={() => onOver?.()}>
        {ranges.length > 0 && (
          <div className="ade-brackets" style={{ ...columns, height: TALL }}>
            {ranges.map((r) => (
              <div
                key={r.start}
                data-fit={r.fit}
                style={{ gridColumn: r.start + 1 + " / span " + r.span }}
                data-ref={field("variants." + s.cand + ".footprint", "Derived · working set ≤ $.chip.l2 (rated)")}
              >
                {r.span / points.length >= 0.13 ? (r.fit ? "Working set fits in L2" : "Exceeds " + mb(e.chip.l2!) + " L2") : ""}
              </div>
            ))}
          </div>
        )}
        {ticksOf(low, high, y).map((r) => (
          <span key={r} className="ade-tick" data-one={r === 1} data-ref={timingRef()} style={{ top: y(log(r)) }}>
            {r}×
          </span>
        ))}
        <div className="ade-even" style={{ top: y(margin), height: y(-margin) - y(margin) }} />
        <div ref={barList} className="ade-bars" role="group" aria-label="Size" style={columns}>
          {points.map((p) => (
            <button
              key={p.n}
              tabIndex={p.i === i ? 0 : -1}
              aria-pressed={p.i === i}
              data-over={p.i === over}
              data-verdict={p.verdict}
              aria-label={p.n + "² · " + p.ratio.toFixed(2) + "× · " + p.verdict}
              onClick={() => pick(p.i)}
              onPointerEnter={(ev) => {
                onOver?.(p.i);
                if (ev.buttons === 1) pick(p.i);
              }}
              data-ref={timingRef(
                p.i,
                p.n +
                  "² · " +
                  p.ratio.toFixed(3) +
                  "× · " +
                  p.verdict +
                  "\n" +
                  us(s.samples[s.base][p.i][0]) +
                  " → " +
                  us(s.samples[s.cand][p.i][0]) +
                  " µs · runs reach " +
                  p.low.toFixed(2) +
                  "–" +
                  p.high.toFixed(2) +
                  "×",
              )}
            >
              <b style={{ top: Math.min(y(0), y(log(p.ratio))), height: Math.abs(y(0) - y(log(p.ratio))) }} />
              <i style={{ top: y(log(p.high)), height: Math.max(2, y(log(p.low)) - y(log(p.high))) }} />
              <em style={{ top: y(log(p.ratio)) }} />
              <span data-ref={ref("sweep[" + p.i + "]")}>{p.i === i || (p.i % stride === 0 && Math.abs(i - p.i) > 1) ? p.n + "²" : ""}</span>
            </button>
          ))}
        </div>
      </div>
    </ExperimentFigure>
  );
}

/** One cell per SM. Group equal cells in paths so a size change updates
 * only a few DOM nodes. The distribution is an even-spread model. */
const Residency = memo(function Residency({ sms, per, grid, work }: { sms: number; per: number; grid: number; work: number }) {
  const cols = Math.ceil(Math.sqrt(sms * 3)),
    rows = Math.ceil(sms / cols);
  const resident = Math.min(grid, sms * per);
  const active = Math.min(work, resident);
  const extra = work > grid ? work % grid : 0;
  const layers = new Map<number, string>();
  const spread = (n: number, j: number) => Math.floor(n / sms) + (j < n % sms ? 1 : 0);
  let cells = "",
    idle = "",
    tail = "";
  for (let j = 0; j < sms; j++) {
    const x = (j % cols) * 10,
      y = Math.floor(j / cols) * 10;
    const busy = spread(active, j),
      held = spread(resident, j);
    const square = "M" + (x + 1) + " " + y + "h6q1 0 1 1v6q0 1 -1 1h-6q-1 0 -1 -1v-6q0 -1 1 -1Z";
    cells += square;
    if (busy) layers.set(busy, (layers.get(busy) || "") + square);
    if (held > busy) idle += "M" + (x + 0.6) + " " + (y + 0.6) + "h6.8v6.8h-6.8Z";
    if (spread(extra, j)) tail += "M" + (x + 4) + " " + (y + 4) + "h0.01";
  }
  return (
    <svg
      className="ade-residency"
      viewBox={"0 0 " + (cols * 10 - 2) + " " + (rows * 10 - 2)}
      data-cells={sms}
      role="img"
      aria-label={"Modeled residency on " + sms + " SMs. " + active + " working, " + (resident - active) + " idle, " + extra + " with extra work."}
    >
      <path d={cells} fill="var(--plate)" />
      {[...layers].map(([n, d]) => (
        <path key={n} d={d} fill="currentColor" fillOpacity={n / per} />
      ))}
      {idle && <path d={idle} stroke="currentColor" fill="none" strokeWidth="1" vectorEffect="non-scaling-stroke" />}
      {tail && <path d={tail} stroke="var(--sheet)" strokeWidth="3" strokeLinecap="square" vectorEffect="non-scaling-stroke" />}
    </svg>
  );
});

// The surrounding source tooltip retains the complete launch and work details.
function FitLine({ children, compact }: { children: ReactNode; compact?: string }) {
  return (
    <span className="ade-fit">
      <span>{children}</span>
      {compact && <span>{compact}</span>}
    </span>
  );
}

function useLaneLabels() {
  const lanes = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const lines = Array.from(lanes.current!.querySelectorAll<HTMLElement>(".ade-fit"), (line) => ({
      line,
      choices: Array.from(line.children) as HTMLElement[],
    }));
    // Batch reads between two writes. Measure the actual font, including
    // tabular digits, after a resize, a font swap or a selection change.
    function fit() {
      for (const { choices } of lines) for (const node of choices) node.hidden = false;
      const visible = lines.map(({ line, choices }) => {
        const width = line.getBoundingClientRect().width;
        return choices.find((node) => node.getBoundingClientRect().width <= width);
      });
      lines.forEach(({ choices }, i) => {
        for (const node of choices) node.hidden = node !== visible[i];
      });
    }
    fit();
    const observer = new ResizeObserver(fit);
    for (const { line } of lines) observer.observe(line);
    document.fonts.addEventListener("loadingdone", fit);
    return () => {
      observer.disconnect();
      document.fonts.removeEventListener("loadingdone", fit);
    };
  });
  return lanes;
}

function Lane({ s, id }: { s: Selection; id: string }) {
  const { e, i, variants, value, field, timingRef, base, cand } = s;
  const v = variants[id],
    name = "variants." + id + ".",
    count = v.launches.length;
  const cooperative = v.launches.some((l) => l.cooperative);
  return (
    <div className="ade-lane" data-candidate={id === cand}>
      <div className="ade-runtime" data-ref={timingRef(i, v.label + " · median (µs)")}>
        <strong title={v.label}>{short(v.label, 18)}</strong>
        <b>
          {us(value(id))}
          <small> µs</small>
        </b>
        <div className="ade-meter">
          <i style={{ width: (100 * value(id)) / Math.max(value(base), value(cand)) + "%" }} />
        </div>
      </div>
      <div className="ade-launches" data-ref={field(name + "launches", "Launch count · " + count + (cooperative ? " · cooperative" : ""))}>
        <span>CPU</span>
        <div>
          <span>
            {count} launch{count === 1 ? "" : "es"}
          </span>
          <div className="ade-arrow">
            {v.launches.map((_, j) => (
              <i key={j} />
            ))}
          </div>
          {cooperative && <span className="ade-coop">Cooperative</span>}
        </div>
      </div>
      <div className="ade-device" data-single={count === 1 && v.launches[0].stages.length === 1}>
        {v.launches.map((l, j) => {
          const grid = l.grid[i],
            occ = occupancy(e.chip, l);
          const path = name + "launches[" + j + "]";
          const other = s.b.launches;
          const changed = (key: "regs" | "threads" | "smem") =>
            id === cand && l[key] !== (other.length === count ? other[j][key] : Math.max(...other.map((o) => o[key])));
          const labels = { threads: l.threads + " threads", regs: l.regs + " regs", smem: kb(l.smem) + " KiB smem" };
          const fields = (["threads", "regs", "smem"] as const).filter((k) => k === occ?.limit || changed(k));
          const strided = l.stages.some((stage) => stage.work[i] > grid);
          return (
            <div
              key={j}
              className="ade-launch"
              style={{ flexGrow: l.stages.length }}
              data-ref={field(
                path,
                l.kernel +
                  " · " +
                  l.regs +
                  " regs · " +
                  l.smem +
                  " B smem · " +
                  l.threads +
                  " threads · " +
                  grid +
                  " blocks" +
                  (occ
                    ? "\nDerived · min of threads, warps, blocks, regs (rounded per warp), smem + reserve from $.chip. Limited by " +
                      occ.limit +
                      ". " +
                      occ.warps +
                      " of " +
                      e.chip.warps +
                      " warps/SM."
                    : ""),
              )}
            >
              <header>
                <FitLine compact={occ && occ.per + "/SM"}>
                  {occ?.limit === "blocks" && "Block limit"}
                  {fields.map((k, m) => (
                    <span key={k}>
                      {m > 0 || occ?.limit === "blocks" ? " · " : ""}
                      <span data-changed={changed(k)}>{labels[k]}</span>
                    </span>
                  ))}
                  {occ && " → " + occ.per + "/SM"}
                  {strided && <span> · grid {grid}</span>}
                  {!occ && !fields.length && !strided && "Capacity unknown"}
                </FitLine>
              </header>
              <div className="ade-stages">
                {l.stages.map((stage, k) => {
                  const work = stage.work[i],
                    slots = occ?.slots;
                  const label = workLabel(grid, work, slots);
                  return (
                    <div
                      key={k}
                      className="ade-stage"
                      data-ref={field(
                        path + ".stages[" + k + "].work[" + i + "]",
                        stage.name +
                          " · " +
                          work +
                          " " +
                          stage.unit +
                          " across " +
                          grid +
                          " blocks. " +
                          label +
                          "\nDerived · grid[" +
                          i +
                          "] vs work[" +
                          i +
                          "]. Even spread assumed. Fill = working blocks ÷ slots per SM. This is not a placement trace.",
                      )}
                    >
                      <strong title={stage.name}>
                        <FitLine compact={stage.name.length > 10 ? stage.name.slice(0, 9) + "…" : undefined}>{stage.name}</FitLine>
                      </strong>
                      {e.chip.sms && occ?.per ? <Residency sms={e.chip.sms} per={occ.per} grid={grid} work={work} /> : null}
                      <FitLine compact={work !== grid ? work + " " + stage.unit : undefined}>
                        {work} {stage.unit}
                        {work !== grid && " on " + grid + " blocks"}
                      </FitLine>
                      <small data-unbalanced={grid > work || (grid < work && work % grid !== 0)}>
                        <FitLine compact={label.replace(" blocks ", " ").replace(/ of [0-9]+ slots$/, " slots")}>{label}</FitLine>
                      </small>
                      {k > 0 && <em data-ref={field(name + "barrier")}>{v.barrier || "Barrier"}</em>}
                    </div>
                  );
                })}
              </div>
            </div>
          );
        })}
      </div>
      <div className="ade-outlet">
        <div className="ade-arrow" />
      </div>
    </div>
  );
}

function Memory({ s, id, row }: { s: Selection; id: string; row: number }) {
  const { i, field } = s,
    v = s.variants[id],
    memory = s.e.chip.l2;
  const name = "variants." + id + ".";
  const exceeds = !!memory && v.footprint[i] > memory;
  return (
    <>
      <div
        className="ade-cache-row"
        data-exceeds={exceeds}
        data-candidate={id === s.cand}
        style={{ gridRow: row }}
        data-ref={field(
          name + "footprint[" + i + "]",
          "Derived working set · " + v.footprint[i] + " B" + (memory ? " ÷ " + memory + " B rated L2" : ""),
        )}
      >
        {memory && (
          <div className="ade-meter">
            <i style={{ width: Math.min(100, (v.footprint[i] / memory) * 100) + "%" }} />
          </div>
        )}
        <b>
          {mb(v.footprint[i])}
          {exceeds && " > L2"}
        </b>
      </div>
      <div
        className="ade-io"
        data-candidate={id === s.cand}
        style={{ gridRow: row }}
        data-ref={field(name + "bytes[" + i + "]", "Derived · logical reads + writes, not measured DRAM traffic")}
      >
        <b>{mb(v.bytes[i])}</b>
        <div className="ade-flow" style={{ height: (10 * v.bytes[i]) / Math.max(1, s.b.bytes[i], s.c.bytes[i]) + "px" }} />
        <small>ideal</small>
      </div>
    </>
  );
}

export const Device = memo(function Device({ s }: { s: Selection }) {
  const { chip } = s.e;
  const lanes = useLaneLabels();
  return (
    <ExperimentFigure
      title="What runs on the GPU"
      subtitle={
        <>
          <span data-ref={s.ref("chip", chip.source)}>
            {s.point.n}² · {chip.sms ? chip.sms + " SMs · one cell per SM · derived assuming even placement" : "residency unavailable"}
          </span>
          {chip.sms && (
            <span className="ade-key">
              <span>
                <i />
                working
              </span>
              <span>
                <i />
                resident, idle
              </span>
              <span>
                <i />
                does extra work
              </span>
            </span>
          )}
        </>
      }
    >
      <div className="ade-lanes" ref={lanes}>
        <div className="ade-cache" data-ref={s.ref("chip.l2", chip.source)}>
          L2{chip.l2 && <small>{mb(chip.l2)} rated</small>}
        </div>
        <div className="ade-dram" data-ref={s.ref("chip.dram", chip.source)}>
          HBM
          {chip.dram && (
            <small>
              {(chip.dram / 1e12).toFixed(1)} TB/s
              <br />
              rated
            </small>
          )}
        </div>
        <Lane s={s} id={s.base} />
        <Lane s={s} id={s.cand} />
        <Memory s={s} id={s.base} row={1} />
        <Memory s={s} id={s.cand} row={2} />
      </div>
    </ExperimentFigure>
  );
});
