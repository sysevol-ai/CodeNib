import { useRef, type KeyboardEvent } from "react";
import { ExperimentFigure } from "./ExperimentLayout";
import { kb, mb, occupancy, short, us, workLabel, type Selection } from "./model";

export function Sweep({ s, pick }: { s: Selection; pick: (idx: number) => void }) {
  const { e, points, i, c, b, ref, field, timingRef } = s;
  const barList = useRef<HTMLDivElement>(null);
  const top = Math.max(0, ...points.map((p) => p.ratio - 1)),
    bottom = Math.max(0, ...points.map((p) => 1 - p.ratio));
  const scale = 68 / (top + bottom || 1),
    zero = 16 + scale * top;
  const far = top >= bottom ? top : -bottom;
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
  return (
    <ExperimentFigure
      title="Speedup by size"
      subtitle={
        <span data-ref={timingRef()}>
          {short(c.label)} over {short(b.label)} · higher is faster · dashed bars are inconclusive
        </span>
      }
    >
      <div className="ade-sweep" onKeyDown={keys}>
        {ranges.length > 0 && (
          <div className="ade-brackets" style={columns}>
            {ranges.map((r) => (
              <div
                key={r.start}
                style={{ gridColumn: r.start + 1 + " / span " + r.span }}
                data-ref={field("variants." + s.cand + ".footprint", "Derived · working set ≤ $.chip.l2 (rated)")}
              >
                {r.span / points.length >= 0.13 ? (r.fit ? "Fits in L2" : "Exceeds L2") : ""}
              </div>
            ))}
          </div>
        )}
        <span className="ade-parity" data-ref={timingRef()} style={{ top: zero }}>
          1×
        </span>
        {Math.abs(far * scale) >= 16 && (
          <span className="ade-parity ade-end" data-ref={timingRef()} style={{ top: zero - far * scale + (ranges.length ? 28 : 0) }}>
            {(1 + far).toFixed(2)}×
          </span>
        )}
        <div ref={barList} className="ade-bars" role="group" aria-label="Size" style={columns}>
          {points.map((p) => {
            const h = Math.max(3, Math.abs(p.ratio - 1) * scale);
            return (
              <button
                key={p.n}
                tabIndex={p.i === i ? 0 : -1}
                aria-pressed={p.i === i}
                aria-label={p.n + "² · " + p.ratio.toFixed(2) + "× · " + p.verdict}
                onPointerMove={(ev) =>
                  ev.currentTarget.parentElement?.style.setProperty("--cross", ev.clientY - ev.currentTarget.getBoundingClientRect().y + "px")
                }
                onClick={() => pick(p.i)}
                onPointerEnter={(ev) => {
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
                    " ÷ " +
                    us(s.samples[s.cand][p.i][0]) +
                    " µs",
                )}
              >
                <i style={{ top: zero }} />
                <b data-open={p.verdict === "inconclusive"} style={{ height: h, top: p.ratio >= 1 ? zero - h : zero }} />
                {p.i === i && <em style={{ top: p.ratio >= 1 ? zero - h - 18 : zero + h }}>{p.ratio.toFixed(2)}×</em>}
                <span className={Math.abs(i - p.i) === 1 ? "ade-neighbor" : undefined} data-ref={ref("sweep[" + p.i + "]")}>
                  {p.i === i || p.i % stride === 0 || p.i === points.length - 1 ? p.n : ""}
                </span>
              </button>
            );
          })}
        </div>
      </div>
    </ExperimentFigure>
  );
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
        <b>{us(value(id))} µs</b>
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
      <div className="ade-device">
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
                          "]. Fill = busy blocks ÷ " +
                          (slots ? "resident slots (blocks/SM × SMs)" : "grid") +
                          ", capped at one wave.",
                      )}
                    >
                      <strong title={stage.name}>{short(stage.name)}</strong>
                      <div className="ade-meter">
                        <i style={{ width: Math.min(100, (100 * Math.min(grid, work)) / (slots || grid)) + "%" }} />
                      </div>
                      <span>
                        {work} {stage.unit}
                      </span>
                      <small>{label}</small>
                      {k > 0 && <em data-ref={field(name + "barrier")}>{v.barrier || "Barrier"}</em>}
                    </div>
                  );
                })}
              </div>
            </div>
          );
        })}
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
        <div className="ade-arrow" />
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
        <div className="ade-arrow" />
      </div>
    </>
  );
}

export function Device({ s }: { s: Selection }) {
  const { chip } = s.e;
  return (
    <ExperimentFigure
      title="What runs on the GPU"
      subtitle={
        <span data-ref={s.ref("chip", chip.source)}>
          {chip.sms ? chip.sms + " SMs · " : ""}capacity, work and I/O derived · box widths do not encode time
        </span>
      }
    >
      <div className="ade-lanes">
        <Lane s={s} id={s.base} />
        <Lane s={s} id={s.cand} />
        <div className="ade-cache" data-ref={s.ref("chip.l2", chip.source)}>
          L2{chip.l2 && <small>{mb(chip.l2)} rated</small>}
        </div>
        <div className="ade-link-title">Ideal I/O</div>
        <div className="ade-dram" data-ref={s.ref("chip.dram", chip.source)}>
          DRAM
          {chip.dram && (
            <small>
              {(chip.dram / 1e12).toFixed(1)} TB/s
              <br />
              rated
            </small>
          )}
        </div>
        <Memory s={s} id={s.base} row={1} />
        <Memory s={s} id={s.cand} row={2} />
      </div>
    </ExperimentFigure>
  );
}
