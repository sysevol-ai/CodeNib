import { ExperimentFigure } from "./ExperimentLayout";
import { delta, fmt, short, us, type Selection, type Reading } from "./model";

export function Gap({ s }: { s: Selection }) {
  const { i, mode, samples, base, cand, steps, total, variants, field, timingRef } = s;
  if (steps.length === 1) {
    const rows = [
      { label: variants[base].label, x: samples[base][i] },
      { label: variants[cand].label, x: samples[cand][i] },
    ];
    // A reference may be far outside the comparison. Preserve the scale
    // of the two sample envelopes even when its median is off the plot.
    const low = Math.min(...rows.map((r) => r.x[1]));
    const high = Math.max(...rows.map((r) => r.x[2]));
    const pos = (x: number) => (high === low ? 50 : 3 + (94 * (Math.max(low, Math.min(high, x)) - low)) / (high - low));
    const reference = mode.reference?.[i];
    const name = s.e.reference_label || "Reference";
    const outside = reference && (reference[0] < low || reference[0] > high);
    if (reference && !outside) rows.push({ label: name, x: reference });
    const source = reference && field("modes.*.reference[" + i + "]", name + " · " + reference[1] + " – " + reference[2] + " µs");
    return (
      <ExperimentFigure title="Timing spread" subtitle="Median and min–max · µs">
        {rows.map(({ label, x }, j) => (
          <div
            className="ade-stat"
            key={j}
            data-candidate={j === 1}
            data-ref={j === 2 ? source : timingRef(i, label + " · median " + x[0] + " µs · " + x[1] + " – " + x[2] + " µs")}
          >
            <span>{short(label)}</span>
            <b>{j === 2 ? us(x[0]) : us(x[1]) + "–" + us(x[2])}</b>
            <div className="ade-range">
              <i style={{ left: pos(x[1]) + "%", width: pos(x[2]) - pos(x[1]) + "%" }} />
              <b style={{ left: pos(x[0]) + "%" }} />
            </div>
          </div>
        ))}
        {reference && outside && (
          <div className="ade-offscale" data-ref={source} style={{ textAlign: reference[0] < low ? "left" : "right" }}>
            {reference[0] < low && "← "}
            {name} {us(reference[0])}
            {reference[0] > high && " →"}
          </div>
        )}
      </ExperimentFigure>
    );
  }
  const low = Math.min(0, ...steps.map((p) => p.end)),
    high = Math.max(0, ...steps.map((p) => p.end));
  const pos = (x: number) => (100 * (x - low)) / (high - low || 1);
  return (
    <ExperimentFigure title="Where the gap comes from" subtitle="µs · faded ranges overlap">
      {[...steps, { label: "Total", change: total, start: 0, end: total, overlap: false }].map((p, j) => (
        <div
          key={j}
          className="ade-stat"
          data-candidate={j === steps.length}
          data-faded={p.overlap}
          data-ref={timingRef(
            i,
            p.label +
              " · " +
              s.chain[j === steps.length ? 0 : j] +
              " → " +
              (s.chain[j + 1] || cand) +
              "\nDerived · difference of medians along $.chain · launch plan diff from variants",
          )}
        >
          <span>{p.label}</span>
          <b>{delta(p.change)}</b>
          <div className="ade-water">
            <i style={{ left: pos(0) + "%" }} />
            <b style={{ left: pos(Math.min(p.start, p.end)) + "%", width: Math.abs(pos(p.end) - pos(p.start)) + "%" }} />
          </div>
        </div>
      ))}
    </ExperimentFigure>
  );
}

const names: Record<string, string> = {
  dram: "DRAM throughput",
  sm: "SM throughput",
  l2: "L2 throughput",
  occupancy: "Achieved occupancy",
  conflicts: "Shared bank conflicts",
  dram_bytes: "DRAM bytes",
  warps: "Warps active",
};
function range(r: Reading) {
  return typeof r === "number" ? [r, r] : r;
}
function reading(r: Reading, k: string) {
  const [a, b] = range(r);
  const compact = (v: number) => (v >= 1e6 ? fmt(v / 1e6) + "M" : v >= 1e3 ? fmt(v / 1e3) + "k" : fmt(v));
  if (k === "conflicts") return compact(a) + (a === b ? "" : "–" + compact(b));
  const scale = k === "dram_bytes" ? 1e6 : 1;
  const suffix = k === "dram_bytes" ? " MB" : names[k] ? "%" : "";
  return fmt(a / scale) + (a === b ? "" : "–" + fmt(b / scale)) + suffix;
}
export function Counters({ s }: { s: Selection }) {
  const data = s.target.counters;
  if (!data) return null;
  const a = data.values[s.base],
    b = data.values[s.cand];
  if (!a || !b) return null;
  const rows = Object.keys(a)
    .filter((k) => b[k] != null)
    .map((k) => {
      const [al, ah] = range(a[k]),
        [bl, bh] = range(b[k]);
      const [p, q] = ah < bl ? [ah, bl] : bh < al ? [al, bh] : [1, 1];
      const d = q / p - 1;
      const bound = (al !== ah || bl !== bh) && d ? (d < 0 ? "≤ " : "≥ ") : "";
      const percent = Math.abs(d * 100);
      const change = !p
        ? "From zero"
        : bound + (d < 0 ? "−" : "+") + (percent < 10 ? percent.toFixed(1) : percent.toPrecision(3).replace(/e\+/, "e")) + "%";
      return { k, d, change };
    });
  const moving = rows.filter((r) => Math.abs(r.d) >= 0.05).sort((a, b) => Math.abs(b.d) - Math.abs(a.d));
  const other = rows.length - moving.length;
  return (
    <ExperimentFigure title="Profiler" subtitle={<span data-ref={s.field("counters.at")}>ncu at {data.at}² only</span>}>
      {moving.slice(0, 3).map(({ k, change }) => (
        <div
          className="ade-stat"
          key={k}
          data-ref={s.field(
            "counters.values.*." + k,
            JSON.stringify(a[k]) + " → " + JSON.stringify(b[k]) + "\nRelative change at the nearest edges of per-kernel ranges.",
          )}
        >
          <span>{names[k] || k}</span>
          <b>{change}</b>
          <small>
            {reading(a[k], k)} → {reading(b[k], k)}
          </small>
        </div>
      ))}
      {other > 0 && (
        <small className="ade-other" data-ref={s.field("counters.values", "Overlapping ranges or relative change below 5%")}>
          {other} other counter{other === 1 ? "" : "s"} within range or below 5%
        </small>
      )}
    </ExperimentFigure>
  );
}

export function Bandwidth({ s, pick }: { s: Selection; pick: (i: number) => void }) {
  const { i, e, b, c, base, cand, points, samples, field, timingRef } = s;
  const roof = (e.chip.dram || 0) / 1e12;
  const series = [base, cand].map((k) => points.map((p) => s.variants[k].bytes[p.i] / samples[k][p.i][0] / 1e6));
  const copy = s.mode.reference?.map((r, j) => (e.reference_bytes || b.bytes)[j] / r[0] / 1e6);
  const max = Math.max(roof, ...(copy || []), ...series.flat(), Number.EPSILON) * 1.08;
  const x = (j: number) => 2 + (points.length === 1 ? 196 : (392 * j) / (points.length - 1)),
    y = (v: number) => 114 - (108 * v) / max;
  return (
    <ExperimentFigure title="Effective bandwidth" subtitle="Derived · ideal bytes ÷ median time">
      <div className="ade-band" data-ref={field("variants.*.bytes[" + i + "]", "Logical I/O ÷ median · not profiler traffic")}>
        <svg viewBox="0 0 396 116" preserveAspectRatio="none" aria-label="Effective TB/s by size">
          {points.map((p) =>
            e.chip.l2 && c.footprint[p.i] <= e.chip.l2 ? (
              <rect
                key={p.i}
                x={Math.max(0, x(p.i) - 196 / Math.max(1, points.length - 1))}
                width={
                  points.length === 1 ? 396 : p.i === 0 || p.i === points.length - 1 ? 196 / (points.length - 1) + 2 : 392 / (points.length - 1) + 0.5
                }
                height="114"
                fill="var(--well)"
              />
            ) : null,
          )}
          {roof > 0 && <line x2="396" y1={y(roof)} y2={y(roof)} stroke="var(--muted-ink)" strokeDasharray="5 4" />}
          {copy && (
            <polyline
              fill="none"
              stroke="var(--faint)"
              strokeWidth="2"
              strokeDasharray="4 3"
              points={copy.map((v, j) => x(j) + "," + y(v)).join(" ")}
            />
          )}
          {series.map((r, k) => (
            <polyline
              key={k}
              fill="none"
              stroke={k ? "var(--nib)" : "var(--ink-2)"}
              strokeWidth="2"
              points={r.map((v, j) => x(j) + "," + y(v)).join(" ")}
            />
          ))}
          <line x1={x(i)} x2={x(i)} y2="114" stroke="var(--faint)" />
          {series.map((r, k) => (
            <circle key={k} cx={x(i)} cy={y(r[i])} r="3" fill={k ? "var(--nib)" : "var(--ink)"} />
          ))}
        </svg>
        {roof > 0 && (
          <small style={{ top: (y(roof) / 116) * 100 + "%" }} data-ref={s.ref("chip.dram", "Rated DRAM bandwidth")}>
            {roof} TB/s
          </small>
        )}
        <div className="ade-hits">
          {points.map((p) => (
            <button
              tabIndex={-1}
              key={p.i}
              aria-label={"Bandwidth at " + p.n}
              onClick={() => pick(p.i)}
              data-ref={timingRef(
                p.i,
                p.n + "² · " + series.map((r) => fmt(r[p.i])).join(" → ") + " TB/s\nDerived · variants.*.bytes[" + p.i + "] ÷ median",
              )}
            />
          ))}
        </div>
        <div className="ade-axis" data-ref={s.ref("sweep")}>
          {points
            .filter((p) => p.i === i || p.i === 0 || p.i === points.length - 1)
            .map((p) => {
              const selected = p.i === i,
                left = (x(p.i) / 396) * 100;
              if (!selected && Math.abs(x(i) - x(p.i)) < 64) return null;
              return (
                <span
                  key={p.i}
                  data-selected={selected}
                  style={{ left: left + "%", transform: "translateX(" + (left < 10 ? 0 : left > 90 ? -100 : -50) + "%)" }}
                >
                  {p.n}²
                </span>
              );
            })}
        </div>
      </div>
      <div className="ade-band-meta" data-ref={timingRef(i, "Derived · ideal bytes ÷ median (TB/s)")}>
        <span>
          {short(b.label, 16)} {fmt(series[0][i])} TB/s
        </span>
        <b>
          {short(c.label, 16)} {fmt(series[1][i])} TB/s
        </b>
      </div>
      {copy && (
        <small
          className="ade-copy"
          data-ref={field("modes.*.reference[" + i + "]", "Reference transfer bytes ÷ measured median · " + fmt(copy[i]) + " TB/s")}
        >
          <i />
          {e.reference_label || "Reference"} (measured)
        </small>
      )}
    </ExperimentFigure>
  );
}
