import { compare, diff, short, targetsOf, type Experiment, type Reading } from "./model";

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
  const verdict = {
    failed: "output check failed",
    pending: "measuring",
    same: "same SASS · A/A run",
    faster: s.wins === s.count ? "faster at all " + s.count : "faster at " + s.wins + " of " + s.count,
    slower: "slower at " + s.losses + " of " + s.count,
    mixed: s.wins + " faster · " + s.losses + " slower",
    none: "no clear difference",
  }[status];
  const ratio = status === "same" || status === "failed" || !best ? "" : best.ratio.toFixed(2) + "×";
  const change = s.same ? "" : diff(t.variants[base], t.variants[cand], s.best);
  const top = busiest(t.counters?.values[cand]);
  const kernels = targetsOf(e).length;
  return { status, verdict, ratio, change, top, kernels, mode: Object.keys(t.modes).length > 1 ? t.modes[mode].label : "" };
}

export function Versions({
  groups,
  value,
  pick,
  keyOf,
}: {
  groups: Experiment[];
  value: Choice;
  pick: (c: Choice) => void;
  keyOf: (e: Experiment) => string;
}) {
  const rows = lineage(groups, keyOf);
  return (
    <div className="ade-versions">
      <h2>Versions</h2>
      <ol>
        {rows.map(({ n, depth, choice, recorded }) => {
          const style = { marginInlineStart: depth * 12 + "px" };
          if (!choice) {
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
          const m = summary(n.e!, choice.base, choice.cand);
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
                onClick={() => pick(choice)}
                title={[n.label, m.verdict, ...lines, m.mode && m.mode + " timing", m.kernels > 1 ? m.kernels + " kernels, first shown" : ""]
                  .filter(Boolean)
                  .join("\n")}
                data-ref={n.e!.source + " · " + n.label + " vs " + parent}
              >
                <span className="ade-version-head">
                  <span className="ade-version-name">{short(n.label, 24)}</span>
                  <b>{m.ratio}</b>
                </span>
                <span className="ade-version-verdict">
                  {m.verdict}
                  {m.top && m.top.v >= 60 && " · " + m.top.name + " " + Math.round(m.top.v) + "%"}
                </span>
                {lines.length > 0 && <small>{lines.join(" · ")}</small>}
              </button>
            </li>
          );
        })}
      </ol>
    </div>
  );
}
