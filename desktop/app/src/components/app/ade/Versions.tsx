import { memo, useMemo } from "react";
import { compare, diff, short, tallied, targetsOf, type Comparison, type Experiment, type Reading } from "./model";

/** A version is a variant of a program. An experiment measures it against
 * the version it came from; the rail draws those links as one tree. */
export type Choice = { key: string; cand: string; base: string };
type Node = { id: string; label: string; e?: Experiment; variant?: string; base?: string; children: string[]; parent?: string };

const nodeId = (e: Experiment, k: string) => e.files?.[k] ?? e.file + "#" + k;
const upper = (r?: Reading) => (r == null ? undefined : typeof r === "number" ? r : r[1]);
export const LEVELS: [string, string][] = [
  ["dram", "HBM"],
  ["l2", "L2"],
  ["sm", "SM"],
];

/** The busiest level among those read, by its upper bound across kernels. */
export function busiest(values?: Record<string, Reading>) {
  if (!values || values.dram == null || values.sm == null) return;
  return LEVELS.filter(([k]) => values[k] != null)
    .map(([k, name]) => ({ k, name, v: upper(values[k])! }))
    .reduce((a, b) => (b.v > a.v ? b : a));
}

export function lineage(groups: Experiment[], key: (e: Experiment) => string) {
  const nodes = new Map<string, Node>();
  const add = (id: string, label: string) => {
    if (!nodes.has(id)) nodes.set(id, { id, label, children: [] });
    return nodes.get(id)!;
  };
  for (const e of groups) {
    const v = targetsOf(e)[0].variants;
    e.chain.forEach((k, j) => {
      const n = add(nodeId(e, k), v[k].label);
      if (!j || n.e) return;
      const parent = nodeId(e, e.chain[j - 1]);
      Object.assign(n, { e, variant: k, parent, base: k === e.candidate && e.chain.indexOf(e.base) < j ? e.base : e.chain[j - 1] });
      nodes.get(parent)!.children.push(n.id);
    });
  }
  const rows: { n: Node; depth: number; choice?: Choice; recorded: boolean }[] = [];
  // A line of single steps stays at one depth; only a fork indents.
  const walk = (n: Node, depth: number) => {
    rows.push({
      n,
      depth,
      choice: n.e && { key: key(n.e), cand: n.variant!, base: n.base! },
      recorded: !!n.e && n.variant === n.e.candidate,
    });
    n.children.forEach((c) => walk(nodes.get(c)!, depth + (n.children.length > 1 ? 1 : 0)));
  };
  [...nodes.values()].filter((n) => !n.parent).forEach((n) => walk(n, 0));
  return rows;
}

function summary(e: Experiment, base: string, cand: string) {
  const t = targetsOf(e)[0];
  const mode = Object.keys(t.modes)[0];
  const s = compare(e, 0, base, mode, cand);
  const best = s.points[s.best];
  const status = t.failed
    ? "failed"
    : !e.complete
      ? "pending"
      : s.same
        ? "same"
        : s.wins === s.count
          ? "faster"
          : s.wins && !s.losses
            ? "faster"
            : s.losses && !s.wins
              ? "slower"
              : s.wins
                ? "mixed"
                : "none";
  const verdict = { failed: "Output check failed", pending: "Measuring", same: "Same SASS · A/A run" }[status as string] ?? "";
  const ratio = status === "same" || status === "failed" || !best ? "" : best.ratio.toFixed(2) + "×";
  const change = s.same ? "" : diff(t.variants[base], t.variants[cand], s.best);
  const top = busiest(t.counters?.values[cand]);
  const kernels = targetsOf(e).length;
  return { status, verdict, points: s.points, told: tallied(s.tally).join(" · "), ratio, change, top, kernels, mode: Object.keys(t.modes).length > 1 ? t.modes[mode].label : "" };
}

/** A bar for each size: up where the version is faster, down where it is
 * slower, flat where the runs show no difference, hollow where they cannot tell.
 * Past 1.5× a bar is full: what counts here is which sizes, not how much. */
const Strip = memo(function Strip({ points, at }: { points: Comparison["points"]; at?: number }) {
  const step = 200 / points.length;
  return (
    <svg className="ade-strip" viewBox="0 0 200 24" preserveAspectRatio="none" aria-hidden="true">
      <line x2="200" y1="12" y2="12" vectorEffect="non-scaling-stroke" />
      {points.map((p) => {
        const tall = Math.max(1.5, Math.min(1, Math.abs(Math.log2(p.ratio)) / Math.log2(1.5)) * 11);
        const known = p.verdict === "faster" || p.verdict === "slower";
        return (
          <rect
            key={p.i}
            data-verdict={p.verdict}
            data-at={p.i === at}
            x={p.i * step + 1}
            width={Math.max(1, step - 2)}
            y={known ? (p.ratio > 1 ? 12 - tall : 12) : p.verdict === "even" ? 11 : 9}
            height={known ? tall : p.verdict === "even" ? 2 : 6}
          />
        );
      })}
    </svg>
  );
});

export function Versions({
  groups,
  value,
  pick,
  keyOf,
  at,
  size,
}: {
  groups: Experiment[];
  value: Choice;
  pick: (c: Choice) => void;
  keyOf: (e: Experiment) => string;
  /** The size the page shows, or points at. */
  at?: number;
  size?: (i: number) => void;
}) {
  const rows = useMemo(
    () => lineage(groups, keyOf).map((r) => ({ ...r, m: r.choice && summary(r.n.e!, r.choice.base, r.choice.cand) })),
    [groups, keyOf],
  );
  return (
    <div className="ade-versions">
      <h2>Versions</h2>
      <ol>
        {rows.map(({ n, depth, choice, recorded, m }) => {
          const style = { marginInlineStart: depth * 12 + "px" };
          if (!choice || !m) {
            const path = n.id.includes("#") ? n.id.replace(/#.*/, "") : n.id.replace(/[^/]*$/, "");
            return (
              <li key={n.id} className="ade-root" style={style}>
                {path && <small title={path}>{path}</small>}
                <span>
                  <span className="ade-version-name">{n.label}</span> <span className="ade-version-verdict">· where it started</span>
                </span>
              </li>
            );
          }
          const on = value.key === choice.key && value.cand === choice.cand;
          const parent = targetsOf(n.e!)[0].variants[choice.base].label;
          const against = parent !== rows.find((r) => n.parent === r.n.id)?.n.label ? "vs " + parent : "";
          const steps = m.change.split(" · ");
          const lines = [steps.slice(0, 2).join(" · ") + (steps.length > 2 ? " · " + (steps.length - 2) + " more" : ""), against].filter(Boolean);
          return (
            <li key={n.id} style={style}>
              <button
                aria-pressed={on}
                data-recorded={recorded}
                data-status={m.status}
                onClick={(ev) => {
                  // A click on the strip of the version shown goes to that size.
                  const strip = on && (ev.target as Element).closest(".ade-strip")?.getBoundingClientRect();
                  if (strip) size?.(Math.min(m.points.length - 1, Math.floor(((ev.clientX - strip.x) / strip.width) * m.points.length)));
                  else pick(choice);
                }}
                aria-label={[n.label, m.ratio, m.verdict || m.told, ...lines].filter(Boolean).join(", ")}
                title={[n.label, m.verdict || m.told, ...lines, m.mode && m.mode + " timing", m.kernels > 1 ? m.kernels + " kernels, first shown" : "", m.top && m.top.v >= 60 ? m.top.name + " at " + Math.round(m.top.v) + "% of its peak" : ""]
                  .filter(Boolean)
                  .join("\n")}
                data-ref={n.e!.source + " · " + n.label + " vs " + parent}
              >
                <span className="ade-version-head">
                  <span className="ade-version-name">{short(n.label, 24)}</span>
                  <b>{m.ratio}</b>
                </span>
                {m.points.length > 0 && <Strip points={m.points} at={on ? at : undefined} />}
                <small>{m.verdict || lines.join(" · ")}</small>
              </button>
            </li>
          );
        })}
      </ol>
    </div>
  );
}
