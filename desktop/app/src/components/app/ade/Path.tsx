import { memo } from "react";
import { ExperimentFigure } from "./ExperimentLayout";
import { fmt, mb, short, type Reading, type Selection } from "./model";
import { busiest } from "./Versions";

const range = (r: Reading) => (typeof r === "number" ? [r, r] : r);
const percent = (r: Reading) => {
  const [a, b] = range(r);
  return (a === b ? fmt(a) : fmt(a) + "–" + fmt(b)) + "%";
};
const count = (v: number) => (v >= 1e6 ? fmt(v / 1e6) + "M" : v >= 1e3 ? fmt(v / 1e3) + "k" : fmt(v));

/** Data comes from HBM through L2 and shared memory to the SMs. Each level
 * shows what ncu read of it, as a share of its peak, for both versions. */
export const Path = memo(function Path({
  s,
  lines = {},
  lit,
  light,
}: {
  s: Selection;
  lines?: Record<string, number[]>;
  lit?: string;
  light?: (level: string) => void;
}) {
  const data = s.target.counters;
  const { e, b, c, base, cand, field } = s;
  const a = data?.values[base],
    z = data?.values[cand];
  if (!data || !a || !z)
    return (
      <ExperimentFigure title="Where it is held up" subtitle="Not profiled. Run with --profile to read the hardware counters.">
        {null}
      </ExperimentFigure>
    );
  const top = busiest(z),
    was = busiest(a);
  const levels = [
    {
      k: "dram",
      name: "HBM",
      rated: e.chip.dram ? fmt(e.chip.dram / 1e12) + " TB/s rated" : "",
      extra: ["dram_bytes"],
    },
    { k: "l2", name: "L2", rated: e.chip.l2 ? mb(e.chip.l2) + " rated" : "", extra: [] },
    { k: "conflicts", name: "Shared memory", rated: "bank conflicts", extra: [] },
    { k: "sm", name: "SM", rated: e.chip.sms ? e.chip.sms + " SMs" : "", extra: ["occupancy", "warps"] },
  ].filter((l) => [l.k, ...l.extra].some((k) => a[k] != null || z[k] != null));
  const title = !top
    ? "Counters at " + data.at + "²"
    : top.v >= 60
      ? "Held up by " + top.name + " at " + Math.round(top.v) + "% of peak"
      : "Nothing near its peak · " + top.name + " busiest at " + Math.round(top.v) + "%";
  const moved = !top || !was
    ? ""
    : was.k !== top.k
      ? "was " + was.name + " at " + Math.round(was.v) + "% in " + short(b.label, 16)
      : was.v >= 60
        ? short(b.label, 16) + " was already held up there, at " + Math.round(was.v) + "%"
        : "";
  const left = top && top.v >= 60 ? Math.round(100 - top.v) + "% left before " + top.name + " is full" : "";
  const rows = [
    { key: base, label: b.label, values: a, top: was },
    { key: cand, label: c.label, values: z, top },
  ];
  return (
    <ExperimentFigure
      title={<span data-ref={field("counters.values", "Highest throughput relative to its sustained peak, by ncu")}>{title}</span>}
      subtitle={
        <span data-ref={field("counters.at")}>
          {["ncu at " + data.at + "² only", moved, left].filter(Boolean).join(" · ")}
        </span>
      }
    >
      <div className="ade-path" style={{ gridTemplateColumns: "minmax(88px, 0.6fr) repeat(" + levels.length + ", minmax(0, 1fr))" }}>
        <span />
        {levels.map((l) => (
          <header
            key={l.k}
            data-ref={field("counters.values.*." + l.k)}
            data-lit={lit === l.k}
            onPointerEnter={() => lines[l.k] && light?.(l.k)}
            onPointerLeave={() => light?.("")}
          >
            <strong>{l.name}</strong>
            <small>{l.rated}</small>
            {lines[l.k] && (
              <small className="ade-path-line" data-ref={s.e.files?.[cand] + " · changed lines that name this memory, matched by name"}>
                {(lines[l.k].length > 1 ? "lines " : "line ") + lines[l.k].join(", ") + " changed"}
              </small>
            )}
          </header>
        ))}
        {rows.map((r, j) => (
          <div className="ade-path-row" key={r.key} data-candidate={j === 1}>
            <span className="ade-path-name" title={r.label}>
              {short(r.label, 18)}
            </span>
            {levels.map((l) => {
              const v = r.values[l.k];
              const other = rows[1 - j].values[l.k];
              const ref = field("counters.values." + r.key + "." + l.k, JSON.stringify(v));
              const extras = l.extra
                .filter((k) => r.values[k] != null)
                .map((k) => (
                  <small key={k} data-ref={field("counters.values." + r.key + "." + k, JSON.stringify(r.values[k]))}>
                    {k === "dram_bytes" ? mb(range(r.values[k])[1]) + " moved" : (k === "warps" ? "warps active " : "occupancy ") + percent(r.values[k])}
                  </small>
                ));
              if (v == null)
                return (
                  <span key={l.k} className="ade-path-cell" data-ref={ref}>
                    {extras.length ? extras : <small>not read</small>}
                  </span>
                );
              if (l.k === "conflicts") {
                const [x] = range(v),
                  [y] = range(other ?? v);
                const change = j && y ? (100 * (x - y)) / y : 0;
                const size = Math.abs(change);
                return (
                  <span key={l.k} className="ade-path-cell" data-ref={ref}>
                    <b>{count(x)}</b>
                    {j && size >= 0.5 ? (
                      <small className="ade-reading">
                        {(change > 0 ? "+" : "−") + (size >= 10 && size < 99 ? Math.round(size) : size.toFixed(1)) + "%"}
                      </small>
                    ) : (
                      <small>conflicts</small>
                    )}
                  </span>
                );
              }
              const [low, high] = range(v);
              return (
                <span key={l.k} className="ade-path-cell" data-busiest={r.top?.k === l.k && r.top.v >= 60} data-ref={ref}>
                  <b>{percent(v)}</b>
                  {r.top?.k === l.k && r.top.v >= 60 && <em>busiest</em>}
                  <span className="ade-path-meter" aria-hidden="true">
                    <i style={{ left: low + "%", width: Math.max(1, high - low) + "%" }} data-range={low !== high} />
                    <i style={{ width: low + "%" }} />
                  </span>
                  {extras}
                </span>
              );
            })}
          </div>
        ))}
      </div>
    </ExperimentFigure>
  );
});
