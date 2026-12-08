// Map, Impact and Walkthrough on the repository's own index. Every number,
// name and line comes from the local service; where it has nothing to say,
// the view says so instead of filling in.

import { ArrowLeft, ArrowRight, ChevronDown, Sparkles } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Kbd } from "@/components/ui/kbd";
import { message } from "@/lib/backend";
import { hueFor } from "@/lib/areas";
import { agentName, flattenPages, type Source } from "@/lib/model";
import { repoPath, useStore, viewCheckout } from "@/lib/store";
import { useAreas } from "@/lib/useAreas";
import { BOX_H, routeMap, type MapBox, type MapColumn, type MapLink } from "@/lib/mapRoute";
import { cn } from "@/lib/utils";
import { CodeLines } from "./CodeLines";
import { Markdown } from "./markdown";
import { SourceMark } from "./SourceMark";
import { StatusMark } from "./StatusMark";

interface Anchor {
  file: string;
  line: number;
}

interface GraphNode {
  id: string;
  name: string;
  short: string;
  label?: string;
  file: string;
  line: number;
  end_line?: number | null;
  kind?: string;
  depth: number;
  is_root?: boolean;
  external?: boolean;
  symbol_count?: number;
  importance?: number;
}

interface GraphEdge {
  source: string;
  target: string;
  anchors?: Anchor[];
  weight?: number;
  call_sites?: number;
}

interface Graph {
  available: boolean;
  root?: string;
  truncated?: boolean;
  nodes: GraphNode[];
  edges: GraphEdge[];
  note?: string;
}

/** The thing a view fetches: loading, its value, or why it has none. */
function useFetch<T>(repo: string, path: string | null) {
  const { call } = useStore();
  const [state, setState] = useState<{ value?: T; error?: string; loading: boolean }>({ loading: true });
  useEffect(() => {
    if (!path) return;
    let live = true;
    setState({ loading: true });
    call<T>(repo, "GET", path)
      .then((value) => live && setState({ value, loading: false }))
      .catch((error) => live && setState({ error: message(error), loading: false }));
    return () => {
      live = false;
    };
  }, [repo, path, call]);
  return state;
}

/** Which area a file belongs to (see useAreas). */
function useAreaOf(repo: string) {
  return useAreas(repo).ofFile;
}

/** A long code name may break after a dot or a slash, never through a word. */
function Name({ text, className }: { text: string; className?: string }) {
  // Split after each dot or slash without lookbehind, which Safari 15 lacks.
  const parts = text.replace(/([./])/g, "$1\u0000").split("\u0000").filter(Boolean);
  return (
    <code className={className}>
      {parts.map((p, i) => (
        <span key={i}>
          {p}
          {i < parts.length - 1 && <wbr />}
        </span>
      ))}
    </code>
  );
}

/** A symbol's name as a person reads it: no file path, and no internal scope
 *  marker such as "(_codenib_l375_c4)" that the index adds to nested code. */
const shortName = (name: string) =>
  (name.split(":").pop() ?? name).replace(/\(_codenib_l\d+_c\d+\)/g, "()").replace(/\(\)\(\)$/, "()");

/** Calls lead from function to function; a field or type alias (str, _VT)
 *  is not a step a reader can follow. */
const isStep = (node: { kind?: string }) => !["field", "variable", "attribute", "type_alias"].includes(node.kind ?? "");

function Empty({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="view">
      <h1 className="view-title">
        {title} <span className="two-tone">{children}</span>
      </h1>
    </div>
  );
}

/** A view whose data could not be read: say so, never "nothing here". */
function Failed({ title, repo, error }: { title: string; repo: string; error: string }) {
  const { restart } = useStore();
  const [busy, setBusy] = useState(false);
  return (
    <div className="view">
      <h1 className="view-title">
        {title} <span className="two-tone">CodeNib could not read this page's code.</span>
      </h1>
      <p className="view-sub">{error}</p>
      <div>
        <Button
          size="sm"
          variant="outline"
          disabled={busy}
          onClick={() => {
            setBusy(true);
            void restart(repo).finally(() => setBusy(false));
          }}
        >
          {busy ? "Restarting…" : "Restart CodeNib for this repository"}
        </Button>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- Map

function AreaMap({ columns, links, onOpen }: { columns: MapColumn[]; links: MapLink[]; onOpen: (b: MapBox) => void }) {
  const wrap = useRef<HTMLDivElement>(null);
  const [available, setAvailable] = useState(1000);
  const [hover, setHover] = useState<MapLink | null>(null);
  useLayoutEffect(() => {
    const el = wrap.current;
    if (!el) return;
    const measure = () => setAvailable(Math.min(1100, el.clientWidth));
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  const map = useMemo(() => routeMap(columns, links, available), [columns, links, available]);
  const title = (id: string) => map.placed.find((p) => p.box.id === id)?.box.title ?? id;

  return (
    <section className="map-section" aria-label="Areas and the calls between them" ref={wrap}>
      <div className="area-map" style={{ width: map.width, height: map.height }}>
        {columns.map((c, i) =>
          c.head ? (
            <div key={i} className="area-head" style={{ left: map.colX(i), width: map.boxW, height: map.head }}>
              <span className="area-mark" style={{ background: c.head.hue }} aria-hidden="true" />
              <span className="area-head-title">{c.head.title}</span>
              <span className="area-head-meta">{c.head.meta}</span>
            </div>
          ) : null,
        )}
        <svg className="map-links" width={map.width} height={map.height} aria-hidden="true">
          {map.routes.map((r) => (
            <polyline
              key={`${r.link.source}>${r.link.target}`}
              className={cn("map-route", hover && hover !== r.link && "is-dim")}
              data-from={r.link.source}
              data-to={r.link.target}
              points={r.points.map((p) => p.join(",")).join(" ")}
              style={{ stroke: r.hue, strokeWidth: r.width }}
            />
          ))}
          {map.routes.map((r) => (
            <polyline
              key={`${r.link.source}>${r.link.target}-hit`}
              className="map-hit"
              points={r.points.map((p) => p.join(",")).join(" ")}
              onMouseEnter={() => setHover(r.link)}
              onMouseLeave={() => setHover(null)}
            />
          ))}
        </svg>
        {map.placed.map(({ box, x, y }) => (
          <button
            key={box.id}
            type="button"
            data-map={box.id}
            className={cn("map-area", box.here && "is-here", box.changed && "is-changed")}
            style={{ "--hue": box.hue, left: x, top: y, width: map.boxW, height: BOX_H } as CSSProperties}
            onClick={() => onOpen(box)}
            title={box.changed ? `${box.title}: this checkout changed code here` : box.title}
          >
            <span className="map-area-title">
              <span className="area-mark" aria-hidden="true" />
              <span className="map-area-name">{box.title}</span>
            </span>
            <span className="map-area-meta">{box.meta}</span>
          </button>
        ))}
      </div>
      <p className="map-caption" aria-live="polite">
        {hover ? (
          <>
            <strong>{title(hover.source)}</strong> calls <strong>{title(hover.target)}</strong> {hover.calls}{" "}
            {hover.calls === 1 ? "time" : "times"}.
            {hover.example && (
              <>
                {" "}
                For example at{" "}
                <span className="mono">
                  {hover.example.file.split("/").pop()}:{hover.example.line}
                </span>
                .
              </>
            )}
          </>
        ) : (
          <span className="map-hint">Point at a line to see how many calls it carries; select a box to open its page.</span>
        )}
      </p>
    </section>
  );
}

function PageCalls({ repo, pageId }: { repo: string; pageId: string }) {
  const { data } = useStore();
  const graph = useFetch<Graph>(repo, repoPath(data[repo], `/wiki/${encodeURIComponent(pageId)}/graph`));
  const areaOf = useAreaOf(repo);
  if (graph.loading || !graph.value?.available) return null;
  const byId = new Map(graph.value.nodes.map((n) => [n.id, n]));
  const calls = graph.value.edges.filter((e) => byId.has(e.source) && byId.has(e.target));
  return (
    <section className="pg-section" aria-label="Calls inside this page">
      <h2 className="view-h2">
        Inside this page.{" "}
        <span className="two-tone">
          {graph.value.nodes.length} symbols and {calls.length === 0 ? "no recorded calls" : `the ${calls.length} calls`} between them.
        </span>
      </h2>
      <ul className="impact-rows">
        {calls.map((e, i) => {
          const a = byId.get(e.source)!;
          const b = byId.get(e.target)!;
          const site = e.anchors?.[0];
          return (
            <li key={i} className="impact-row">
              <span className="area-mark" style={{ background: areaOf(a.file).hue }} aria-hidden="true" />
              <span className="impact-row-main">
                <Name text={shortName(a.name)} className="impact-row-name" />
                <span className="impact-row-what">
                  calls <code>{shortName(b.name)}</code>
                  {site && (
                    <>
                      {" "}
                      at <SourceMark repo={repo} file={site.file} start={site.line} />
                    </>
                  )}
                </span>
              </span>
              <span className="impact-row-area">{areaOf(a.file).label}</span>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

// ---------------------------------------------------------------- Architecture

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

/** The repository's architecture as Claude Code drew it and CodeNib checked it. */
function ArchitectureMap({ repo, onReady }: { repo: string; onReady?: (ready: boolean) => void }) {
  const { call, data, go, view: shown } = useStore();
  const d = data[repo];
  const path = repoPath(d, "/architecture");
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

  if (error) return <p className="view-sub">The architecture could not be read: {error}</p>;
  if (!state) return null;
  if (state.status === "none")
    return state.available ? (
      <section className="arch-empty">
        <p>
          <strong>Architecture.</strong> Claude Code can read this repository and draw its parts, what each does and how
          work passes between them, in about a minute. CodeNib then checks every line it draws against the calls the
          index recorded.
        </p>
        <Button size="sm" onClick={draw}>
          <Sparkles /> Draw the architecture
        </Button>
      </section>
    ) : null;
  if (state.status === "drawing")
    return (
      <section className="arch-empty" role="status">
        <p>
          <StatusMark status="working" /> Claude Code is reading the repository to draw its architecture ·{" "}
          <Clock since={state.started} />
        </p>
      </section>
    );
  if (state.status === "failed")
    return (
      <section className="arch-empty">
        <p>The architecture was not drawn: {state.error}</p>
        <Button size="sm" variant="outline" onClick={draw}>
          Try again
        </Button>
      </section>
    );
  if (!map) return null;

  return (
    <div className="arch">
      <h1 className="view-title">Architecture.</h1>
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
      </p>
    </div>
  );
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

export function MapView({ repo, pageId }: { repo: string; pageId: string }) {
  const { data, go, repos, overlays, view: shown } = useStore();
  const checkout = viewCheckout(shown);
  const overlayState = checkout ? overlays[checkout] : undefined;
  const changed = overlayState?.status === "ready" ? overlayState.overlay : null;
  const changedPages = new Set((changed?.pages ?? []).map((p) => p.id));
  const changedFiles = new Set(changed?.files ?? []);
  const d = data[repo];
  const name = repos.find((r) => r.path === repo)?.name ?? "";
  const [hasArch, setHasArch] = useState(false);
  const [filesOpen, setFilesOpen] = useState(false);
  const outline = useFetch<{
    available: boolean;
    areas: { id: string; title: string; symbols: number; files: number }[];
    links: { source: string; target: string; calls: number; example?: { anchor?: Anchor } }[];
  }>(repo, repoPath(d, "/wiki-map"));
  const modules = useFetch<Graph>(repo, outline.loading || outline.value?.available ? null : repoPath(d, "/modulemap"));
  const { ofFile, derived } = useAreas(repo);
  const outlineIds = (outline.value?.areas ?? []).map((a) => a.id);
  // A file box opens the module page whose folder holds the file.
  const modulePages = flattenPages(d?.tree?.pages ?? [])
    .filter((p) => p.id.startsWith("mod__"))
    .sort((a, b) => b.title.length - a.title.length);
  const pageOf = (file: string) => modulePages.find((p) => file.startsWith(`${p.title.replace(/\/$/, "")}/`))?.id ?? "";

  const view = useMemo(() => {
    if (outline.value?.available) {
      const boxes = outline.value.areas.map<MapBox>((a) => ({
        id: a.id,
        title: a.title,
        meta: `${a.symbols} symbols · ${a.files} files`,
        hue: hueFor(a.id, outlineIds),
        page: a.id,
        here: a.id === pageId,
        changed: changedPages.has(a.id),
      }));
      // Two areas a column keeps names readable.
      const columns: MapColumn[] = [];
      for (let i = 0; i < boxes.length; i += 2) columns.push({ boxes: boxes.slice(i, i + 2) });
      return {
        title: `${boxes.length} areas of ${name} and the calls between them.`,
        note: "",
        columns,
        links: outline.value.links.map<MapLink>((l) => ({ source: l.source, target: l.target, calls: l.calls, example: l.example?.anchor })),
      };
    }
    const graph = modules.value;
    if (!graph?.available || !derived) return null;
    const files = graph.nodes
      .filter((n) => !n.external && (n.kind ?? "file") === "file")
      .sort((a, b) => (b.symbol_count ?? 0) - (a.symbol_count ?? 0) || a.file.localeCompare(b.file))
      .slice(0, 12);
    const shown = new Set(files.map((f) => f.id));
    const columns: MapColumn[] = derived.areas
      .map((area) => {
        const boxes = files
          .filter((f) => derived.byFile[f.file] === area.id)
          .map<MapBox>((f) => ({
            id: f.id,
            title: f.file.split("/").pop() ?? f.file,
            meta: `${f.symbol_count ?? 0} symbols`,
            hue: ofFile(f.file).hue,
            page: pageOf(f.file),
            here: false,
            changed: changedFiles.has(f.file),
          }));
        return {
          head: { title: area.title, meta: `${area.files.length} files`, hue: ofFile(area.files[0]).hue },
          boxes,
        };
      })
      .filter((c) => c.boxes.length);
    const between = graph.edges
      .filter((e) => shown.has(e.source) && shown.has(e.target) && e.source !== e.target)
      .sort((a, b) => (b.call_sites ?? b.weight ?? 1) - (a.call_sites ?? a.weight ?? 1));
    // Every link at once is a tangle; the busiest ones carry the shape.
    const kept = between.slice(0, 16);
    return {
      title: `The ${files.length} largest files of ${name}, in ${columns.length} ${columns.length === 1 ? "area" : "areas"} of code that call each other.`,
      note: between.length > kept.length ? `The ${kept.length} busiest of ${between.length} links are drawn.` : "",
      columns,
      links: kept.map<MapLink>((e) => ({
        source: e.source,
        target: e.target,
        calls: e.call_sites ?? e.weight ?? 1,
        example: e.anchors?.[0],
      })),
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [outline.value, modules.value, derived, name, pageId, ofFile, outlineIds.join(","), modulePages.length, changed]);

  // The repository's own Map leads with its architecture; once there is one,
  // the file map waits behind a line. A page's Map is about that page.
  const top = pageId === "overview";
  const arch = top && <ArchitectureMap repo={repo} onReady={setHasArch} />;
  const folded = top && hasArch && !filesOpen;
  if (folded)
    return (
      <div className="view">
        {arch}
        <button type="button" className="link-button arch-files" onClick={() => setFilesOpen(true)}>
          Show the file map: the largest files and the calls between them
        </button>
      </div>
    );
  if (outline.loading || (!outline.value?.available && modules.loading))
    return (
      <div className="view">
        {arch}
        <Empty title="Map.">Reading the index…</Empty>
      </div>
    );
  if (!view)
    return (
      <div className="view">
        {arch}
        <Empty title="Map.">
          {modules.error || "This repository has no symbol graph yet. Add it again with Build analysis tools on."}
        </Empty>
      </div>
    );
  return (
    <div className="view">
      {arch}
      <h1 className={cn("view-title", hasArch && top && "arch-files-title")}>
        Map. <span className="two-tone">{view.title}</span>
      </h1>
      <p className="view-sub">
        {outline.value?.available
          ? "Areas from the Wiki's outline."
          : "No outline yet, so areas are the groups of files that call each other most, each named after its most central file."}{" "}
        A line's width follows how many calls it carries; its colour is the calling area.{view.note ? ` ${view.note}` : ""}
      </p>
      <AreaMap
        columns={view.columns}
        links={view.links}
        onOpen={(box) => box.page && go({ kind: "page", repo, page: box.page, checkout })}
      />
      <PageCalls repo={repo} pageId={pageId} />
    </div>
  );
}

// ---------------------------------------------------------------- Impact

const DISTANCE = ["", "1 call away", "2 calls away", "3 calls away"];

function words(n: number) {
  return ["no", "one", "two", "three", "four", "five", "six"][n] ?? String(n);
}

export function ImpactView({ repo, pageId }: { repo: string; pageId: string }) {
  const { data } = useStore();
  const d = data[repo];
  const boundary = useFetch<{ available: boolean; focus: { symbol: string; file: string; line: number; degree: number }[] }>(
    repo,
    repoPath(d, `/wiki/${encodeURIComponent(pageId)}/boundary`),
  );
  const [symbol, setSymbol] = useState<string | null>(null);
  const chosen = symbol ?? boundary.value?.focus?.[0]?.symbol ?? null;
  const callers = useFetch<Graph>(
    repo,
    chosen ? repoPath(d, `/codemap?symbol=${encodeURIComponent(chosen)}&direction=callers&depth=3&max_nodes=60`) : null,
  );
  const callees = useFetch<Graph>(
    repo,
    chosen ? repoPath(d, `/codemap?symbol=${encodeURIComponent(chosen)}&direction=callees&depth=1&max_nodes=30`) : null,
  );
  const areaOf = useAreaOf(repo);
  const [focus, setFocus] = useState<string | null>(null);
  const wrap = useRef<HTMLDivElement>(null);
  const [lines, setLines] = useState<{ key: string; d: string; hue: string; from: string }[]>([]);

  const graph = callers.value;
  const root = graph?.nodes.find((n) => n.depth === 0);
  const rows = useMemo(() => {
    if (!graph) return [];
    const byId = new Map(graph.nodes.map((n) => [n.id, n]));
    return graph.nodes
      .filter((n) => n.depth > 0 && n.depth <= 3 && (n.kind ?? "") !== "file")
      .map((n) => {
        const edge = graph.edges.find((e) => e.source === n.id && byId.get(e.target)?.depth === n.depth - 1);
        return { node: n, calls: edge ? byId.get(edge.target) : undefined, site: edge?.anchors?.[0] };
      });
  }, [graph]);
  const areaCount = new Set(rows.map((r) => areaOf(r.node.file).id || "none")).size;

  useLayoutEffect(() => {
    const el = wrap.current;
    if (!el) return;
    const measure = () => {
      const box = el.getBoundingClientRect();
      const pos = (id: string) => el.querySelector<HTMLElement>(`[data-node="${CSS.escape(id)}"]`)?.getBoundingClientRect();
      const next: typeof lines = [];
      for (const r of rows) {
        if (!r.calls) continue;
        const a = pos(r.node.id);
        const b = pos(r.calls.id);
        if (!a || !b) continue;
        const x1 = a.right - box.left;
        const y1 = a.top + a.height / 2 - box.top;
        const x2 = b.left - box.left - 6;
        const y2 = b.top + b.height / 2 - box.top;
        const mid = (x1 + x2) / 2;
        next.push({ key: r.node.id, d: `M ${x1} ${y1} C ${mid} ${y1} ${mid} ${y2} ${x2} ${y2}`, hue: areaOf(r.node.file).hue, from: r.node.id });
      }
      setLines(next);
    };
    measure();
    let frame = 0;
    const observer = new ResizeObserver(() => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(measure);
    });
    observer.observe(el);
    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
    };
  }, [rows, areaOf]);

  const lit = useMemo(() => {
    const on = new Set<string>();
    let current = rows.find((r) => r.node.id === focus);
    while (current) {
      on.add(current.node.id);
      if (!current.calls) break;
      on.add(current.calls.id);
      const next = current.calls.id;
      current = rows.find((r) => r.node.id === next);
    }
    return on;
  }, [rows, focus]);

  if (boundary.loading) return <Empty title="Impact.">Reading the index…</Empty>;
  if (boundary.error) return <Failed title="Impact." repo={repo} error={boundary.error} />;
  if (!boundary.value?.available || !boundary.value.focus?.length)
    return <Empty title="Impact.">This page names no symbols the symbol graph knows, so there is nothing to trace yet.</Empty>;

  const least = graph?.truncated ? "at least " : "";
  const n = rows.length;
  const columns = [3, 2, 1].map((depth) => ({ depth, rows: rows.filter((r) => r.node.depth === depth) })).filter((c) => c.rows.length);
  const target = root ? shortName(root.name) : chosen ? shortName(chosen) : "";
  const calledBy = (callees.value?.nodes ?? []).filter((x) => x.depth === 1);

  return (
    <div className="view">
      <h1 className="view-title">
        Impact.{" "}
        <span className="two-tone">
          {callers.loading
            ? "Tracing the callers…"
            : n === 0
              ? `Nothing in the index calls ${target}.`
              : `A change to ${target} reaches ${least}${n} caller${n === 1 ? "" : "s"} in ${words(areaCount)} area${areaCount === 1 ? "" : "s"}.`}
        </span>
      </h1>
      <div className="impact-pick">
        <span className="view-sub-inline">If you change</span>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <button type="button" className="pick" aria-label="Choose the symbol you would change">
              <span className="area-mark" style={{ background: areaOf(root?.file ?? "").hue }} aria-hidden="true" />
              <code>{target}</code>
              <ChevronDown />
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="start" className="pick-menu">
            <DropdownMenuLabel>Symbols this page names</DropdownMenuLabel>
            {boundary.value.focus.map((f) => (
              <DropdownMenuItem key={f.symbol} onSelect={() => setSymbol(f.symbol)}>
                <span className="area-mark" style={{ background: areaOf(f.file).hue }} aria-hidden="true" />
                <code>{shortName(f.symbol)}</code>
                <span className="pick-n">{f.degree} links</span>
              </DropdownMenuItem>
            ))}
          </DropdownMenuContent>
        </DropdownMenu>
        <span className="view-sub-inline">
          these callers run it, up to three calls away. They are the calls the index records
          {d?.info?.commit_short ? (
            <>
              {" "}
              at <span className="mono">{d.info.commit_short}</span>
            </>
          ) : null}
          .
        </span>
      </div>

      {callers.error && <p className="view-sub">{callers.error}</p>}
      {n > 0 && root && (
        <div className="impact-diagram" ref={wrap}>
          <svg className="impact-lines" aria-hidden="true">
            {lines.map((l) => (
              <path key={l.key} d={l.d} className={cn("impact-line", focus && !lit.has(l.from) && "is-dim")} style={{ stroke: l.hue }} />
            ))}
          </svg>
          {columns.map((col) => (
            <div key={col.depth} className="impact-col">
              <div className="impact-col-head">{DISTANCE[col.depth]}</div>
              {col.rows.map((r) => (
                <button
                  key={r.node.id}
                  type="button"
                  data-node={r.node.id}
                  className={cn("impact-node", focus && !lit.has(r.node.id) && "is-dim", focus === r.node.id && "is-focus")}
                  style={{ "--hue": areaOf(r.node.file).hue } as CSSProperties}
                  onMouseEnter={() => setFocus(r.node.id)}
                  onMouseLeave={() => setFocus(null)}
                  onFocus={() => setFocus(r.node.id)}
                  onBlur={() => setFocus(null)}
                >
                  <span className="area-mark" aria-hidden="true" />
                  {shortName(r.node.name)}
                </button>
              ))}
            </div>
          ))}
          <div className="impact-col is-target">
            <div className="impact-col-head">The change</div>
            <div data-node={root.id} className="impact-node is-target" style={{ "--hue": areaOf(root.file).hue } as CSSProperties}>
              <span className="area-mark" aria-hidden="true" />
              {shortName(root.name)}
            </div>
            <SourceMark repo={repo} file={root.file} start={root.line} end={root.end_line ?? undefined} className="impact-target-mark" />
          </div>
        </div>
      )}

      <div className="impact-lists">
        <section aria-label="Callers">
          <h2 className="view-h2">
            Callers. <span className="two-tone">Where each one calls in.</span>
          </h2>
          {[1, 2, 3].map((depth) => {
            const group = rows.filter((r) => r.node.depth === depth);
            if (!group.length) return null;
            return (
              <div key={depth} className="impact-group">
                <div className="impact-group-head">
                  {DISTANCE[depth]} <span className="inbox-n">{group.length}</span>
                </div>
                <ul className="impact-rows">
                  {group.map((r) => (
                    <li
                      key={r.node.id}
                      className={cn("impact-row", focus === r.node.id && "is-focus")}
                      onMouseEnter={() => setFocus(r.node.id)}
                      onMouseLeave={() => setFocus(null)}
                    >
                      <span className="area-mark" style={{ background: areaOf(r.node.file).hue }} aria-hidden="true" />
                      <span className="impact-row-main">
                        <Name text={shortName(r.node.name)} className="impact-row-name" />
                        {r.calls && (
                          <span className="impact-row-what">
                            calls <code>{shortName(r.calls.name)}</code>
                            {r.site && (
                              <>
                                {" "}
                                at <SourceMark repo={repo} file={r.site.file} start={r.site.line} />
                              </>
                            )}
                          </span>
                        )}
                      </span>
                      <span className="impact-row-area">{areaOf(r.node.file).label}</span>
                    </li>
                  ))}
                </ul>
              </div>
            );
          })}
        </section>
        <section aria-label="What it calls">
          <h2 className="view-h2">
            It uses. <span className="two-tone">What {target} calls or names.</span>
          </h2>
          {calledBy.length === 0 && <p className="view-sub">The index records nothing it calls or names.</p>}
          <ul className="impact-rows">
            {calledBy.map((c) => {
              const edge = callees.value?.edges.find((e) => e.target === c.id);
              const site = edge?.anchors?.[0];
              return (
                <li key={c.id} className="impact-row is-callee">
                  <span className="area-mark" style={{ background: areaOf(c.file).hue }} aria-hidden="true" />
                  <span className="impact-row-main">
                    <Name text={shortName(c.name)} className="impact-row-name" />
                    {site && (
                      <span className="impact-row-what">
                        at <SourceMark repo={repo} file={site.file} start={site.line} />
                      </span>
                    )}
                  </span>
                  <span className="impact-row-area">{areaOf(c.file).label}</span>
                </li>
              );
            })}
          </ul>
        </section>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- Walkthrough

interface Step {
  node: GraphNode;
  next?: { node: GraphNode; site?: Anchor };
}

/** The longest chain of calls through the page's own graph, at most six. */
function chainOf(graph: Graph): Step[] {
  const byId = new Map(graph.nodes.filter(isStep).map((n) => [n.id, n]));
  const out = new Map<string, GraphEdge[]>();
  const into = new Set<string>();
  for (const e of graph.edges) {
    if (!byId.has(e.source) || !byId.has(e.target) || e.source === e.target) continue;
    out.set(e.source, [...(out.get(e.source) ?? []), e]);
    into.add(e.target);
  }
  let best: string[] = [];
  const walk = (id: string, path: string[]) => {
    if (path.length > best.length) best = path;
    if (path.length >= 6) return;
    for (const e of out.get(id) ?? []) if (!path.includes(e.target)) walk(e.target, [...path, e.target]);
  };
  const nodes = [...byId.values()];
  const starts = nodes.filter((n) => out.has(n.id) && !into.has(n.id));
  for (const s of starts.length ? starts : nodes.filter((n) => out.has(n.id))) walk(s.id, [s.id]);
  return best.map((id, i) => {
    const nextId = best[i + 1];
    const edge = nextId ? (out.get(id) ?? []).find((e) => e.target === nextId) : undefined;
    return {
      node: byId.get(id)!,
      next: nextId ? { node: byId.get(nextId)!, site: edge?.anchors?.[0] } : undefined,
    };
  });
}

function StepCode({ repo, node, marked = [] }: { repo: string; node: GraphNode; marked?: number[] }) {
  const { data } = useStore();
  // Long enough to reach the call that leads on, in most functions.
  const end = Math.min(node.end_line && node.end_line >= node.line ? node.end_line : node.line + 20, node.line + 60);
  const source = useFetch<Source>(
    repo,
    repoPath(data[repo], `/source?file=${encodeURIComponent(node.file)}&start=${node.line}&end=${end}`),
  );
  const areaOf = useAreaOf(repo);
  return (
    <div className="code-card walk-code" style={{ "--hue": areaOf(node.file).hue } as CSSProperties}>
      <div className="code-head">
        <span className="mono">{node.file}</span>
        <span>
          lines {node.line}–{end}
        </span>
      </div>
      {source.value ? (
        <CodeLines
          text={source.value.content}
          start={source.value.start_line}
          from={Math.max(node.line, source.value.start_line)}
          to={Math.min(end, source.value.end_line)}
          file={node.file}
          highlight={marked}
        />
      ) : (
        <p className="src-pop-wait">{source.error || "Reading the code…"}</p>
      )}
    </div>
  );
}

interface Narration {
  agent: string;
  title: string;
  overview: string;
  steps: { text: string; lines: number[] }[];
  recap: string;
}

/** The words for a page's chain of calls: saved ones, or written on request
 *  by the person's own agent and kept in the repository's .codenib/. */
function useNarration(repo: string, pageId: string, steps: Step[]) {
  const { data, call, agents, taskAgent, setAccountsOpen } = useStore();
  const [narration, setNarration] = useState<Narration | null>(null);
  const [state, setState] = useState<"checking" | "none" | "writing" | "ready" | "failed">("checking");
  const [error, setError] = useState("");
  const path = repoPath(data[repo], "/walk-narration");
  const body = useMemo(
    () => ({
      page: pageId,
      agent: taskAgent,
      steps: steps.map((s) => ({ name: s.node.name, file: s.node.file, line: s.node.line, end_line: s.node.end_line ?? null })),
    }),
    [pageId, steps, taskAgent],
  );
  const ready = steps.length >= 2 && !!path;
  useEffect(() => {
    if (!ready) return;
    let live = true;
    setState("checking");
    call<{ narration: Narration | null }>(repo, "POST", path!, body)
      .then((r) => {
        if (!live) return;
        setNarration(r.narration);
        setState(r.narration ? "ready" : "none");
      })
      .catch(() => live && setState("none"));
    return () => {
      live = false;
    };
    // The steps' identity is in `body`.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [repo, path, ready, pageId, steps]);
  const write = useCallback(async () => {
    const agent = agents?.find((a) => a.id === taskAgent);
    if (agents && (!agent?.installed || !agent.signed_in)) {
      setAccountsOpen(true);
      return;
    }
    setState("writing");
    setError("");
    try {
      const r = await call<{ narration: Narration | null }>(repo, "POST", `${path}?write=1`, body);
      setNarration(r.narration);
      setState(r.narration ? "ready" : "failed");
    } catch (e) {
      setError(message(e));
      setState("failed");
    }
  }, [agents, taskAgent, setAccountsOpen, call, repo, path, body]);
  return { narration, state, error, write, who: agentName(taskAgent) };
}

function WritingClock() {
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    const timer = window.setInterval(() => setSeconds((s) => s + 1), 1000);
    return () => window.clearInterval(timer);
  }, []);
  return <span className="walk-clock">{`${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`}</span>;
}

export function WalkthroughView({ repo, pageId }: { repo: string; pageId: string }) {
  const { data } = useStore();
  const graph = useFetch<Graph>(repo, repoPath(data[repo], `/wiki/${encodeURIComponent(pageId)}/graph`));
  const steps = useMemo(() => (graph.value?.available ? chainOf(graph.value) : []), [graph.value]);
  const [at, setAt] = useState(0);
  const areaOf = useAreaOf(repo);
  const move = useCallback((delta: number) => setAt((i) => Math.max(0, Math.min(steps.length - 1, i + delta))), [steps.length]);
  const told = useNarration(repo, pageId, steps);
  const words = told.narration;

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement;
      if (target.closest("input, textarea, [contenteditable]") || e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === "ArrowRight") move(1);
      if (e.key === "ArrowLeft") move(-1);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [move]);

  if (graph.loading) return <Empty title="Walkthrough.">Reading the page's calls…</Empty>;
  if (graph.error) return <Failed title="Walkthrough." repo={repo} error={graph.error} />;
  if (steps.length < 2)
    return (
      <Empty title="Walkthrough.">
        This page's functions record no chain of calls to follow. Try a page about one part of the code.
      </Empty>
    );
  const step = steps[Math.min(at, steps.length - 1)];
  const first = shortName(steps[0].node.name);
  const last = shortName(steps[steps.length - 1].node.name);

  return (
    <div className="view walk">
      <h1 className="view-title">
        {words?.title ? (
          <>{words.title}</>
        ) : (
          <>
            Walkthrough.{" "}
            <span className="two-tone">
              From {first} to {last}.
            </span>
          </>
        )}
      </h1>
      {words ? (
        <div className="walk-overview">
          <Markdown text={words.overview} />
          <p className="view-sub">
            {steps.length} steps along calls the index recorded, explained by {agentName(words.agent)} from each
            step's code.
          </p>
        </div>
      ) : (
        <p className="view-sub">
          Built from this page's call graph: {steps.length} functions, one step each, each with the code it runs and
          the call that leads on. The code is read from the repository on this Mac.
        </p>
      )}
      {!words && told.state !== "checking" && (
        <div className="walk-cta" role="status">
          {told.state === "writing" ? (
            <p className="walk-cta-status">
              <StatusMark status="working" /> {told.who} is reading the {steps.length} functions and explaining each
              step. This usually takes under a minute. <WritingClock />
            </p>
          ) : (
            <>
              <p>
                Have {told.who} explain each step: what the function does here and why it makes the next call. It
                reads only these functions' code and keeps the result in the repository's <code>.codenib/</code>.
              </p>
              <Button size="sm" onClick={() => void told.write()}>
                <Sparkles />
                Explain this walkthrough
              </Button>
              {told.state === "failed" && told.error && <p className="add-warn">{told.error}</p>}
            </>
          )}
        </div>
      )}
      <div className="walk-body">
        <ol className="walk-rail" aria-label="Steps">
          {steps.map((s, i) => (
            <li key={s.node.id} className={cn("walk-stop", i === at && "is-on", i < at && "is-past")}>
              <span
                className="walk-seg"
                style={{ background: i < steps.length - 1 ? areaOf(steps[i + 1].node.file).hue : "transparent" }}
                aria-hidden="true"
              />
              <button type="button" onClick={() => setAt(i)} aria-current={i === at ? "step" : undefined}>
                <span className="walk-dot" style={{ "--hue": areaOf(s.node.file).hue } as CSSProperties} aria-hidden="true" />
                <span className="walk-stop-text">
                  <Name text={shortName(s.node.name)} className="walk-stop-name" />
                  <span className="walk-stop-area">{areaOf(s.node.file).label}</span>
                </span>
              </button>
            </li>
          ))}
        </ol>
        <article className="walk-step" aria-live="polite">
          <div className="walk-meta">
            <span>
              Step {at + 1} of {steps.length}
            </span>
            <span className="walk-area">
              <span className="area-mark" style={{ background: areaOf(step.node.file).hue }} aria-hidden="true" />
              {areaOf(step.node.file).name}
            </span>
            <SourceMark repo={repo} file={step.node.file} start={step.node.line} end={step.node.end_line ?? undefined} />
          </div>
          <h2 className="walk-name">
            <code>{shortName(step.node.name)}</code>
          </h2>
          {words?.steps[at]?.text && (
            <div className="walk-text">
              <Markdown text={words.steps[at].text} />
            </div>
          )}
          <StepCode key={step.node.id} repo={repo} node={step.node} marked={words?.steps[at]?.lines ?? []} />
          <div className="walk-next">
            {step.next ? (
              <span>
                It calls <code>{shortName(step.next.node.name)}</code>
                {step.next.site && (
                  <>
                    {" "}
                    at <SourceMark repo={repo} file={step.next.site.file} start={step.next.site.line} />
                  </>
                )}
                .
              </span>
            ) : words?.recap ? (
              <span className="walk-recap">
                <strong>In short.</strong> {words.recap}
              </span>
            ) : (
              <span>This is where the page's chain of calls ends.</span>
            )}
          </div>
          <div className="walk-nav">
            <Button variant="outline" size="sm" disabled={at === 0} onClick={() => move(-1)}>
              <ArrowLeft />
              Previous
            </Button>
            <span className="walk-keys">
              <Kbd>
                <ArrowLeft />
              </Kbd>
              <Kbd>
                <ArrowRight />
              </Kbd>
              to move
            </span>
            <Button size="sm" disabled={at === steps.length - 1} onClick={() => move(1)}>
              Next
              <ArrowRight />
            </Button>
          </div>
        </article>
      </div>
    </div>
  );
}
