// The repository's architecture, drawn by the person's own agent and checked
// against the calls CodeNib's index recorded: its parts top to bottom, each
// under the part that calls it, and the lines between them. Select a part to
// read what it does and open its code.

import { Sparkles } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { message } from "@/lib/backend";
import { repoPath, useStore, viewCheckout } from "@/lib/store";
import { cn } from "@/lib/utils";
import { StatusMark } from "./StatusMark";


interface ArchSymbol {
  name: string;
  file: string;
  line: number;
}

interface ArchComponent {
  id: string;
  name: string;
  role: "entry" | "interface" | "core" | "support" | "storage" | "external";
  layer: number;
  paths: string[];
  files: number;
  does: string;
  symbols: ArchSymbol[];
  page?: string | null;
}

interface ArchLink {
  source: string;
  target: string;
  label: string;
  evidence: "verified" | "inferred" | "recorded";
  calls: number;
  example?: { from?: string; to?: string; file?: string; line?: number };
}

interface ArchMap {
  summary: string;
  components: ArchComponent[];
  links: ArchLink[];
  flows: { name: string; steps: string[] }[];
  dropped: string[];
  model?: string;
  commit?: string;
  seconds?: number;
  /** A page's own drawing: the parts inside its folder. */
  scope?: { page: string; title: string; path: string };
}

type ArchState =
  | { status: "ready"; map: ArchMap; error?: string }
  | { status: "drawing"; started: number }
  | { status: "failed"; error: string }
  | { status: "none"; available?: boolean };


function Clock({ since }: { since: number }) {
  const [now, setNow] = useState(() => Date.now() / 1000);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => clearInterval(timer);
  }, []);
  const s = Math.max(0, Math.round(now - since));
  return <span className="mono">{`${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`}</span>;
}

/** The architecture of the repository (on the Overview) or of one page's
 *  code, as Claude Code drew it and CodeNib checked it. */
export function ArchitectureView({
  repo,
  page,
  onReady,
}: {
  repo: string;
  page?: string;
  onReady?: (ready: boolean) => void;
}) {
  const { call, data, go, view: shown } = useStore();
  const d = data[repo];
  const scoped = page && page !== "overview" && !page.startsWith("doc--") ? page : "";
  const base = repoPath(d, "/architecture");
  const path = base && scoped ? `${base}?page=${encodeURIComponent(scoped)}` : base;
  const pageTitle = scoped ? findTitle(d?.tree?.pages ?? [], scoped) ?? scoped : "";
  const title = scoped ? (
    <>
      <span className="arch-of">Architecture of</span> {pageTitle}.
    </>
  ) : (
    <>Architecture.</>
  );
  const whole = scoped ? (
    <button type="button" className="link-button arch-whole" onClick={() => go({ kind: "map", repo, page: "", checkout })}>
      The whole repository
    </button>
  ) : null;
  const checkout = viewCheckout(shown);
  const [state, setState] = useState<ArchState | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(() => {
    if (!path) return;
    call<ArchState>(repo, "GET", path)
      .then(setState)
      .catch((e) => setError(message(e)));
  }, [repo, path, call]);
  useEffect(load, [load]);
  // While it is drawn, ask again every few seconds.
  useEffect(() => {
    if (state?.status !== "drawing") return;
    const timer = setInterval(load, 3000);
    return () => clearInterval(timer);
  }, [state?.status, load]);

  const draw = async () => {
    if (!path) return;
    setError("");
    try {
      setState(await call<ArchState>(repo, "POST", path));
    } catch (e) {
      setError(message(e));
    }
  };

  const map = state?.status === "ready" ? state.map : null;
  useEffect(() => onReady?.(!!map), [map, onReady]);

  if (error)
    return (
      <section className="arch-empty">
        <h1 className="view-title">{title}</h1>
        <p>The architecture could not be read: {error}</p>
      </section>
    );
  if (!state) return null;
  if (state.status === "none")
    return (
      <section className="arch-empty">
        <h1 className="view-title">{title}</h1>
        {state.available ? (
          <>
            <p>
              Claude Code reads the repository and draws its parts and how work passes between them, in about a minute.
              CodeNib then checks each line it draws against the calls in the code.
            </p>
            <Button size="sm" onClick={draw}>
              <Sparkles /> Draw the architecture
            </Button>
          </>
        ) : (
          <p>This Wiki cannot draw an architecture: it needs Claude Code writing its pages on this machine.</p>
        )}
      </section>
    );
  if (state.status === "drawing")
    return (
      <section className="arch-empty" role="status">
        <h1 className="view-title">{title}</h1>
        <p>
          <StatusMark status="working" /> Claude Code is reading {scoped ? "this page's code" : "the repository"} to
          draw its parts · <Clock since={state.started} />
        </p>
        {whole && <p>{whole}</p>}
      </section>
    );
  if (state.status === "failed")
    return (
      <section className="arch-empty">
        <h1 className="view-title">{title}</h1>
        <p>The architecture was not drawn: {state.error}</p>
        <Button size="sm" variant="outline" onClick={draw}>
          Try again
        </Button>
      </section>
    );
  if (!map) return null;

  return (
    <div className="arch">
      <h1 className="view-title">{title}</h1>
      {map.summary && <p className="arch-summary">{firstSentence(map.summary)}</p>}
      <ArchDiagram
        map={map}
        onPage={(page) => go({ kind: "page", repo, page, checkout })}
        onFile={(file, page) => go({ kind: "files", repo, page: page ?? "overview", file, checkout })}
      />
      <p className="arch-foot">
        {state.status === "ready" && state.error && <>Drawing it again failed: {state.error}. </>}
        Drawn by Claude Code{map.commit ? ` at ${map.commit}` : ""}.{" "}
        <button type="button" className="link-button" onClick={draw}>
          Draw again
        </button>
        {whole && <> · {whole}</>}
      </p>
    </div>
  );
}

/** A page's title in the outline. */
function findTitle(pages: { id: string; title: string; children?: unknown[] }[], id: string): string | null {
  for (const p of pages) {
    if (p.id === id) return p.title;
    const hit = findTitle((p.children ?? []) as typeof pages, id);
    if (hit) return hit;
  }
  return null;
}

/** The first sentence of the agent's summary: the rest is in the parts. */
function firstSentence(text: string) {
  const match = text.match(/^.+?[.!?](?=\s|$)/);
  return match ? match[0] : text;
}

const NODE_H = 44;
const ROW_GAP = 64;
const NODE_GAP = 20;

type ArchLayout = {
  at: Map<string, { x: number; y: number; row: number }>;
  nodeW: number;
  paths: { l: ArchLink; d: string }[];
  main: Set<string>;
  height: number;
};

const linkKey = (l: ArchLink) => `${l.source}>${l.target}`;

/** Where each part and line goes. The map reads top to bottom: a part sits
 *  under the parts that call it, and only the downward lines no longer path
 *  already says are drawn. Lines back up, across a row or already implied
 *  show when a part is pointed at. */
function layoutArch(map: ArchMap, drawn: ArchLink[], width: number): ArchLayout {
  const layers = [...new Set(map.components.map((c) => c.layer))].sort((a, b) => a - b);
  const rowOf = new Map<string, number>();
  for (const c of map.components) rowOf.set(c.id, layers.indexOf(c.layer));

  // Downward lines, minus those a longer downward path already makes.
  const down = drawn.filter((l) => rowOf.get(l.target)! > rowOf.get(l.source)!);
  const next = new Map<string, string[]>();
  for (const l of down) next.set(l.source, [...(next.get(l.source) ?? []), l.target]);
  const reaches = (from: string, to: string, skip: ArchLink) => {
    const seen = new Set<string>();
    const stack = (next.get(from) ?? []).filter((t) => !(from === skip.source && t === skip.target));
    while (stack.length) {
      const id = stack.pop()!;
      if (id === to) return true;
      if (seen.has(id)) continue;
      seen.add(id);
      stack.push(...(next.get(id) ?? []));
    }
    return false;
  };
  const kept = down.filter((l) => !reaches(l.source, l.target, l));
  // Each part keeps one line in: from the caller on a main flow, else the
  // nearest row, else the one with the most calls. The default map is a tree.
  const flowed = new Set(map.flows.flatMap((f) => f.steps.slice(1).map((t, i) => `${f.steps[i]}>${t}`)));
  const rank = (l: ArchLink) =>
    (flowed.has(linkKey(l)) ? 0 : 1000) +
    (rowOf.get(l.target)! - rowOf.get(l.source)!) * 100 +
    (l.evidence === "verified" ? 0 : 50) -
    Math.min(49, l.calls ?? 0);
  const best = new Map<string, ArchLink>();
  for (const l of kept) if (!best.has(l.target) || rank(l) < rank(best.get(l.target)!)) best.set(l.target, l);
  const main = new Set([...best.values()].map(linkKey));

  // Rows follow the tree: a part sits one row under the part it hangs from,
  // so no default line skips a row. A part that hangs from nothing keeps
  // the top row if it calls something, else the row of its layer.
  const order = [...map.components].sort((a, b) => a.layer - b.layer).map((c) => c.id);
  const callsOut = new Set([...best.values()].map((l) => l.source));
  const depth = new Map<string, number>();
  for (const id of order) {
    const up = best.get(id);
    depth.set(id, up ? (depth.get(up.source) ?? 0) + 1 : callsOut.has(id) ? 0 : rowOf.get(id)!);
  }
  const levels = [...new Set(depth.values())].sort((a, b) => a - b);
  // A row wider than the pane wraps onto the next line.
  const gap = width < 760 ? 12 : NODE_GAP;
  const fits = Math.max(1, Math.floor((width + gap) / (88 + gap)));
  const rows = levels.flatMap((lv) => {
    const all = order.filter((id) => depth.get(id) === lv);
    const lines = Math.ceil(all.length / fits);
    const per = Math.ceil(all.length / lines);
    return Array.from({ length: lines }, (_, i) => all.slice(i * per, (i + 1) * per));
  });
  rows.forEach((row, r) => row.forEach((id) => rowOf.set(id, r)));
  const widest = Math.max(1, ...rows.map((r) => r.length));
  const nodeW = Math.max(88, Math.min(196, (width - (widest - 1) * gap) / widest));
  const pitch = nodeW + gap;

  // Order each row by where its neighbours are, sweeping down and up.
  const shown = drawn.filter((l) => main.has(linkKey(l)));
  const nbrs = (id: string, r: number) =>
    shown.flatMap((l) => (l.source === id ? [l.target] : l.target === id ? [l.source] : [])).filter((n) => rowOf.get(n) === r);
  const x = new Map<string, number>();
  const place = (row: string[], want: (id: string) => number) => {
    // Keep the order, each at least a pitch from the last, nearest what it wants.
    const xs = row.map(want);
    for (let i = 1; i < xs.length; i++) xs[i] = Math.max(xs[i], xs[i - 1] + pitch);
    const over = xs.length ? xs[xs.length - 1] + nodeW - width : 0;
    if (over > 0) for (let i = 0; i < xs.length; i++) xs[i] -= over;
    for (let i = xs.length - 2; i >= 0; i--) xs[i] = Math.min(xs[i], xs[i + 1] - pitch);
    const under = xs.length ? -xs[0] : 0;
    if (under > 0) for (let i = 0; i < xs.length; i++) xs[i] += under;
    row.forEach((id, i) => x.set(id, xs[i]));
  };
  const centred = (row: string[]) => (id: string) => (width - row.length * pitch + gap) / 2 + row.indexOf(id) * pitch;
  rows.forEach((row) => place(row, centred(row)));
  const mean = (ids: string[], fallback: number) => (ids.length ? ids.reduce((a, id) => a + x.get(id)!, 0) / ids.length : fallback);
  for (let pass = 0; pass < 4; pass++) {
    const downward = pass % 2 === 0;
    const order = downward ? rows.map((_, r) => r).slice(1) : rows.map((_, r) => r).reverse().slice(1);
    for (const r of order) {
      const from = downward ? r - 1 : r + 1;
      const row = rows[r];
      row.sort((a, b) => mean(nbrs(a, from), x.get(a)!) - mean(nbrs(b, from), x.get(b)!));
      place(row, (id) => mean(nbrs(id, from), x.get(id)!));
    }
  }
  // Centre the whole drawing.
  const lo = Math.min(...[...x.values()]);
  const hi = Math.max(...[...x.values()]) + nodeW;
  const shift = (width - (hi - lo)) / 2 - lo;
  const at = new Map<string, { x: number; y: number; row: number }>();
  for (const [id, r] of rowOf) at.set(id, { x: x.get(id)! + shift, y: r * (NODE_H + ROW_GAP), row: r });

  // Spread the lines that leave or enter one side of a part along it.
  const ends = new Map<string, ArchLink[]>();
  const sides = drawn.map((l) => {
    const a = at.get(l.source)!;
    const b = at.get(l.target)!;
    const from = b.row < a.row ? "top" : "bottom";
    const to = b.row > a.row ? "top" : "bottom";
    for (const [id, s] of [[l.source, from], [l.target, to]] as const)
      ends.set(`${id}:${s}`, [...(ends.get(`${id}:${s}`) ?? []), l]);
    return { l, a, b, from, to } as const;
  });
  const port = (id: string, s: string, l: ArchLink) => {
    // Only the lines shown by default share a side; a lit one takes the middle.
    const list = (ends.get(`${id}:${s}`) ?? []).filter((q) => main.has(linkKey(q)));
    const box = at.get(id)!;
    if (!list.includes(l)) return box.x + nodeW / 2;
    list.sort((p, q) => at.get(p.source === id ? p.target : p.source)!.x - at.get(q.source === id ? q.target : q.source)!.x);
    return box.x + nodeW * (0.25 + (0.5 * (list.indexOf(l) + 1)) / (list.length + 1));
  };
  const paths = sides.map(({ l, a, b, from, to }) => {
    const x1 = port(l.source, from, l);
    const x2 = port(l.target, to, l);
    const y1 = from === "top" ? a.y : a.y + NODE_H;
    const y2 = to === "top" ? b.y : b.y + NODE_H;
    if (a.row === b.row) {
      const y = y1 + 36;
      return { l, d: `M${x1},${y1} C${x1},${y} ${x2},${y} ${x2},${y2}` };
    }
    // A line that skips a row passes beside the parts in it.
    const points: [number, number][] = [[x1, y1]];
    const step = b.row > a.row ? 1 : -1;
    for (let r = a.row + step; r !== b.row; r += step) {
      const y = r * (NODE_H + ROW_GAP) + NODE_H / 2;
      let px = x1 + ((x2 - x1) * (y - y1)) / (y2 - y1);
      for (const box of [...at.values()].filter((q) => q.row === r))
        if (px > box.x - 10 && px < box.x + nodeW + 10)
          px = px - box.x < box.x + nodeW - px ? box.x - gap / 2 : box.x + nodeW + gap / 2;
      points.push([px, y]);
    }
    points.push([x2, y2]);
    let d = `M${x1},${y1}`;
    for (let i = 1; i < points.length; i++) {
      const [xa, ya] = points[i - 1];
      const [xb, yb] = points[i];
      const h = (yb - ya) / 2;
      d += ` C${xa},${ya + h} ${xb},${yb - h} ${xb},${yb}`;
    }
    return { l, d };
  });
  return { at, nodeW, paths, main, height: rows.length * (NODE_H + ROW_GAP) - ROW_GAP + 40 };
}

/** Layers top to bottom, names only; the lines Claude Code drew, solid where
 *  the index records the calls. Select a part to read about it. */
function ArchDiagram({
  map,
  onPage,
  onFile,
}: {
  map: ArchMap;
  onPage: (page: string) => void;
  onFile: (file: string, page?: string | null) => void;
}) {
  const wrap = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(900);
  const [selected, setSelected] = useState<string | null>(null);
  const [hover, setHover] = useState<string | null>(null);
  const [line, setLine] = useState<ArchLink | null>(null);
  useLayoutEffect(() => {
    const el = wrap.current;
    if (!el) return;
    const measure = () => setWidth(Math.min(980, el.clientWidth));
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const drawn = useMemo(() => map.links.filter((l) => l.evidence !== "recorded"), [map]);
  const layout = useMemo(() => layoutArch(map, drawn, width), [map, drawn, width]);
  const focus = hover ?? selected;
  const touches = (l: ArchLink) => !!focus && (l.source === focus || l.target === focus);
  const part = map.components.find((c) => c.id === selected) ?? null;
  const named = (id: string) => map.components.find((c) => c.id === id)?.name ?? id;

  return (
    <section className="arch-diagram" aria-label="Architecture diagram" ref={wrap}>
      <div className="arch-canvas" style={{ width, height: layout.height }}>
        <svg width={width} height={layout.height} aria-hidden="true">
          <defs>
            <marker id="arch-arrow" viewBox="0 0 8 8" refX="7" refY="4" markerUnits="userSpaceOnUse" markerWidth="8" markerHeight="8" orient="auto">
              <path d="M0,0 L8,4 L0,8 z" className="arch-arrow" />
            </marker>
            <marker id="arch-arrow-lit" viewBox="0 0 8 8" refX="7" refY="4" markerUnits="userSpaceOnUse" markerWidth="8" markerHeight="8" orient="auto">
              <path d="M0,0 L8,4 L0,8 z" className="arch-arrow is-lit" />
            </marker>
          </defs>
          {layout.paths.map(({ l, d }) => {
            const lit = touches(l) || line === l;
            if (!lit && !layout.main.has(`${l.source}>${l.target}`)) return null;
            return (
              <g key={`${l.source}>${l.target}`}>
                <path
                  d={d}
                  className={cn("arch-edge", l.evidence === "inferred" && "is-inferred", lit && "is-lit", focus && !lit && "is-dim")}
                  markerEnd={`url(#${lit ? "arch-arrow-lit" : "arch-arrow"})`}
                />
                <path d={d} className="arch-edge-hit" onMouseEnter={() => setLine(l)} onMouseLeave={() => setLine(null)} />
              </g>
            );
          })}
        </svg>
        {map.components.map((c) => {
          const p = layout.at.get(c.id)!;
          return (
            <button
              key={c.id}
              type="button"
              className={cn("arch-node", c.role === "external" && "is-external", selected === c.id && "is-on")}
              style={{ left: p.x, top: p.y, width: layout.nodeW, height: NODE_H }}
              onClick={() => setSelected(selected === c.id ? null : c.id)}
              onMouseEnter={() => setHover(c.id)}
              onMouseLeave={() => setHover(null)}
              aria-pressed={selected === c.id}
            >
              {c.name}
            </button>
          );
        })}
      </div>
      <p className="arch-legend">
        {line ? (
          <>
            <strong>{named(line.source)}</strong> {line.label || "calls"} <strong>{named(line.target)}</strong>
            {line.evidence === "verified" && line.example?.file ? (
              <>
                {" · "}
                <button type="button" className="link-button mono" onClick={() => onFile(line.example!.file!)}>
                  {line.example.file.split("/").pop()}:{line.example.line}
                </button>
              </>
            ) : line.evidence === "inferred" ? (
              " · no call recorded"
            ) : null}
          </>
        ) : (
          <>
            <span className="arch-key" /> calls found in the code
            <span className="arch-key is-inferred" /> Claude Code's reading only
            {layout.main.size < drawn.length && <> · point at a part to see all {drawn.length} lines</>}
          </>
        )}
      </p>
      {part && (
        <div className="arch-detail">
          <div className="arch-detail-head">
            <strong>{part.name}</strong>
            <span className="arch-detail-role">{part.role}</span>
            {part.page && (
              <button type="button" className="link-button" onClick={() => onPage(part.page!)}>
                Open its page
              </button>
            )}
          </div>
          <p>{part.does}</p>
          {(part.paths.length > 0 || part.symbols.length > 0) && (
            <p className="arch-detail-code">
              {part.paths.map((path) => (
                <span key={path} className="mono arch-path">
                  {path}
                </span>
              ))}
              {part.symbols.map((sym) => (
                <button
                  key={`${sym.file}:${sym.line}`}
                  type="button"
                  className="arch-symbol mono"
                  title={`${sym.file}:${sym.line}`}
                  onClick={() => onFile(sym.file, part.page)}
                >
                  {sym.name}
                </button>
              ))}
            </p>
          )}
        </div>
      )}
    </section>
  );
}
