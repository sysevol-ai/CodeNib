// SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
// SPDX-License-Identifier: Apache-2.0

import { useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode } from "react";

import type { WikiAreaLink } from "@/lib/api";
import { type ActivityMark, isOpenMark, markRadius, markSummary } from "@/lib/codeActivity";
import type { RouteStop } from "@/lib/mapRoute";
import type { WikiPageState } from "@/lib/visitorWiki";
import { labelLines, neighborhood, type WikiGraph, type WikiGraphEdge, type WikiGraphNode } from "@/lib/wikiGraph";
import "./WikiGraphPane.css";

/** The status line under a map: what is named, and what to know about it. */
export interface MapStatus {
  title: ReactNode;
  detail: ReactNode;
  /** The title is a name from the code. */
  code?: boolean;
}

interface View {
  x: number;
  y: number;
  k: number;
}

interface Point {
  x: number;
  y: number;
}

interface PlacedLabel {
  id: string;
  lines: string[];
  anchor: "start" | "middle" | "end";
  dx: number;
  dy: number;
  /** Where the label sits on screen, for anything placed after it. */
  box: { left: number; right: number; top: number; bottom: number };
  /** Set regular although focused: bold had no room. */
  plain?: boolean;
}

// Geist at the label size averages about this wide per character.
const LABEL_CHAR_PX = 6.1;

let measureContext: CanvasRenderingContext2D | null | undefined;
/** A label's drawn width, where the browser can say; null where it cannot. */
function labelWidth(text: string, weight: number): number | null {
  if (measureContext === undefined) {
    try {
      measureContext = document.createElement("canvas").getContext("2d");
    } catch {
      measureContext = null;
    }
  }
  if (!measureContext) return null;
  measureContext.font = `${weight} 11.5px Geist, system-ui, sans-serif`;
  return measureContext.measureText(text).width;
}
const LABEL_HEIGHT_PX = 15;
const LABEL_LINE_PX = 14;
const LABEL_MARGIN_PX = 8;
const number = new Intl.NumberFormat("en-US");
// Room for the repository name above an embedded map.
const HEADER_PX = 44;

/**
 * Labels hold their on-screen size at any zoom. Each sits on the side facing
 * away from the map's centre, and a label that would land on an earlier one is
 * left out; more important pages are placed first.
 */
function placeLabels(
  nodes: WikiGraphNode[],
  points: Map<string, Point>,
  view: View,
  center: Point,
  paneWidth: number,
  priority: (node: WikiGraphNode) => number,
  /** Where the status line begins: a label below it would be covered. */
  floor = Infinity,
  /** Area labels too try the other sides before they are left out. */
  retryAreas = false,
  /** Where the header ends: a label above it would sit on the header's text. */
  ceiling = -Infinity,
): PlacedLabel[] {
  const taken: { left: number; right: number; top: number; bottom: number }[] = [];
  const placed: PlacedLabel[] = [];
  // Labels also keep off the large marks, so a name never hides a node.
  const marks = nodes
    .filter((node) => node.kind === "area")
    .map((node) => {
      const point = points.get(node.id)!;
      const sx = point.x * view.k + view.x;
      const sy = point.y * view.k + view.y;
      const r = node.radius * view.k;
      return { id: node.id, left: sx - r, right: sx + r, top: sy - r, bottom: sy + r };
    });
  const ordered = nodes
    .filter((node) => priority(node) > 0)
    .sort((a, b) => priority(b) - priority(a) || b.radius - a.radius);
  // "must": a pointed name tries every side (and moves in from the pane's
  // edge) but gives up rather than cover anything; "force": it then takes its
  // usual place, kept inside the pane.
  const placeOne = (
    node: WikiGraphNode,
    factor: number,
    mode: "normal" | "must" | "force" = "normal",
    linesOverride?: string[],
  ): PlacedLabel | null => {
    const force = mode !== "normal";
    const point = points.get(node.id)!;
    const lines = linesOverride ?? labelLines(node.title);
    const extra = (lines.length - 1) * LABEL_LINE_PX;
    // The focused or pointed name is set bold, about 8% wider; it is the one
    // name being read, so its width is measured where the browser can.
    const measured =
      priority(node) >= 3.5 ? Math.max(...lines.map((line) => labelWidth(line, factor > 1 ? 650 : 500) ?? 0)) : 0;
    const width = measured > 0 ? measured + 2 : Math.max(...lines.map((line) => line.length)) * LABEL_CHAR_PX * factor;
    const sx = point.x * view.k + view.x;
    const sy = point.y * view.k + view.y;
    const radius = node.radius * view.k;
    const away = point.x - center.x;
    const beside = Math.abs(away) > 40;
    let anchor: PlacedLabel["anchor"] = !beside ? "middle" : away > 0 ? "start" : "end";
    let dx = !beside ? 0 : away > 0 ? radius + 7 : -(radius + 7);
    const dy = beside ? 4 - extra / 2 : point.y < center.y ? -(radius + 8) - extra : radius + 15;
    // Near an edge of the pane, the label moves to the node's inner side.
    if (anchor === "end" && sx + dx - width < LABEL_MARGIN_PX) {
      anchor = "start";
      dx = radius + 7;
    } else if (anchor === "start" && sx + dx + width > paneWidth - LABEL_MARGIN_PX) {
      anchor = "end";
      dx = -(radius + 7);
    }
    const left = sx + dx - (anchor === "middle" ? width / 2 : anchor === "end" ? width : 0);
    const box = { left, right: left + width, top: sy + dy - 11, bottom: sy + dy - 11 + LABEL_HEIGHT_PX + extra };
    // Widths are estimated from character counts and can run short; page
    // labels keep a few pixels apart so they never touch. Area labels place
    // as they always have.
    const pad = priority(node) <= 2 ? 4 : 0;
    const hits = (other: typeof box) =>
      box.left - pad < other.right && box.right + pad > other.left && box.top < other.bottom && box.bottom > other.top;
    const clash = taken.some(hits) || marks.some((mark) => mark.id !== node.id && hits(mark));
    // A pointed name keeps the pane's margin: it is the one name being read.
    const edge = priority(node) >= 3.5 ? LABEL_MARGIN_PX : 0;
    const outside = box.left < edge || box.right > paneWidth - edge || box.bottom > floor || box.top < ceiling;
    const retry = retryAreas && node.kind === "area" && priority(node) >= 3;
    if ((clash || outside) && priority(node) < 4 && !retry && priority(node) !== 3.5 && !force) return null;
    if (clash || outside) {
      // A label that must show (the focused area's) tries the other side,
      // then above and below, before it is allowed to cover anything.
      const free = (option: { anchor: PlacedLabel["anchor"]; dx: number; dy: number }, strict = true) => {
        let optionLeft = sx + option.dx - (option.anchor === "middle" ? width / 2 : option.anchor === "end" ? width : 0);
        // A pointed or focused name that runs past the pane's side moves in,
        // towards its mark.
        if (force || priority(node) >= 3.5) {
          const shift =
            optionLeft < LABEL_MARGIN_PX
              ? LABEL_MARGIN_PX - optionLeft
              : optionLeft + width > paneWidth - LABEL_MARGIN_PX
                ? paneWidth - LABEL_MARGIN_PX - optionLeft - width
                : 0;
          optionLeft += shift;
          option.dx += shift;
        }
        const optionBox = {
          left: optionLeft,
          right: optionLeft + width,
          top: sy + option.dy - 11,
          bottom: sy + option.dy - 11 + LABEL_HEIGHT_PX + extra,
        };
        const clear =
          optionBox.left >= 0 &&
          optionBox.right <= paneWidth &&
          optionBox.bottom <= floor &&
          optionBox.top >= ceiling &&
          !taken.some((other) => optionBox.left < other.right && optionBox.right > other.left && optionBox.top < other.bottom && optionBox.bottom > other.top) &&
          (!strict ||
          !marks.some(
            (mark) =>
              (mark.id !== node.id || force || priority(node) >= 3.5) &&
              optionBox.left < mark.right &&
              optionBox.right > mark.left &&
              optionBox.top < mark.bottom &&
              optionBox.bottom > mark.top,
          ));
        return clear ? optionBox : null;
      };
      const options: { anchor: PlacedLabel["anchor"]; dx: number; dy: number }[] = [
        ...(force ? [{ anchor, dx, dy }] : []),
        { anchor: anchor === "start" ? "end" : "start", dx: anchor === "start" ? -(radius + 7) : radius + 7, dy: 4 - extra / 2 },
        { anchor: "middle", dx: 0, dy: -(radius + 8) - extra },
        { anchor: "middle", dx: 0, dy: radius + 15 },
      ];
      // Clear of everything if possible; otherwise at least clear of other
      // names and the status line, even if it crosses a mark.
      const found =
        options.map((option) => ({ option, box: free(option) })).find((entry) => entry.box) ??
        (box.bottom > floor && priority(node) >= 4
          ? options.map((option) => ({ option, box: free(option, false) })).find((entry) => entry.box)
          : undefined);
      if (found) return { id: node.id, lines, ...found.option, box: found.box! };
      if (mode === "must" || priority(node) >= 3.5) {
        // All the way round the mark, a step further out each time, before a
        // pointed or focused name may cover anything.
        for (const out of [7, 14, 22, 32]) {
          for (const angle of [0, 180, -90, 90, -30, -150, 30, 150, -60, -120, 60, 120]) {
            const radians = (angle * Math.PI) / 180;
            const cos = Math.cos(radians);
            const sin = Math.sin(radians);
            const reach = radius + out;
            const ringAnchor: PlacedLabel["anchor"] = cos > 0.3 ? "start" : cos < -0.3 ? "end" : "middle";
            const ringDy = reach * sin + (sin > 0.3 ? 11 : sin < -0.3 ? -2 - extra : 4 - extra / 2);
            const option = { anchor: ringAnchor, dx: reach * cos, dy: ringDy };
            const ringBox = free(option);
            if (ringBox) return { id: node.id, lines, ...option, box: ringBox };
          }
        }
      }
      if (priority(node) < 4 && mode !== "force") return null;
    }
    if (mode === "force" || ((clash || outside) && priority(node) >= 4)) {
      // Nowhere is free: of the places round the mark, the one that covers
      // the least of other areas' marks, kept inside the pane and off other
      // names.
      const inPane = (option: { anchor: PlacedLabel["anchor"]; dx: number; dy: number }) => {
        let optionLeft = sx + option.dx - (option.anchor === "middle" ? width / 2 : option.anchor === "end" ? width : 0);
        const shift =
          optionLeft < LABEL_MARGIN_PX
            ? LABEL_MARGIN_PX - optionLeft
            : optionLeft + width > paneWidth - LABEL_MARGIN_PX
              ? paneWidth - LABEL_MARGIN_PX - optionLeft - width
              : 0;
        optionLeft += shift;
        const placedBox = {
          left: optionLeft,
          right: optionLeft + width,
          top: sy + option.dy - 11,
          bottom: sy + option.dy - 11 + LABEL_HEIGHT_PX + extra,
        };
        return { option: { ...option, dx: option.dx + shift }, box: placedBox };
      };
      const coverage = (candidate: typeof box) =>
        marks.reduce((sum, mark) => {
          const w = Math.min(candidate.right, mark.right) - Math.max(candidate.left, mark.left);
          const h = Math.min(candidate.bottom, mark.bottom) - Math.max(candidate.top, mark.top);
          return sum + (w > 0 && h > 0 ? w * h : 0);
        }, 0);
      const ring: { anchor: PlacedLabel["anchor"]; dx: number; dy: number }[] = [{ anchor, dx, dy }];
      for (const out of [7, 14, 22]) {
        for (const angle of [0, 180, -90, 90, -30, -150, 30, 150, -60, -120, 60, 120]) {
          const radians = (angle * Math.PI) / 180;
          const reach = radius + out;
          const cos = Math.cos(radians);
          const sin = Math.sin(radians);
          ring.push({
            anchor: cos > 0.3 ? "start" : cos < -0.3 ? "end" : "middle",
            dx: reach * cos,
            dy: reach * sin + (sin > 0.3 ? 11 : sin < -0.3 ? -2 - extra : 4 - extra / 2),
          });
        }
      }
      // What a place costs: first how deep it cuts into another area's mark;
      // only among places clear of every other mark (by a pixel) does nearness to its own mark
      // decide, so the name reads as its own without covering another.
      const depth = (candidate: typeof box) =>
        marks.reduce((deepest, mark) => {
          if (mark.id === node.id) return deepest;
          const cx = (mark.left + mark.right) / 2;
          const cy = (mark.top + mark.bottom) / 2;
          const r = (mark.right - mark.left) / 2;
          const gap = Math.hypot(Math.max(candidate.left - cx, 0, cx - candidate.right), Math.max(candidate.top - cy, 0, cy - candidate.bottom));
          return Math.max(deepest, r - gap);
        }, 0);
      const cost = (candidate: typeof box) => {
        // Measured on the place grown by 2 px: drawn glyphs run a little past
        // the estimated box.
        const cut = depth({ left: candidate.left - 2, right: candidate.right + 2, top: candidate.top - 2, bottom: candidate.bottom + 2 });
        const away = Math.max(0, Math.hypot(Math.max(candidate.left - sx, 0, sx - candidate.right), Math.max(candidate.top - sy, 0, sy - candidate.bottom)) - radius);
        return (cut > 0 ? (cut + 1) * 1000 + coverage(candidate) : 0) + away;
      };
      const ownMark = marks.find((mark) => mark.id === node.id);
      const overOwn = (candidate: typeof box) =>
        !!ownMark &&
        candidate.left < ownMark.right &&
        candidate.right > ownMark.left &&
        candidate.top < ownMark.bottom &&
        candidate.bottom > ownMark.top;
      const best = ring
        .map(inPane)
        .filter(
          ({ box: candidate }) =>
            candidate.bottom <= floor &&
            candidate.top >= ceiling &&
            !overOwn(candidate) &&
            !taken.some((other) => candidate.left < other.right && candidate.right > other.left && candidate.top < other.bottom && candidate.bottom > other.top),
        )
        .map((entry) => ({ ...entry, cost: cost(entry.box) }))
        .sort((a, b) => a.cost - b.cost)[0];
      // The name on two lines is weighed with it: a nearer, narrower place
      // that covers less of other areas wins.
      const words = node.title.split(" ");
      let twoLines: PlacedLabel | null = null;
      if (!linesOverride && lines.length === 1 && words.length > 1) {
        let pair: string[] = [];
        for (let split = 1; split < words.length; split += 1) {
          const candidate = [words.slice(0, split).join(" "), words.slice(split).join(" ")];
          if (!pair.length || Math.max(...candidate.map((line) => line.length)) < Math.max(...pair.map((line) => line.length))) pair = candidate;
        }
        const placed = placeOne(node, factor, "force", pair);
        if (placed && !overOwn(placed.box)) twoLines = placed;
      }
      if (best && (!twoLines || best.cost <= cost(twoLines.box))) return { id: node.id, lines, ...best.option, box: best.box };
      if (twoLines) return twoLines;
    }
    if (mode === "force" || ((clash || outside) && priority(node) >= 4)) {
      // Its usual place, but never past the pane's side, and where moving in
      // would put it over its own mark, the other side.
      const ownMark = marks.find((mark) => mark.id === node.id);
      const settle = (side: PlacedLabel["anchor"], sideDx: number) => {
        const sideLeft = sx + sideDx - (side === "middle" ? width / 2 : side === "end" ? width : 0);
        const shift =
          sideLeft < LABEL_MARGIN_PX
            ? LABEL_MARGIN_PX - sideLeft
            : sideLeft + width > paneWidth - LABEL_MARGIN_PX
              ? paneWidth - LABEL_MARGIN_PX - sideLeft - width
              : 0;
        const sideBox = { ...box, left: sideLeft + shift, right: sideLeft + shift + width };
        const onOwn =
          (!!ownMark &&
            sideBox.left < ownMark.right &&
            sideBox.right > ownMark.left &&
            sideBox.top < ownMark.bottom &&
            sideBox.bottom > ownMark.top) ||
          sideBox.top < ceiling;
        return { placed: { id: node.id, lines, anchor: side, dx: sideDx + shift, dy, box: sideBox }, onOwn };
      };
      const usual = settle(anchor, dx);
      if (!usual.onOwn || anchor === "middle") return usual.placed;
      const other = settle(anchor === "start" ? "end" : "start", anchor === "start" ? -(radius + 7) : radius + 7);
      return other.onOwn ? usual.placed : other.placed;
    }
    return { id: node.id, lines, anchor, dx, dy, box };
    };
  // A pointed or focused name keeps a little room round it: the names placed
  // after it are only estimated, and must not run into it.
  const room = (node: WikiGraphNode, box: PlacedLabel["box"]) =>
    priority(node) >= 3.5 ? { left: box.left - 6, right: box.right + 6, top: box.top - 2, bottom: box.bottom + 2 } : box;
  for (const node of ordered) {
    // A pointed name is set bold; if bold finds no place it is set regular,
    // so pointing never takes an area's name away.
    const factors = priority(node) === 3.5 ? [1.08, 1] : [priority(node) >= 4 ? 1.08 : 1];
    let done = false;
    for (const factor of factors) {
      const found = placeOne(node, factor);
      if (found) {
        taken.push(room(node, found.box));
        placed.push({ ...found, plain: factor === 1 && priority(node) === 3.5 ? true : undefined });
        done = true;
        break;
      }
    }
    // As in production, a pointed name always shows. Set regular, it tries
    // every side on one line and on two, and only where nothing is free
    // takes its usual place.
    if (!done && priority(node) === 3.5) {
      const words = node.title.split(" ");
      const layouts: (string[] | undefined)[] = [undefined];
      if (labelLines(node.title).length === 1 && words.length > 1) {
        let best: string[] = [node.title];
        for (let split = 1; split < words.length; split += 1) {
          const pair = [words.slice(0, split).join(" "), words.slice(split).join(" ")];
          if (best.length === 1 || Math.max(...pair.map((line) => line.length)) < Math.max(...best.map((line) => line.length))) best = pair;
        }
        layouts.push(best);
      }
      const forced =
        layouts.map((lines) => placeOne(node, 1, "must", lines)).find(Boolean) ?? placeOne(node, 1, "force");
      if (forced) {
        taken.push(room(node, forced.box));
        placed.push({ ...forced, plain: true });
      }
    }
  }
  return placed;
}

interface Curve {
  start: Point;
  control: Point;
  end: Point;
}

/** The bend between two nodes, so two-way references stay two visible lines. */
function edgeCurve(a: Point, b: Point, ar: number, br: number, curved: boolean): Curve {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const length = Math.max(Math.hypot(dx, dy), 1);
  const ux = dx / length;
  const uy = dy / length;
  const start = { x: a.x + ux * ar, y: a.y + uy * ar };
  const end = { x: b.x - ux * (br + (curved ? 3 : 0)), y: b.y - uy * (br + (curved ? 3 : 0)) };
  const bend = curved ? Math.min(length * 0.12, 34) : 0;
  const control = { x: (start.x + end.x) / 2 - uy * bend, y: (start.y + end.y) / 2 + ux * bend };
  return { start, control, end };
}

/** A curved path between two nodes, so two-way references stay two visible lines. */
function edgePath(a: Point, b: Point, ar: number, br: number, curved: boolean): string {
  const { start, control, end } = edgeCurve(a, b, ar, br, curved);
  if (!curved) return `M${start.x} ${start.y}L${end.x} ${end.y}`;
  return `M${start.x} ${start.y}Q${control.x} ${control.y} ${end.x} ${end.y}`;
}

function curvePoint({ start, control, end }: Curve, t: number): Point {
  const u = 1 - t;
  return {
    x: u * u * start.x + 2 * u * t * control.x + t * t * end.x,
    y: u * u * start.y + 2 * u * t * control.y + t * t * end.y,
  };
}

/** The route's areas in the order it visits them, as one legend swatch. */
function routeSwatch(stops: RouteStop[], byId: Map<string, WikiGraphNode>): string {
  const colors = [...new Set(stops.map((stop) => byId.get(stop.areaId)?.color).filter(Boolean))];
  if (colors.length < 2) return colors[0] ?? "transparent";
  const step = 100 / colors.length;
  return `linear-gradient(90deg, ${colors
    .map((color, index) => `${color} ${(index * step).toFixed(1)}% ${((index + 1) * step).toFixed(1)}%`)
    .join(", ")})`;
}

/** How long the token takes to cross from one area to the next. */
export const ROUTE_TRAVEL_MS = 720;
// Geist Mono at 13 px is about this wide per character.
const ROUTE_CHAR_PX = 7.9;
const ROUTE_LINE_PX = 16;

interface Box {
  left: number;
  right: number;
  top: number;
  bottom: number;
}

const overlaps = (a: Box, b: Box) =>
  a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;

const referenceWidth = (link?: WikiAreaLink) => 0.8 + Math.log10(Math.max(link?.weight ?? 1, 1)) * 0.9;

/**
 * The Wiki as one picture: pages are nodes, and heavy lines are references the
 * code index recorded between areas (calls, field reads, type uses). Choosing a
 * page never moves the camera, so the reader keeps their place in the map.
 */
export default function WikiGraphPane({
  graph,
  activeId,
  hasReferences,
  note,
  onRetry,
  onPick,
  onOpenReference,
  onHide,
  onResizeReader,
  embedded = false,
  header,
  idle,
  states,
  arrived,
  describe,
  readonly = false,
  live = false,
  still = false,
  surveying = false,
  legend,
  activity,
  route,
  routeLegend,
  onRoute,
  retryAreaLabels = false,
  extraControls,
}: {
  graph: WikiGraph;
  activeId: string;
  hasReferences: boolean;
  /** Why the map shows no recorded references, in the reader's terms. */
  note: string | null;
  onRetry?: () => void;
  onPick: (id: string) => void;
  onOpenReference: (link: WikiAreaLink) => void;
  onHide?: () => void;
  onResizeReader?: (delta: number) => void;
  /** Inside a page rather than a workspace: the page keeps the wheel and touch. */
  embedded?: boolean;
  header?: ReactNode;
  /** What the status line says when nothing is under the pointer. */
  idle?: MapStatus;
  /** A Wiki being written: each page is planned, being written, ready or withheld. */
  states?: Record<string, WikiPageState>;
  /** Pages that became ready while this map was open; each blooms once. */
  arrived?: ReadonlySet<string>;
  /** What the status line says about a node under the pointer. */
  describe?: (node: WikiGraphNode) => MapStatus | null;
  /** A picture of the source: nothing to open, so nodes are not links. */
  readonly?: boolean;
  /** Nodes fade in as they first appear, and references draw in once. */
  live?: boolean;
  /** The run has gone quiet: running marks stop moving. */
  still?: boolean;
  /** A page that is not a node (the Overview) is being written about all of them. */
  surveying?: boolean;
  /** Replaces the line-style legend. */
  legend?: ReactNode;
  /** Pages with open issues, open pull requests or several recent changes on their code. */
  activity?: Record<string, ActivityMark>;
  /**
   * The Overview's main path, drawn up to stop `at`. With `animate`, a token
   * carries each new call across the map; without it the route is drawn whole.
   */
  route?: { stops: RouteStop[]; at: number; animate: boolean };
  /** The route this map replays, for the legend, also while it is not drawn. */
  routeLegend?: RouteStop[];
  /** Opens the page that tells the path in words. */
  onRoute?: () => void;
  /** Area labels try other sides before they are left out (the free map). */
  retryAreaLabels?: boolean;
  /** Shown before Fit: the switch to the field drawing. */
  extraControls?: ReactNode;
}) {
  const paneRef = useRef<HTMLElement>(null);
  const svgRef = useRef<SVGSVGElement>(null);
  const [size, setSize] = useState({ width: 0, height: 0 });
  // Null until the reader pans or zooms; until then the view is the fitted one.
  const [movedView, setMovedView] = useState<View | null>(null);
  const [hoverNode, setHoverNode] = useState<string | null>(null);
  const [hoverEdge, setHoverEdge] = useState<WikiGraphEdge | null>(null);
  const drag = useRef<{ x: number; y: number; moved: boolean } | null>(null);
  const tokenRef = useRef<SVGGElement>(null);
  const newestHopRef = useRef<SVGPathElement>(null);

  const byId = useMemo(() => new Map(graph.nodes.map((node) => [node.id, node])), [graph]);
  // On a home map, the area the reader points at becomes the map's focus:
  // its ring, its name and its pages, matching what the status line tells.
  const pointedArea = embedded && hoverNode && byId.get(hoverNode)?.kind === "area" ? hoverNode : null;
  const focusId = pointedArea ?? activeId;
  // While the main path plays, the areas it has reached stand forward the way
  // an active area's neighbours do in the tour.
  const near = useMemo(() => {
    const found = neighborhood(graph, focusId);
    if (route && !pointedArea) for (const stop of route.stops.slice(0, route.at + 1)) found.add(stop.areaId);
    return found;
  }, [graph, focusId, route, pointedArea]);

  // Room above and below the drawing for labels, the header and the status
  // line. On a narrow pane it is at least the legend plus two lines of
  // status, so a wrapped legend never covers the lowest label.
  const legendRef = useRef<HTMLDListElement>(null);
  const [legendHeight, setLegendHeight] = useState(0);
  const headRef = useRef<HTMLDivElement>(null);
  const [headHeight, setHeadHeight] = useState(0);
  const footRef = useRef<HTMLDivElement>(null);
  const [footHeight, setFootHeight] = useState(0);
  useLayoutEffect(() => {
    const footElement = footRef.current;
    if (!footElement) return undefined;
    setFootHeight(footElement.offsetHeight);
    const observer = new ResizeObserver(() => setFootHeight(footElement.offsetHeight));
    observer.observe(footElement);
    return () => observer.disconnect();
  }, []);
  useLayoutEffect(() => {
    const headElement = headRef.current;
    if (!headElement) return undefined;
    setHeadHeight(headElement.offsetHeight);
    const observer = new ResizeObserver(() => setHeadHeight(headElement.offsetHeight));
    observer.observe(headElement);
    return () => observer.disconnect();
  }, []);
  useLayoutEffect(() => {
    const legendElement = legendRef.current;
    if (!legendElement) return undefined;
    setLegendHeight(legendElement.offsetHeight);
    const observer = new ResizeObserver(() => setLegendHeight(legendElement.offsetHeight));
    observer.observe(legendElement);
    return () => observer.disconnect();
  }, []);
  // An embedded map's note (why it shows less) sits in the status area too.
  const noteRef = useRef<HTMLParagraphElement>(null);
  const [noteHeight, setNoteHeight] = useState(0);
  useLayoutEffect(() => {
    const noteElement = noteRef.current;
    if (!noteElement) {
      setNoteHeight(0);
      return undefined;
    }
    setNoteHeight(noteElement.offsetHeight);
    const observer = new ResizeObserver(() => setNoteHeight(noteElement.offsetHeight));
    observer.observe(noteElement);
    return () => observer.disconnect();
  }, [note]);
  const frame = useMemo(() => {
    const reserve = embedded && size.width >= 520 ? 124 : 170;
    const top = (header ? HEADER_PX : 0) + (reserve - 40) / 2;
    // A pane whose legend fits one line keeps the layout it always had;
    // only a wrapped legend needs the extra room.
    // Only an embedded map: the workspace keeps the fit it always had, and
    // its labels keep clear of the status line by the label floor instead.
    const wrapped = embedded && legendHeight > 26;
    const base = wrapped ? Math.max(20 + reserve / 2, legendHeight + 2 * 19 + 22 + 34) : 20 + reserve / 2;
    // Only an embedded map reserves room for its note: in the workspace a
    // note comes and goes while loading, and the map must not jump.
    const bottom = embedded && noteHeight ? Math.max(base, legendHeight + noteHeight + 2 * 19 + 36 + 46) : base;
    return { top, bottom };
  }, [embedded, size.width, header, legendHeight, noteHeight]);


  // The layout is stretched to the pane's shape, so the map fills it at any
  // width; nodes stay round because only their positions are stretched.
  const { points, center } = useMemo(() => {
    const next = new Map<string, Point>();
    const xs = graph.nodes.map((node) => node.x);
    const ys = graph.nodes.map((node) => node.y);
    if (!xs.length || !size.width || !size.height) return { points: next, center: { x: 0, y: 0 } };
    const [minX, maxX, minY, maxY] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
    // A phone has no room for labels at the sides; they move inward instead.
    const fitX = (size.width - (size.width < 520 ? 56 : 190)) / Math.max(maxX - minX, 1);
    // An embedded map has no toolbar, so its nodes can use more of the pane.
    const fitY = (size.height - frame.top - frame.bottom) / Math.max(maxY - minY, 1);
    const scale = Math.min(fitX, fitY);
    const stretchX = Math.min(Math.max(fitX, 0.1), scale * 1.45, 2.4);
    const stretchY = Math.min(Math.max(fitY, 0.1), scale * 1.45, 2.4);
    for (const node of graph.nodes) next.set(node.id, { x: node.x * stretchX, y: node.y * stretchY });
    return {
      points: next,
      center: { x: ((minX + maxX) / 2) * stretchX, y: ((minY + maxY) / 2) * stretchY },
    };
  }, [graph, size, frame]);

  const fitted = useMemo((): View | null => {
    if (!size.width || !size.height || !points.size) return null;
    return { k: 1, x: size.width / 2 - center.x, y: (frame.top + size.height - frame.bottom) / 2 - center.y };
  }, [points, center, size, frame]);
  const view = movedView ?? fitted;
  const viewRef = useRef(view);
  viewRef.current = view;

  // Measured before paint, so the map never shows a blank first frame.
  useLayoutEffect(() => {
    const pane = paneRef.current;
    if (!pane) return undefined;
    setSize({ width: pane.clientWidth, height: pane.clientHeight });
    const observer = new ResizeObserver(() => {
      setSize({ width: pane.clientWidth, height: pane.clientHeight });
    });
    observer.observe(pane);
    return () => observer.disconnect();
  }, []);

  // A non-passive listener: the wheel zooms the map, not the page behind it.
  useEffect(() => {
    const svg = svgRef.current;
    if (!svg || embedded) return undefined;
    const onWheel = (event: WheelEvent) => {
      event.preventDefault();
      const box = svg.getBoundingClientRect();
      const px = event.clientX - box.left;
      const py = event.clientY - box.top;
      const current = viewRef.current;
      if (!current) return;
      const k = Math.min(4, Math.max(0.3, current.k * Math.exp(-event.deltaY * 0.0012)));
      const ratio = k / current.k;
      setMovedView({ k, x: px - (px - current.x) * ratio, y: py - (py - current.y) * ratio });
    };
    svg.addEventListener("wheel", onWheel, { passive: false });
    return () => svg.removeEventListener("wheel", onWheel);
  }, [embedded]);

  const labels = useMemo(() => {
    if (!view || !points.size) return [];
    // The status line's text starts about 10 px below the foot's top edge.
    const floor = footHeight ? size.height - footHeight + 8 : Infinity;
    // A phone-sized map's header wraps over the top of the map: names keep
    // below it. Wider maps place as they always have.
    // The header sits 14 px down from the map's top edge.
    const ceiling = header && headHeight && size.width < 520 ? headHeight + 18 : -Infinity;
    return placeLabels(graph.nodes, points, view, center, size.width, (node) => {
      // The chapter being written keeps its name, so the reader can follow it.
      if (states?.[node.id] === "running") return 4;
      // On a home map the pointed area's name goes first but is not forced
      // over other marks: the status line already names it.
      if (pointedArea && node.id === pointedArea) return 3.5;
      if (node.id === hoverNode || node.id === focusId) return 4;
      if (node.kind === "area") return 3;
      if (near.has(node.id)) return 2;
      return view.k >= 1.7 ? 1 : 0;
    }, floor, retryAreaLabels, ceiling);
  }, [graph, points, view, center, size.width, size.height, footHeight, hoverNode, focusId, pointedArea, near, states, retryAreaLabels, header, headHeight]);

  // The main path up to the current stop: the hops that crossed areas, where
  // the token travels last, and a free place for the current function's name.
  const routeView = useMemo(() => {
    if (!route || !view || !points.size) return null;
    const stops = route.stops.filter((stop) => byId.get(stop.areaId)?.kind === "area" && points.has(stop.areaId));
    const at = Math.min(route.at, stops.length - 1);
    if (at < 0) return null;
    const hops: { id: string; to: string; curve: Curve; d: string; color: string; newest: boolean }[] = [];
    for (let index = 1; index <= at; index += 1) {
      const from = stops[index - 1].areaId;
      const to = stops[index].areaId;
      if (from === to) continue;
      const curve = edgeCurve(points.get(from)!, points.get(to)!, byId.get(from)!.radius + 2, byId.get(to)!.radius + 5, true);
      hops.push({
        id: `${index}:${from}>${to}`,
        to,
        curve,
        d: `M${curve.start.x} ${curve.start.y}Q${curve.control.x} ${curve.control.y} ${curve.end.x} ${curve.end.y}`,
        color: byId.get(to)!.color,
        newest: index === at,
      });
    }
    const current = stops[at];
    const crossed = at > 0 && stops[at - 1].areaId !== current.areaId;
    const node = byId.get(current.areaId)!;
    const point = points.get(current.areaId)!;
    const sx = point.x * view.k + view.x;
    const sy = point.y * view.k + view.y;
    const r = node.radius * view.k;
    // A long name that finds no place on one line may break after its owner:
    // "dragonbox." over "shorter_interval_case()".
    const cut = Math.max(current.label.lastIndexOf("."), current.label.lastIndexOf("::") + 1);
    const layouts: string[][] = [[current.label]];
    if (cut > 0 && cut < current.label.length - 1 && current.label.length > 22) {
      layouts.push([current.label.slice(0, cut + 1), current.label.slice(cut + 1)]);
    }
    // Area labels are placed from an estimate of their width, so keep a margin.
    const taken: Box[] = [
      ...labels.map(({ box }) => ({ left: box.left - 4, right: box.right + 4, top: box.top - 1, bottom: box.bottom + 1 })),
      // The current mark too: a place beside its own label can land on it.
      { left: sx - r - 4, right: sx + r + 4, top: sy - r - 4, bottom: sy + r + 4 },
      ...graph.nodes
        .filter((other) => other.id !== node.id)
        .map((other) => {
          const p = points.get(other.id)!;
          const ox = p.x * view.k + view.x;
          const oy = p.y * view.k + view.y;
          // Arrowheads land just outside an area's mark, so keep clear of
          // them too; a page's small dot needs only its own room.
          const or = other.radius * view.k + (other.kind === "area" ? 7 : 3);
          return { left: ox - or, right: ox + or, top: oy - or, bottom: oy + or };
        }),
      // The route's own lines, sampled along each crossing. Where a line
      // meets the current mark it ends under the name's halo, so the last
      // stretch next to the mark does not count.
      ...hops.flatMap((hop) => {
        // A sample every few pixels, so a name cannot slip between two.
        const span = Math.hypot(hop.curve.end.x - hop.curve.start.x, hop.curve.end.y - hop.curve.start.y) * view.k;
        const steps = Math.max(12, Math.ceil(span / 5));
        return Array.from({ length: steps + 1 }, (_, step) => {
          const p = curvePoint(hop.curve, step / steps);
          const hx = p.x * view.k + view.x;
          const hy = p.y * view.k + view.y;
          if (Math.hypot(hx - sx, hy - sy) < r + 6) return null;
          return { left: hx - 5, right: hx + 5, top: hy - 5, bottom: hy + 5 };
        }).filter((box): box is Box => box !== null);
      }),
    ];
    // Nearest first, all the way round the mark: straight above and below,
    // then beside it, then the diagonals, each a step further out in turn.
    // A name with no free place stays in the status line.
    type Candidate = { anchor: "start" | "middle" | "end"; dx: number; dy: number };
    const angles = [-90, 90, 0, 180, -30, -150, 30, 150, -60, -120, 60, 120, -15, -165, 15, 165, -45, -135, 45, 135, -75, -105, 75, 105];
    // Rings of places, nearest first; a name never goes so far that it reads
    // as another area's.
    const tiers: Candidate[][] = [10, 16, 22, 29, 36, 44, 52, 62].map((out) =>
      angles.map((angle) => {
        const radians = (angle * Math.PI) / 180;
        const cos = Math.cos(radians);
        const sin = Math.sin(radians);
        const reach = r + out;
        const anchor: Candidate["anchor"] = cos > 0.3 ? "start" : cos < -0.3 ? "end" : "middle";
        // Text sits above its baseline: lift names below the mark by a line.
        const dy = reach * sin + (sin > 0.3 ? 13 : sin < -0.3 ? -3 : 5);
        return { anchor, dx: reach * cos, dy };
      }),
    );
    // Beside the area's own name too: right of it, left of it, under it.
    const own = labels.find((label) => label.id === node.id)?.box;
    if (own) {
      const ownMid = (own.top + own.bottom) / 2 - sy + 5;
      tiers.splice(5, 0, [
        { anchor: "start", dx: own.right + 10 - sx, dy: ownMid },
        { anchor: "end", dx: own.left - 10 - sx, dy: ownMid },
        { anchor: "start", dx: own.left - sx, dy: own.bottom - sy + 16 },
        { anchor: "start", dx: own.left - sx, dy: own.top - sy - 6 },
      ]);
    }
    // Near its own stop, and nearer it than any other area, so a name never
    // reads as another area's.
    const others = graph.nodes
      .filter((other) => other.kind === "area" && other.id !== node.id)
      .map((other) => {
        const p = points.get(other.id)!;
        return { x: p.x * view.k + view.x, y: p.y * view.k + view.y, r: other.radius * view.k };
      });
    const gapTo = (box: Box, cx: number, cy: number, cr: number) =>
      Math.hypot(Math.max(box.left - cx, 0, cx - box.right), Math.max(box.top - cy, 0, cy - box.bottom)) - cr;
    const nearEnough = (box: Box) => {
      const own = gapTo(box, sx, sy, r);
      return own <= 64 && others.every((other) => gapTo(box, other.x, other.y, other.r) >= own - 2);
    };
    const top = (header ? Math.max(HEADER_PX, headHeight + 14) : 0) + 6;
    // A phone's status line can run to three lines (the path's heading).
    const statusLines = size.width < 520 ? 3 : 2;
    const bottom = size.height - Math.max(58, legendHeight + statusLines * 19 + 24);
    const inside = (box: Box) => box.left >= 8 && box.right <= size.width - 8 && box.top >= top && box.bottom <= bottom;
    let spot: Candidate | undefined;
    let nameLines = layouts[0];
    const fits = layouts.map((lines) => {
      const width = Math.max(...lines.map((line) => line.length)) * ROUTE_CHAR_PX;
      const extra = (lines.length - 1) * ROUTE_LINE_PX;
      const boxOf = (option: Candidate) => {
        const left = sx + option.dx - (option.anchor === "middle" ? width / 2 : option.anchor === "end" ? width : 0);
        // A 13 px name: cap height above the baseline, the brackets just below.
        return { left: left - 3, right: left + width + 3, top: sy + option.dy - 12, bottom: sy + option.dy + 3 + extra };
      };
      // A place that runs past the pane's side is moved in, towards the
      // mark, rather than given up, as long as it stays near the mark.
      const within = (option: Candidate) => {
        const box = boxOf(option);
        const shift = box.left < 8 ? 8 - box.left : box.right > size.width - 8 ? size.width - 8 - box.right : 0;
        return shift ? { ...option, dx: option.dx + shift } : option;
      };
      return (option: Candidate) => {
        const placed = within(option);
        const box = boxOf(placed);
        return inside(box) && nearEnough(box) && !taken.some((other) => overlaps(box, other)) ? placed : undefined;
      };
    });
    // Each ring tries one line, then the name broken after its owner, before
    // the next ring out.
    search: for (const tier of tiers) {
      for (let index = 0; index < layouts.length; index += 1) {
        for (const option of tier) {
          const found = fits[index](option);
          if (found) {
            spot = found;
            nameLines = layouts[index];
            break search;
          }
        }
      }
    }
    // Areas a line passes over, other than its own two: their marks are drawn
    // again over the path, so the path goes behind them as other lines do.
    const covered = graph.nodes.filter((other) => {
      if (other.kind !== "area") return false;
      const p = points.get(other.id)!;
      return hops.some((hop) => {
        if (hop.to === other.id || hop.id.includes(`:${other.id}>`)) return false;
        for (let step = 0; step <= 24; step += 1) {
          const q = curvePoint(hop.curve, step / 24);
          if (Math.hypot(q.x - p.x, q.y - p.y) < other.radius + 2) return true;
        }
        return false;
      });
    });
    return {
      at,
      hops,
      covered,
      current,
      crossed,
      visited: new Set(stops.slice(0, at + 1).map((stop) => stop.areaId)),
      label: spot ? { ...spot, x: point.x + spot.dx / view.k, y: point.y + spot.dy / view.k, lines: nameLines } : null,
    };
  }, [route, view, points, byId, labels, graph, header, size, headHeight, legendHeight]);
  const newestHop = routeView?.hops.find((hop) => hop.newest) ?? null;
  const animateRoute = !!route?.animate;

  // The token runs outside React: one frame per paint, while the newest hop
  // draws itself in behind it.
  useLayoutEffect(() => {
    const token = tokenRef.current;
    const line = newestHopRef.current;
    if (!newestHop || !token || !line) return undefined;
    if (!animateRoute) {
      token.style.opacity = "0";
      line.style.strokeDashoffset = "0";
      return undefined;
    }
    const curve = newestHop.curve;
    let frame = 0;
    const started = performance.now();
    const place = (t: number) => {
      const p = curvePoint(curve, t);
      token.setAttribute("transform", `translate(${p.x} ${p.y})`);
      line.style.strokeDashoffset = String(1 - t);
    };
    place(0);
    token.style.opacity = "1";
    const tick = (now: number) => {
      const raw = Math.min(1, (now - started) / ROUTE_TRAVEL_MS);
      place(raw < 0.5 ? 2 * raw * raw : 1 - (-2 * raw + 2) ** 2 / 2);
      if (raw < 1) frame = requestAnimationFrame(tick);
      else token.style.opacity = "0";
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [newestHop?.id, newestHop?.d, animateRoute]);

  // What an area is, for a reader pointing at it: its size and the areas it
  // shares the most recorded references with. Told in the status line, which
  // has its own room, so nothing on the map is covered.
  const card = useMemo(() => {
    const node = hoverNode ? byId.get(hoverNode) : null;
    if (!node || node.kind !== "area" || !view || drag.current?.moved) return null;
    const point = points.get(node.id);
    if (!point) return null;
    // One row per neighbouring area, strongest exchange first.
    const exchange = new Map<string, { id: string; title: string; color: string; out: number; in: number }>();
    for (const edge of graph.edges) {
      if (edge.kind !== "references" || !edge.link) continue;
      const outward = edge.source === node.id;
      if (!outward && edge.target !== node.id) continue;
      const other = byId.get(outward ? edge.target : edge.source);
      if (!other) continue;
      const row = exchange.get(other.id) ?? { id: other.id, title: other.title, color: other.color, out: 0, in: 0 };
      if (outward) row.out += edge.link.weight;
      else row.in += edge.link.weight;
      exchange.set(other.id, row);
    }
    const rows = [...exchange.values()];
    return {
      node,
      rows,
      at: { x: point.x * view.k + view.x, y: point.y * view.k + view.y },
    };
  }, [hoverNode, byId, view, points, graph]);

  const activityLegend = useMemo(() => {
    const marks = Object.entries(activity ?? {}).filter(([id]) => byId.has(id));
    return {
      open: marks.some(([, mark]) => isOpenMark(mark)),
      changed: marks.some(([, mark]) => !isOpenMark(mark)),
    };
  }, [activity, byId]);

  const status = useMemo((): MapStatus | null => {
    if (hoverEdge?.link) {
      const { link } = hoverEdge;
      const anchor = link.example.anchor;
      return {
        title: `${byId.get(link.source)?.title} → ${byId.get(link.target)?.title}`,
        detail: `${link.weight} recorded ${link.weight === 1 ? "reference" : "references"}${
          link.calls !== link.weight ? ` · ${link.calls} distinct pairs` : ""
        }${anchor?.file ? ` · ${anchor.file.split("/").pop()}:${anchor.line} · click to read it` : ""}`,
      };
    }
    const node = hoverNode ? byId.get(hoverNode) : null;
    if (node) {
      const summary = activity?.[node.id] ? markSummary(activity[node.id]) : "";
      const described = describe?.(node);
      if (described) return described;
      // One line of facts: the area's size and how much it references other
      // areas. Which areas, the map shows by lighting them. An area with no
      // indexed code (documentation, tooling) keeps the plain line.
      if (card && card.node.id === node.id && card.node.symbols) {
        const references = card.rows.reduce((sum, row) => sum + row.out + row.in, 0);
        // A narrow map drops the words marked optional, so the line stays one line.
        return {
          title: node.title,
          detail: (
            <>
              {`${number.format(card.node.symbols)}\u00a0${card.node.symbols === 1 ? "symbol" : "symbols"}`}
              {card.node.files ? (
                <span className="wg-status-more">
                  {`\u00a0·\u00a0${number.format(card.node.files)}\u00a0${card.node.files === 1 ? "file" : "files"}`}
                </span>
              ) : null}
              {references ? (
                <>
                  {`\u00a0·\u00a0${number.format(references)}\u00a0`}
                  <span className="wg-status-more">recorded </span>
                  {references === 1 ? "reference" : "references"}
                </>
              ) : null}
              {summary && `\u00a0·\u00a0${summary}`}
            </>
          ),
        };
      }
      return {
        title: node.title,
        detail: summary ? `${summary} · Open to read this page` : "Open to read this page",
      };
    }
    return idle ?? null;
  }, [hoverEdge, hoverNode, byId, idle, describe, activity, card]);

  return (
    <section
      className={`wiki-graph${graph.edges.filter((edge) => edge.kind === "references").length > 30 ? " is-dense" : ""}${
        embedded ? " is-embedded" : ""
      }${live ? " is-live" : ""}${readonly ? " is-readonly" : ""}${still ? " is-still" : ""}${surveying ? " is-surveying" : ""}${
        routeView ? " is-routing" : ""
      }${routeView && hoverNode && byId.get(hoverNode)?.kind === "area" ? " is-pointing" : ""}`}
      ref={paneRef}
      aria-label="Map of this Wiki"
    >
      {/* The title comes first in the tab order, as it is drawn above the map. */}
      {header && (
        <div className="wiki-graph-head" ref={headRef}>
          {header}
        </div>
      )}
      <svg
        ref={svgRef}
        role="group"
        aria-label="Areas and pages"
        width={size.width}
        height={size.height}
        onPointerDown={(event) => {
          if (!embedded) drag.current = { x: event.clientX, y: event.clientY, moved: false };
        }}
        onPointerMove={(event) => {
          const start = drag.current;
          if (!start || !(event.buttons & 1)) return;
          const dx = event.clientX - start.x;
          const dy = event.clientY - start.y;
          if (!start.moved && Math.hypot(dx, dy) < 4) return;
          start.moved = true;
          start.x = event.clientX;
          start.y = event.clientY;
          const current = viewRef.current;
          if (current) setMovedView({ ...current, x: current.x + dx, y: current.y + dy });
        }}
        onPointerUp={() => {
          // Let the click that ends a drag be ignored by nodes and edges.
          window.setTimeout(() => {
            drag.current = null;
          }, 0);
        }}
      >
        <defs>
          <marker id="wg-arrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="8" markerHeight="8" markerUnits="userSpaceOnUse" orient="auto-start-reverse">
            <path d="M0 0L8 4L0 8z" className="wg-arrow" />
          </marker>
          <marker id="wg-arrow-hot" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="8" markerHeight="8" markerUnits="userSpaceOnUse" orient="auto-start-reverse">
            <path d="M0 0L8 4L0 8z" className="wg-arrow is-hot" />
          </marker>
        </defs>
        {view && (
          <g transform={`translate(${view.x} ${view.y}) scale(${view.k})`}>
            {graph.edges.map((edge) => {
              const a = byId.get(edge.source);
              const b = byId.get(edge.target);
              const pa = points.get(edge.source);
              const pb = points.get(edge.target);
              if (!a || !b || !pa || !pb) return null;
              const hoveredArea = hoverNode && byId.get(hoverNode)?.kind === "area" ? hoverNode : null;
              const hot =
                edge === hoverEdge ||
                (!readonly && (edge.source === focusId || edge.target === focusId)) ||
                (!!hoveredArea && edge.kind === "references" && (edge.source === hoveredArea || edge.target === hoveredArea));
              const isReference = edge.kind === "references";
              const d = edgePath(pa, pb, a.radius, b.radius, isReference);
              return (
                <g key={edge.id} className={`wg-edge is-${edge.kind}${hot ? " is-hot" : ""}`}>
                  <path
                    d={d}
                    className="wg-edge-line"
                    strokeWidth={isReference ? referenceWidth(edge.link) : 1}
                    markerEnd={isReference ? `url(#wg-arrow${hot ? "-hot" : ""})` : undefined}
                    pathLength={live && isReference ? 1 : undefined}
                  />
                  {isReference && (
                    <path
                      d={d}
                      className="wg-edge-hit"
                      onPointerEnter={() => setHoverEdge(edge)}
                      onPointerLeave={() => setHoverEdge(null)}
                      onClick={() => {
                        if (!drag.current?.moved && edge.link) onOpenReference(edge.link);
                      }}
                    />
                  )}
                </g>
              );
            })}
            {routeView && (
              <g className="wg-route" aria-hidden="true">
                {onRoute &&
                  !readonly &&
                  routeView.hops.map((hop) => (
                    <path
                      key={`hit:${hop.id}`}
                      d={hop.d}
                      className="wg-route-hit"
                      onClick={() => {
                        if (!drag.current?.moved) onRoute();
                      }}
                    />
                  ))}
              </g>
            )}
            {graph.nodes.map((node, index) => {
              const active = !readonly && node.id === focusId;
              const point = points.get(node.id);
              if (!point) return null;
              const state = states?.[node.id];
              const mark = activity?.[node.id];
              const style = { "--node": node.color, "--i": index } as CSSProperties;
              return (
                <g
                  key={node.id}
                  className={`wg-node is-${node.kind}${active ? " is-active" : ""}${near.has(node.id) ? " is-near" : ""}${
                    state ? ` is-${state}` : ""
                  }${arrived?.has(node.id) ? " is-arrived" : ""}`}
                  style={style}
                  transform={`translate(${point.x} ${point.y})`}
                  role={readonly ? undefined : "link"}
                  tabIndex={readonly ? undefined : 0}
                  aria-label={
                    readonly ? undefined : mark ? `${node.title}, ${markSummary(mark)}` : node.title
                  }
                  aria-current={active ? "page" : undefined}
                  onPointerEnter={() => setHoverNode(node.id)}
                  onPointerLeave={() => setHoverNode(null)}
                  onFocus={() => setHoverNode(node.id)}
                  onBlur={() => setHoverNode(null)}
                  onClick={() => {
                    if (!readonly && !drag.current?.moved) onPick(node.id);
                  }}
                  onKeyDown={(event) => {
                    if (!readonly && (event.key === "Enter" || event.key === " ")) {
                      event.preventDefault();
                      onPick(node.id);
                    }
                  }}
                >
                  {/* A hit area larger than the mark. */}
                  <circle r={Math.max(node.radius + 6, 12)} className="wg-node-hit" />
                  {state === "running" && (
                    <>
                      <circle r={node.radius + 11} className="wg-node-halo" />
                      <circle r={node.radius + 5} className="wg-node-orbit" pathLength={100} />
                    </>
                  )}
                  {active && <circle r={node.radius + 5} className="wg-node-ring" />}
                  {routeView?.current.areaId === node.id && (
                    <g
                      key={`route-${routeView.at}`}
                      className={`wg-route-stop${animateRoute ? " is-moving" : ""}`}
                      style={{ "--arrive": `${routeView.crossed && animateRoute ? ROUTE_TRAVEL_MS : 0}ms` } as CSSProperties}
                    >
                      {animateRoute && <circle r={node.radius + 4} className="wg-route-ripple" />}
                      <circle r={node.radius + 5} className="wg-route-ring" />
                    </g>
                  )}
                  <circle r={node.radius} fill={node.color} className="wg-node-mark" />
                  {mark && (
                    <circle
                      cx={node.radius * 0.72}
                      cy={-node.radius * 0.72}
                      r={markRadius(node.radius)}
                      className={`wg-node-activity ${isOpenMark(mark) ? "is-open" : "is-changed"}`}
                    />
                  )}
                </g>
              );
            })}
            {/* The halo is its own layer under every label. Safari paints a stroked
                glyph over the one before it, so a halo on the label itself eats
                the letters. The path and its token go between the halos and the
                letters: a name keeps its letters on top, and the path stays seen
                where it passes behind one. */}
            {(["halo", "route", "text"] as const).map((layer) =>
              layer === "route" ? (
                routeView && (
                  <g key="route" className="wg-route-over" aria-hidden="true">
                    {routeView.hops.map((hop) => (
                      <path
                        key={hop.id}
                        ref={hop.newest ? newestHopRef : undefined}
                        d={hop.d}
                        className={`wg-route-line${hop.newest ? " is-newest" : ""}`}
                        stroke={hop.color}
                        pathLength={hop.newest ? 1 : undefined}
                      />
                    ))}
                    <g ref={tokenRef} className="wg-route-token" style={{ opacity: 0 }}>
                      <circle r={6 / view.k} stroke={newestHop?.color ?? "transparent"} />
                    </g>
                    {routeView.covered.map((other) => {
                      const p = points.get(other.id)!;
                      return (
                        <circle
                          key={`cover:${other.id}`}
                          className="wg-route-cover"
                          cx={p.x}
                          cy={p.y}
                          r={other.radius}
                          fill={other.color}
                        />
                      );
                    })}
                  </g>
                )
              ) :
              labels.map((label) => {
                const point = points.get(label.id)!;
                const x = point.x + label.dx / view.k;
                const state = `${label.id === focusId && !readonly && !label.plain ? " is-active" : ""}${
                  states?.[label.id] ? ` is-${states[label.id]}` : ""
                }`;
                return (
                  <text
                    key={`${layer}:${label.id}`}
                    x={x}
                    y={point.y + label.dy / view.k}
                    textAnchor={label.anchor}
                    fontSize={11.5 / view.k}
                    strokeWidth={layer === "halo" ? 4 / view.k : undefined}
                    // Where nodes are links their names are read there, not twice.
                    aria-hidden={layer === "halo" || !readonly ? true : undefined}
                    className={layer === "halo" ? `wg-label-halo${state}` : `wg-label${near.has(label.id) ? " is-near" : ""}${state}`}
                  >
                    {label.lines.map((line, index) => (
                      <tspan key={index} x={x} dy={index ? LABEL_LINE_PX / view.k : 0}>
                        {line}
                      </tspan>
                    ))}
                  </text>
                );
              }),
            )}
            {routeView && (
              <>
                {routeView.label && (
                <g
                  key={`route-label-${routeView.at}`}
                  className={`wg-route-label${animateRoute ? " is-moving" : ""}${onRoute && !readonly ? " is-link" : ""}`}
                  style={{ "--arrive": `${routeView.crossed && animateRoute ? ROUTE_TRAVEL_MS : 0}ms` } as CSSProperties}
                  onClick={() => {
                    if (onRoute && !readonly && !drag.current?.moved) onRoute();
                  }}
                >
                  {(["halo", "text"] as const).map((layer) => (
                    <text
                      key={layer}
                      x={routeView.label!.x}
                      y={routeView.label!.y}
                      textAnchor={routeView.label!.anchor}
                      fontSize={13 / view.k}
                      strokeWidth={layer === "halo" ? 5 / view.k : undefined}
                      aria-hidden={layer === "halo" || !readonly ? true : undefined}
                      className={layer === "halo" ? "wg-route-name-halo" : "wg-route-name"}
                    >
                      {routeView.label!.lines.map((line, index) => (
                        <tspan key={index} x={routeView.label!.x} dy={index ? ROUTE_LINE_PX / view.k : 0}>
                          {line}
                        </tspan>
                      ))}
                    </text>
                  ))}
                </g>
                )}
              </>
            )}
          </g>
        )}
      </svg>

      {!embedded && (
        <div className="wiki-graph-controls">
          {extraControls}
          <button type="button" onClick={() => setMovedView(null)}>
            Fit
          </button>
          <button type="button" onClick={onHide}>
            Hide map
          </button>
        </div>
      )}

      {/* What the reader points at is announced; what the map plays by
          itself (the replay, the tour) is not, or it would talk every step. */}
      <div className="wiki-graph-foot" ref={footRef} aria-live={status === idle ? "off" : "polite"}>
        {status ? (
          <p>
            <b className={status.code ? "is-code" : undefined}>{status.title}</b> <span>{status.detail}</span>
          </p>
        ) : (
          <p>
            <span>{embedded ? "Click a page to read it" : "Drag to pan · Scroll to zoom · Click a page to read it"}</span>
          </p>
        )}
        {legend ?? (
        <dl className="wiki-graph-legend" ref={legendRef}>
          {hasReferences && (
            <div>
              <dt className="is-references" aria-hidden="true" />
              <dd>References recorded in the code index</dd>
            </div>
          )}
          {(routeView || routeLegend?.length) && (
            <div>
              <dt
                className="is-route"
                aria-hidden="true"
                style={{ background: routeSwatch(route?.stops ?? routeLegend ?? [], byId) }}
              />
              <dd>Main path</dd>
            </div>
          )}
          {graph.edges.some((edge) => edge.kind === "contains") && (
            <div>
              <dt className="is-contains" aria-hidden="true" />
              <dd>Page outline</dd>
            </div>
          )}
          {activityLegend.open && (
            <div>
              <dt className="is-activity-open" aria-hidden="true" />
              <dd>Open issues or pull requests on its code</dd>
            </div>
          )}
          {activityLegend.changed && (
            <div>
              <dt className="is-activity-changed" aria-hidden="true" />
              <dd>Several recent changes to its code</dd>
            </div>
          )}
        </dl>
        )}
        {note && (
          <p className="wiki-graph-note" ref={noteRef}>
            {note}{" "}
            {onRetry && (
              <button type="button" onClick={onRetry}>
                Retry map
              </button>
            )}
          </p>
        )}
      </div>

      {onResizeReader && (
      <div
        className="wiki-graph-splitter"
        role="separator"
        aria-orientation="vertical"
        aria-label="Resize the map and the reader"
        tabIndex={0}
        onKeyDown={(event) => {
          if (event.key === "ArrowLeft") onResizeReader(32);
          if (event.key === "ArrowRight") onResizeReader(-32);
        }}
        onPointerDown={(event) => {
          event.currentTarget.setPointerCapture(event.pointerId);
          let last = event.clientX;
          const target = event.currentTarget;
          const move = (next: PointerEvent) => {
            onResizeReader(last - next.clientX);
            last = next.clientX;
          };
          const up = () => {
            target.removeEventListener("pointermove", move);
            target.removeEventListener("pointerup", up);
          };
          target.addEventListener("pointermove", move);
          target.addEventListener("pointerup", up);
        }}
      />
      )}
    </section>
  );
}
