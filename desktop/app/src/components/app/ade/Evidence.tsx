import { memo } from "react";
import { ExperimentFigure } from "./ExperimentLayout";
import { delta, fmt, short, us, type Selection, type Reading } from "./model";

export const Gap = memo(function Gap({ s }: { s: Selection }) {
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
    const gap = Math.max(samples[base][i][1] - samples[cand][i][2], samples[cand][i][1] - samples[base][i][2]);
    const reference = mode.reference?.[i];
    const name = s.e.reference_label || "Reference";
    const outside = reference && (reference[0] < low || reference[0] > high);
    if (reference && !outside) rows.push({ label: name, x: reference });
    const source = reference && field("modes.*.reference[" + i + "]", name + " · " + reference[1] + " – " + reference[2] + " µs");
    return (
      <ExperimentFigure
        title={
          <span data-ref={timingRef(i, "Distance between sample intervals")}>
            {gap <= 0 ? "Timing ranges overlap" : "Ranges " + us(gap) + " µs apart"}
          </span>
        }
        subtitle={
          <span data-ref={timingRef(i)}>
            {s.point.n}² · median and min–max of {s.e.runs} runs · µs
          </span>
        }
      >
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
            {name} {us(reference[0])} µs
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
    <ExperimentFigure
      title={
        <span data-ref={timingRef(i, "Candidate median − baseline median")}>
          {total < 0 ? "Where " + us(-total) + " µs are saved" : total > 0 ? "Where the " + us(total) + " µs go" : "The medians match"}
        </span>
      }
      subtitle={<span data-ref={s.ref("sweep[" + i + "]")}>{s.point.n}² · changes in µs · faded steps overlap</span>}
    >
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
});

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
  const largest = moving[0];
  const headline = !largest
    ? "No clear counter change"
    : !Number.isFinite(largest.d)
      ? (names[largest.k] || largest.k) + " rose from zero"
      : (names[largest.k] || largest.k) +
        (largest.d > 0 ? " up " : " down ") +
        Math.round(Math.abs(largest.d * 100)) +
        "%" +
        (largest.change.includes("≤") || largest.change.includes("≥") ? " or more" : "");
  return (
    <ExperimentFigure
      title={<span data-ref={s.field("counters.values", "Largest relative difference at nearest range boundaries")}>{headline}</span>}
      subtitle={
        <span data-ref={s.field("counters.at")}>
          ncu at {data.at}² only · {short(s.b.label, 16)} → {short(s.c.label, 16)}
        </span>
      }
    >
      {moving.slice(0, 3).map(({ k, change, d }) => (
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
          <div className="ade-difference" aria-hidden="true">
            <i style={{ [d > 0 ? "left" : "right"]: "50%", width: (Number.isFinite(d) ? (50 * Math.abs(d)) / Math.abs(largest.d) : 50) + "%" }} />
          </div>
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

export function Bandwidth({ s, pick, over, onOver }: { s: Selection; pick: (i: number) => void; over?: number; onOver?: (i?: number) => void }) {
  const { i, e, b, c, base, cand, points, samples, field, timingRef } = s;
  const roof = (e.chip.dram || 0) / 1e12;
  // HBM's rating bounds only the sizes whose working set leaves L2.
  const inL2 = (j: number) => !!e.chip.l2 && c.footprint[points[j].i] <= e.chip.l2;
  const series = [base, cand].map((k) => points.map((p) => s.variants[k].bytes[p.i] / samples[k][p.i][0] / 1e6));
  const copy = s.mode.reference?.map((r, j) => (e.reference_bytes || b.bytes)[j] / r[0] / 1e6);
  const max = Math.max(roof, ...(copy || []), ...series.flat(), Number.EPSILON) * 1.08;
  const x = (j: number) => 2 + (points.length === 1 ? 196 : (392 * j) / (points.length - 1)),
    y = (v: number) => 114 - (108 * v) / max;
  const peak = Math.max(...series[1]),
    at = series[1].indexOf(peak);
  const firstOut = points.findIndex((_, j) => !inL2(j));
  const out = firstOut < 0 ? [] : series[1].slice(firstOut);
  const read = s.target.counters?.values[cand]?.dram;
  const hbm = read == null ? undefined : typeof read === "number" ? read : read[1];
  const roofStart = firstOut <= 0 ? 0 : (x(firstOut - 1) + x(firstOut)) / 2;
  const rate = (n: number) => (n < 1 ? Math.round(n * 1000) + " GB/s" : n.toFixed(2) + " TB/s");
  const paths = series.map((row) => row.map((v, j) => x(j) + "," + y(v)).join(" "));
  return (
    <ExperimentFigure
      title={
        <span data-ref={timingRef(at, "Peak effective bandwidth · logical bytes ÷ median")}>
          {short(c.label, 20)} peaks at {rate(peak)}
        </span>
      }
      subtitle={
        <span data-ref={timingRef(at, "Derived · logical bytes ÷ median. Cache hits make it exceed what HBM moved.")}>
          ideal bytes ÷ {s.mode.label} time, not HBM traffic
          {hbm != null ? " · ncu read HBM at " + Math.round(hbm) + "% at " + s.target.counters!.at + "²" : ""}
        </span>
      }
    >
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
          {roof > 0 && out.length > 0 && <line x1={roofStart} x2="396" y1={y(roof)} y2={y(roof)} stroke="var(--muted-ink)" strokeDasharray="5 4" />}
          {copy && (
            <polyline
              fill="none"
              stroke="var(--faint)"
              strokeWidth="2"
              strokeDasharray="1 4"
              strokeLinecap="round"
              points={copy.map((v, j) => x(j) + "," + y(v)).join(" ")}
            />
          )}
          {series.map((_, k) => (
            <polyline key={k} fill="none" stroke={k ? "var(--nib)" : "var(--ink-2)"} strokeWidth={k ? 2 : 1.5} points={paths[k]} />
          ))}
          <line x1={x(i)} x2={x(i)} y2="114" stroke="var(--faint)" />
          {series.map((r, k) => (
            <circle key={k} cx={x(i)} cy={y(r[i])} r="4" stroke="var(--sheet)" strokeWidth="1.5" fill={k ? "var(--nib)" : "var(--ink)"} />
          ))}
        </svg>
        {roof > 0 && out.length > 0 && (
          <svg className="ade-rated" data-ref={s.ref("chip.dram", "Rated DRAM bandwidth")}>
            <text x="99%" y={Math.max(13, (y(roof) / 116) * 128 - 6)} textAnchor="end">
              rated {roof} TB/s
            </text>
          </svg>
        )}
        <div className="ade-hits" onPointerLeave={() => onOver?.()}>
          {points.map((p) => (
            <button
              tabIndex={-1}
              key={p.i}
              data-over={p.i === over}
              onPointerEnter={() => onOver?.(p.i)}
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
          <i />
          {short(b.label, 16)} <strong>{rate(series[0][i])}</strong>
        </span>
        <span>
          <i />
          {short(c.label, 16)} <strong>{rate(series[1][i])}</strong>
        </span>
        {copy && (
          <span className="ade-copy" data-ref={field("modes.*.reference[" + i + "]", "Reference bytes ÷ measured median · " + rate(copy[i]))}>
            <i />
            {e.reference_label || "Reference"} (measured)
          </span>
        )}
      </div>
    </ExperimentFigure>
  );
}
