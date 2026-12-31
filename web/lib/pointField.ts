// SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
// SPDX-License-Identifier: Apache-2.0

/**
 * The codenib.ai hero field: a repository's map drawn as points on a canvas.
 *
 * Every point is one symbol the code index recorded, gathered into its area in
 * that area's colour. Curves join areas that reference each other, brighter
 * where the index recorded more references, with sparks running from caller to
 * callee. The Overview's main path replays across the areas one stop at a time.
 *
 * Plain Canvas 2D, no library. Points are grouped by colour and brightness so a
 * frame costs one fill per group, not one per point.
 */

export interface FieldArea {
  id: string;
  title: string;
  color: string;
  /** Position from the map's own layout, in layout units. */
  x: number;
  y: number;
  symbols: number;
}

export interface FieldLink {
  source: string;
  target: string;
  weight: number;
}

export interface FieldStop {
  areaId: string;
  label: string;
  place: string | null;
  index: number;
}

export interface FieldScene {
  key: string;
  areas: FieldArea[];
  links: FieldLink[];
  stops: FieldStop[];
  /** How many stages the Overview lists, placed on the map or not. */
  total: number;
  /** `traced`: calls the code index recorded. `architecture`: the roles the
   *  Overview's architecture plan names, where it has no traced path. */
  routeKind?: "traced" | "architecture";
}

export interface Rect {
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface PlacedArea {
  id: string;
  x: number;
  y: number;
  r: number;
  color: string;
}

export interface RouteState {
  /** The stop on screen, or -1 while the whole route holds. */
  at: number;
  x: number;
  y: number;
  /** True while the path is still travelling to this stop. */
  moving: boolean;
}

export interface FieldEvents {
  onLayout?(areas: PlacedArea[], symbolsPerPoint: number, region: Rect): void;
  onRoute?(state: RouteState | null): void;
  onHover?(areaId: string | null): void;
  onPick?(areaId: string): void;
}

const MAX = 4200;
const GOLDEN = Math.PI * (3 - Math.sqrt(5));
const LEVELS = 6;
const MORPH_MS = 1500;
const MORPH_SPREAD_MS = 900;
const STOP_MS = 1500;
const TRAVEL_MS = 720;
const HOLD_MS = 2800;
const GRID = 11;
// Our own feel: a wide, soft push and a slower, heavier return.
const POINTER = { radius: 110, force: 2.4, spring: 0.045, damping: 0.9 };

const clamp01 = (t: number) => (t < 0 ? 0 : t > 1 ? 1 : t);
const ease = (t: number) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);

function rgb(hex: string): [number, number, number] {
  const value = hex.replace("#", "");
  return [0, 2, 4].map((at) => parseInt(value.slice(at, at + 2), 16)) as [number, number, number];
}

/** A small seeded generator, so a repository scatters the same way on every visit. */
function seeded(seed: number) {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = state;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

interface Curve {
  a: number;
  b: number;
  x0: number;
  y0: number;
  cx: number;
  cy: number;
  x1: number;
  y1: number;
  length: number;
  share: number;
  sparks: number[];
}

function bezier(c: Pick<Curve, "x0" | "y0" | "cx" | "cy" | "x1" | "y1">, t: number): [number, number] {
  const u = 1 - t;
  return [u * u * c.x0 + 2 * u * t * c.cx + t * t * c.x1, u * u * c.y0 + 2 * u * t * c.cy + t * t * c.y1];
}

function curveBetween(x0: number, y0: number, x1: number, y1: number, bend = 0.16) {
  const dx = x1 - x0;
  const dy = y1 - y0;
  return { x0, y0, x1, y1, cx: (x0 + x1) / 2 - dy * bend, cy: (y0 + y1) / 2 + dx * bend };
}

export class FieldEngine {
  private readonly canvas: HTMLCanvasElement;
  private readonly ctx: CanvasRenderingContext2D;
  private readonly events: FieldEvents;
  private readonly reduced: boolean;
  /** Paused by the visitor: the field's clock stops, and only a change or a
   * hover draws a new frame. */
  private held = false;
  private heldAt = 0;
  private lag = 0;
  private dpr = 1;
  private width = 0;
  private height = 0;
  private region: Rect = { x: 0, y: 0, w: 0, h: 0 };
  private scene: FieldScene | null = null;
  private placed: PlacedArea[] = [];
  private colors: [number, number, number][] = [];
  private fills: string[][] = [];
  private glows: string[][] = [];

  // Points: where each one flies from and to, and the pointer's push on it.
  private readonly fromX = new Float32Array(MAX);
  private readonly fromY = new Float32Array(MAX);
  private readonly toX = new Float32Array(MAX);
  private readonly toY = new Float32Array(MAX);
  private readonly fromAlpha = new Float32Array(MAX);
  private readonly toAlpha = new Float32Array(MAX);
  private readonly offX = new Float32Array(MAX);
  private readonly offY = new Float32Array(MAX);
  private readonly velX = new Float32Array(MAX);
  private readonly velY = new Float32Array(MAX);
  private readonly seed = new Float32Array(MAX);
  private readonly delay = new Float32Array(MAX);
  private readonly fromArea = new Int16Array(MAX).fill(-1);
  private readonly toArea = new Int16Array(MAX).fill(-1);
  private readonly drawX = new Float32Array(MAX);
  private readonly drawY = new Float32Array(MAX);
  private count = 0;
  private live = 0;
  private counts: number[] = [];
  private radius = 1.6;
  private morphAt = -1e9;
  private buckets: number[][] = [];

  private curves: Curve[] = [];
  private maxShare = 1;
  private anchors: { x: number; y: number; area: number }[] = [];
  private routeAt = 0;
  private lastRoute = "";

  private backdrop: HTMLCanvasElement | null = null;
  private previousBackdrop: HTMLCanvasElement | null = null;

  private pointerX = -1e4;
  private pointerY = -1e4;
  private hover = -1;
  /** The area of the page being read: lit, the rest stepped back, while no area is pointed at. */
  private focusId: string | null = null;
  private frame = 0;
  private visible = true;
  private destroyed = false;

  constructor(canvas: HTMLCanvasElement, events: FieldEvents = {}) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d")!;
    this.events = events;
    this.reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
    const random = seeded(7);
    for (let i = 0; i < MAX; i += 1) this.seed[i] = random();
    canvas.addEventListener("pointermove", this.onMove, { passive: true });
    canvas.addEventListener("pointerleave", this.onLeave);
    canvas.addEventListener("click", this.onClick);
  }

  destroy() {
    this.destroyed = true;
    cancelAnimationFrame(this.frame);
    this.canvas.removeEventListener("pointermove", this.onMove);
    this.canvas.removeEventListener("pointerleave", this.onLeave);
    this.canvas.removeEventListener("click", this.onClick);
  }

  /** The canvas size, and the part of it the areas are fitted into. */
  resize(width: number, height: number, region: Rect) {
    const changed = width !== this.width || height !== this.height || JSON.stringify(region) !== JSON.stringify(this.region);
    if (!changed) return;
    this.width = width;
    this.height = height;
    this.region = region;
    this.dpr = Math.min(2, window.devicePixelRatio || 1);
    this.canvas.width = Math.round(width * this.dpr);
    this.canvas.height = Math.round(height * this.dpr);
    // Points still flying to their seats fly on to the new ones.
    const flying = this.clock() - this.morphAt < MORPH_MS + MORPH_SPREAD_MS;
    if (this.scene) this.place(this.scene, flying);
    this.wake();
  }

  /** The field's own clock: real time less the time spent paused. */
  private clock(real = performance.now()) {
    return this.held ? this.heldAt : real - this.lag;
  }

  setHeld(held: boolean) {
    if (held === this.held) return;
    const real = performance.now();
    if (held) this.heldAt = real - this.lag;
    else this.lag = real - this.heldAt;
    this.held = held;
    this.wake();
  }

  setVisible(visible: boolean) {
    this.visible = visible;
    this.wake();
  }

  setHover(areaId: string | null) {
    this.hover = areaId ? this.placed.findIndex((area) => area.id === areaId) : -1;
    this.wake();
  }

  setFocus(areaId: string | null) {
    this.focusId = areaId;
    this.wake();
  }

  /** The area standing forward, and how far the others step back. */
  private emphasis(): { at: number; on: number; off: number } {
    if (this.hover >= 0) return { at: this.hover, on: 1.25, off: 0.4 };
    const focus = this.focusId ? this.placed.findIndex((area) => area.id === this.focusId) : -1;
    return focus >= 0 ? { at: focus, on: 1.2, off: 0.5 } : { at: -1, on: 1, off: 1 };
  }

  setScene(scene: FieldScene) {
    const first = !this.scene;
    // Same map, new main path (it often arrives after the map): keep every
    // point where it is and only restart the route.
    if (this.scene && this.scene.key === scene.key && this.sameAreas(this.scene, scene)) {
      this.scene = scene;
      this.buildAnchors(scene, this.counts);
      this.routeAt = Math.max(this.clock() + 300, this.morphAt + MORPH_MS + 500);
      this.lastRoute = "";
      this.wake();
      return;
    }
    this.scene = scene;
    this.place(scene, !first || !this.reduced);
    this.wake();
  }

  private sameAreas(a: FieldScene, b: FieldScene) {
    return (
      a.areas.length === b.areas.length &&
      a.areas.every((area, i) => area.id === b.areas[i].id && area.symbols === b.areas[i].symbols)
    );
  }

  private wake() {
    if (!this.frame && !this.destroyed) this.frame = requestAnimationFrame(this.tick);
  }

  /** Fit the areas into the region and give every point its seat. */
  private place(scene: FieldScene, animate: boolean) {
    const { region } = this;
    if (region.w < 10 || region.h < 10) return;
    const now = this.clock();
    const first = !this.placed.length;

    // Where every point is right now becomes where it flies from.
    for (let i = 0; i < this.count; i += 1) {
      this.fromX[i] = this.drawX[i] || this.toX[i];
      this.fromY[i] = this.drawY[i] || this.toY[i];
      this.fromAlpha[i] = this.currentAlpha(i, now);
      this.fromArea[i] = this.currentArea(i, now);
    }

    // One point per symbol, or per few symbols past MAX. An area the index
    // recorded no symbols for gets no points, only an empty ring. A map with no
    // counts at all draws a token cluster per area and says so (perPoint 0).
    const totalSymbols = scene.areas.reduce((sum, area) => sum + Math.max(0, area.symbols), 0);
    const symbolsPerPoint = totalSymbols ? Math.max(1, Math.ceil(totalSymbols / MAX)) : 0;
    const counts = scene.areas.map((area) =>
      symbolsPerPoint ? Math.round(Math.max(0, area.symbols) / symbolsPerPoint) : 24,
    );
    this.counts = counts;
    const total = Math.max(1, counts.reduce((sum, n) => sum + n, 0));
    const spacing = Math.max(3.6, Math.min(15, Math.sqrt((region.w * region.h * 0.2) / total)));
    this.radius = Math.max(1, Math.min(2.3, spacing * 0.18));
    const radii = counts.map((n) => (n ? spacing * Math.sqrt(n / Math.PI) * 1.05 + 3 : 8));

    // Scale the map's own layout into the region, then push apart any overlap.
    const xs = scene.areas.map((area) => area.x);
    const ys = scene.areas.map((area) => area.y);
    const minX = Math.min(...xs);
    const maxX = Math.max(...xs);
    const minY = Math.min(...ys);
    const maxY = Math.max(...ys);
    const biggest = Math.max(...radii);
    const padX = biggest + 24;
    const padY = biggest + 36;
    const scale = Math.min(
      (region.w - 2 * padX) / Math.max(1, maxX - minX),
      (region.h - 2 * padY) / Math.max(1, maxY - minY),
    );
    const midX = (minX + maxX) / 2;
    const midY = (minY + maxY) / 2;
    const centers = scene.areas.map((area) => ({
      x: region.x + region.w / 2 + (area.x - midX) * scale,
      y: region.y + region.h / 2 + (area.y - midY) * scale,
    }));
    for (let pass = 0; pass < 80; pass += 1) {
      for (let a = 0; a < centers.length; a += 1) {
        for (let b = a + 1; b < centers.length; b += 1) {
          const dx = centers[b].x - centers[a].x;
          const dy = centers[b].y - centers[a].y;
          const distance = Math.hypot(dx, dy) || 0.01;
          const need = radii[a] + radii[b] + 44;
          if (distance >= need) continue;
          const push = (need - distance) / 2;
          centers[a].x -= (dx / distance) * push;
          centers[a].y -= (dy / distance) * push;
          centers[b].x += (dx / distance) * push;
          centers[b].y += (dy / distance) * push;
        }
      }
      centers.forEach((center, index) => {
        const r = radii[index];
        center.x = Math.max(region.x + r + 8, Math.min(region.x + region.w - r - 8, center.x));
        center.y = Math.max(region.y + r + 8, Math.min(region.y + region.h - r - 28, center.y));
      });
    }

    this.placed = scene.areas.map((area, index) => ({
      id: area.id,
      x: centers[index].x,
      y: centers[index].y,
      r: radii[index],
      color: area.color,
    }));
    this.colors = scene.areas.map((area) => rgb(area.color));
    this.fills = this.colors.map(([r, g, b]) =>
      Array.from({ length: LEVELS }, (_, level) => `rgba(${r},${g},${b},${(0.22 + (0.78 * level) / (LEVELS - 1)).toFixed(3)})`),
    );
    this.glows = this.colors.map(([r, g, b]) =>
      Array.from({ length: LEVELS }, (_, level) => `rgba(${r},${g},${b},${(0.025 + (0.07 * level) / (LEVELS - 1)).toFixed(3)})`),
    );
    this.buckets = Array.from({ length: scene.areas.length * LEVELS }, () => []);

    // Seats: a sunflower disc per area, centre first, so each area reads as a body of code.
    const scatter = seeded(scene.key.length * 97 + total);
    let i = 0;
    counts.forEach((n, area) => {
      const { x, y, r } = this.placed[area];
      const order = scene.areas.length > 1 ? area / (scene.areas.length - 1) : 0;
      for (let k = 0; k < n && i < MAX; k += 1, i += 1) {
        const distance = (r - 3) * Math.sqrt((k + 0.5) / n);
        const angle = k * GOLDEN;
        const jitter = spacing * 0.18;
        this.toX[i] = x + distance * Math.cos(angle) + (scatter() - 0.5) * jitter;
        this.toY[i] = y + distance * Math.sin(angle) + (scatter() - 0.5) * jitter;
        this.toAlpha[i] = 0.5 + 0.5 * (1 - (0.55 * k) / n) * (0.7 + 0.3 * this.seed[i]);
        this.toArea[i] = area;
        this.delay[i] = 0.55 * order + 0.45 * this.seed[i];
        if (i >= this.count) {
          // A new point rises from the backdrop grid near its seat.
          const spread = Math.max(region.w, region.h) * 0.45;
          this.fromX[i] = Math.round((this.toX[i] + (scatter() - 0.5) * spread) / GRID) * GRID;
          this.fromY[i] = Math.round((this.toY[i] + (scatter() - 0.5) * spread) / GRID) * GRID;
          this.fromAlpha[i] = 0;
          this.fromArea[i] = area;
        }
      }
    });
    const seated = i;
    // Points the new map does not need fade where they are.
    for (; i < this.count; i += 1) {
      this.toX[i] = this.fromX[i] + (this.seed[i] - 0.5) * 60;
      this.toY[i] = this.fromY[i] + 30 + this.seed[i] * 40;
      this.toAlpha[i] = 0;
      this.toArea[i] = this.fromArea[i] >= 0 && this.fromArea[i] < this.placed.length ? this.fromArea[i] : 0;
      this.delay[i] = this.seed[i];
    }
    this.count = Math.max(this.count, seated);
    this.live = seated;
    // Paused, a new map is placed at once: its clock would never carry it there.
    if (this.held) animate = false;
    this.morphAt = animate && !this.reduced ? now : now - MORPH_MS - MORPH_SPREAD_MS;

    this.buildCurves(scene);
    this.buildAnchors(scene, counts);
    // A resize moves the stops; the replay goes on from where it was.
    if (animate) this.routeAt = this.morphAt + MORPH_MS + 500;
    else if (first) this.routeAt = now + 300;
    this.previousBackdrop = animate ? this.backdrop : null;
    this.backdrop = this.paintBackdrop();
    this.events.onLayout?.(this.placed, symbolsPerPoint, { ...this.region });
  }

  private buildCurves(scene: FieldScene) {
    const index = new Map(this.placed.map((area, at) => [area.id, at]));
    const links = scene.links.filter((link) => index.has(link.source) && index.has(link.target) && link.source !== link.target);
    this.maxShare = Math.max(1, ...links.map((link) => link.weight));
    this.curves = links.map((link) => {
      const a = index.get(link.source)!;
      const b = index.get(link.target)!;
      const pa = this.placed[a];
      const pb = this.placed[b];
      const angle = Math.atan2(pb.y - pa.y, pb.x - pa.x);
      const shape = curveBetween(
        pa.x + Math.cos(angle) * pa.r * 0.92,
        pa.y + Math.sin(angle) * pa.r * 0.92,
        pb.x - Math.cos(angle) * pb.r * 0.92,
        pb.y - Math.sin(angle) * pb.r * 0.92,
      );
      const length = Math.hypot(shape.x1 - shape.x0, shape.y1 - shape.y0) * 1.05;
      const share = Math.sqrt(link.weight / this.maxShare);
      const n = Math.round(1 + 6 * share);
      const sparks = Array.from({ length: n }, (_, k) => k / n + 0.13 * (a + b));
      return { a, b, ...shape, length, share, sparks };
    });
  }

  /** One seat near each stop's area centre stands for the function the stop names. */
  private buildAnchors(scene: FieldScene, counts: number[]) {
    const starts: number[] = [];
    counts.reduce((at, n) => (starts.push(at), at + n), 0);
    const index = new Map(this.placed.map((area, at) => [area.id, at]));
    this.anchors = scene.stops.flatMap((stop, k) => {
      const area = index.get(stop.areaId);
      if (area === undefined) return [];
      const n = counts[area];
      const seat = Math.min(MAX - 1, starts[area] + Math.floor(n * (0.04 + 0.3 * ((k * 0.618) % 1))));
      return [{ x: this.toX[seat], y: this.toY[seat], area }];
    });
  }

  /** A dim grid across the whole canvas, lit in each area's colour around it. */
  private paintBackdrop(): HTMLCanvasElement {
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(this.width * this.dpr);
    canvas.height = Math.round(this.height * this.dpr);
    const ctx = canvas.getContext("2d")!;
    ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    const groups = new Map<string, number[]>();
    const { region } = this;
    // Each area lights the canvas around it in its own colour.
    ctx.globalCompositeOperation = "lighter";
    this.placed.forEach((area, index) => {
      const [r, g, b] = this.colors[index];
      const reach = area.r * 2.8 + 60;
      const light = ctx.createRadialGradient(area.x, area.y, 0, area.x, area.y, reach);
      light.addColorStop(0, `rgba(${r},${g},${b},0.16)`);
      light.addColorStop(0.45, `rgba(${r},${g},${b},0.05)`);
      light.addColorStop(1, `rgba(${r},${g},${b},0)`);
      ctx.fillStyle = light;
      ctx.fillRect(area.x - reach, area.y - reach, reach * 2, reach * 2);
    });
    ctx.globalCompositeOperation = "source-over";
    for (let y = GRID / 2; y < this.height; y += GRID) {
      for (let x = GRID / 2; x < this.width; x += GRID) {
        let best = -1;
        let glow = 0;
        let strongest = 0;
        this.placed.forEach((area, index) => {
          const reach = area.r * 2.4 + 40;
          const d2 = (x - area.x) ** 2 + (y - area.y) ** 2;
          const g = Math.exp(-d2 / (2 * reach * reach));
          glow += g;
          if (g > strongest) {
            strongest = g;
            best = index;
          }
        });
        const edge = Math.min(1, x / 120, (this.width - x) / 120, y / 90, (this.height - y) / 90);
        const left = x < region.x ? 0.35 + 0.65 * clamp01(1 - (region.x - x) / Math.max(1, region.x)) : 1;
        const alpha = (0.06 + 0.34 * Math.min(1, glow)) * clamp01(edge) * left;
        if (alpha < 0.012) continue;
        const color = strongest > 0.06 && best >= 0 ? best : -1;
        const key = `${color}:${Math.round(alpha * 40)}`;
        let group = groups.get(key);
        if (!group) groups.set(key, (group = []));
        group.push(x, y);
      }
    }
    for (const [key, points] of groups) {
      const [color, level] = key.split(":").map(Number);
      const [r, g, b] = color >= 0 ? this.colors[color] : [154, 160, 166];
      ctx.fillStyle = `rgba(${r},${g},${b},${(level / 40).toFixed(3)})`;
      ctx.beginPath();
      for (let k = 0; k < points.length; k += 2) {
        ctx.moveTo(points[k] + 0.8, points[k + 1]);
        ctx.arc(points[k], points[k + 1], 0.8, 0, Math.PI * 2);
      }
      ctx.fill();
    }
    return canvas;
  }

  private progress(i: number, now: number) {
    return ease(clamp01((now - this.morphAt - this.delay[i] * MORPH_SPREAD_MS) / MORPH_MS));
  }

  private currentAlpha(i: number, now: number) {
    const p = this.progress(i, now);
    return this.fromAlpha[i] + (this.toAlpha[i] - this.fromAlpha[i]) * p;
  }

  private currentArea(i: number, now: number) {
    return this.progress(i, now) < 0.5 && this.fromArea[i] >= 0 ? this.fromArea[i] : this.toArea[i];
  }

  private onMove = (event: PointerEvent) => {
    const rect = this.canvas.getBoundingClientRect();
    this.pointerX = event.clientX - rect.left;
    this.pointerY = event.clientY - rect.top;
    const hit = this.placed.findIndex(
      (area) => Math.hypot(area.x - this.pointerX, area.y - this.pointerY) < area.r + 14,
    );
    if (hit !== this.hover) {
      this.hover = hit;
      this.canvas.style.cursor = hit >= 0 ? "pointer" : "";
      this.events.onHover?.(hit >= 0 ? this.placed[hit].id : null);
    }
    this.wake();
  };

  private onLeave = () => {
    this.pointerX = this.pointerY = -1e4;
    if (this.hover !== -1) {
      this.hover = -1;
      this.canvas.style.cursor = "";
      this.events.onHover?.(null);
    }
  };

  private onClick = () => {
    if (this.hover >= 0) this.events.onPick?.(this.placed[this.hover].id);
  };

  /** Which stop the route shows at this moment, and how far along its arrival is. */
  private routeState(now: number): { at: number; travel: number; since: number } | null {
    const stops = this.anchors.length;
    if (stops < 2) return null;
    if (this.reduced) return { at: -1, travel: 1, since: 1e9 };
    const elapsed = now - this.routeAt;
    if (elapsed < 0) return { at: -2, travel: 0, since: 0 };
    const cycle = stops * (STOP_MS + TRAVEL_MS) + HOLD_MS;
    let t = elapsed % cycle;
    for (let at = 0; at < stops; at += 1) {
      const travel = at === 0 ? 0 : TRAVEL_MS;
      if (t < travel) return { at, travel: t / travel, since: -1 };
      t -= travel;
      if (t < STOP_MS) return { at, travel: 1, since: t };
      t -= STOP_MS;
    }
    return { at: -1, travel: 1, since: t };
  }

  private tick = (real: number) => {
    this.frame = 0;
    if (this.destroyed || !this.scene || !this.width) return;
    if (!this.visible) return;
    const now = this.clock(real);
    const { ctx } = this;
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, this.canvas.width, this.canvas.height);

    const morph = clamp01((now - this.morphAt) / (MORPH_MS + MORPH_SPREAD_MS));
    if (this.previousBackdrop && morph < 1) {
      ctx.globalAlpha = 1 - morph;
      ctx.drawImage(this.previousBackdrop, 0, 0);
    }
    if (this.backdrop) {
      ctx.globalAlpha = this.previousBackdrop ? morph : 1;
      ctx.drawImage(this.backdrop, 0, 0);
    }
    ctx.globalAlpha = 1;
    if (morph >= 1) {
      this.previousBackdrop = null;
      this.count = this.live;
    }
    ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);

    const settled = clamp01((now - this.morphAt - MORPH_MS * 0.6) / 600);
    this.drawCurves(now, settled);
    this.drawPoints(now);
    this.drawEmpty(settled);
    const route = this.routeState(now);
    if (settled > 0 && route) this.drawRoute(now, route, settled);
    this.reportRoute(route);

    if ((!this.reduced && !this.held) || morph < 1) this.frame = requestAnimationFrame(this.tick);
  };

  private drawCurves(now: number, settled: number) {
    const { ctx } = this;
    if (!settled) return;
    ctx.lineWidth = 1;
    const lit = this.emphasis().at;
    for (const curve of this.curves) {
      const touched = lit < 0 || curve.a === lit || curve.b === lit;
      const alpha = (0.05 + 0.2 * curve.share) * settled * (touched ? (lit >= 0 ? 2.2 : 1) : 0.25);
      ctx.strokeStyle = `rgba(232,234,237,${Math.min(0.6, alpha).toFixed(3)})`;
      ctx.beginPath();
      ctx.moveTo(curve.x0, curve.y0);
      ctx.quadraticCurveTo(curve.cx, curve.cy, curve.x1, curve.y1);
      ctx.stroke();
      if (this.reduced) continue;
      // Sparks run caller to callee, a short trail behind each.
      const [r, g, b] = this.colors[curve.a];
      const speed = 0.07 / Math.max(80, curve.length);
      for (const offset of curve.sparks) {
        const head = (offset + now * speed) % 1;
        for (let k = 0; k < 4; k += 1) {
          const t = head - k * 0.018;
          if (t < 0) continue;
          const [x, y] = bezier(curve, t);
          const fade = Math.sin(Math.PI * t);
          ctx.fillStyle = `rgba(${Math.round((r + 255) / 2)},${Math.round((g + 255) / 2)},${Math.round((b + 255) / 2)},${(
            (0.9 - k * 0.22) * fade * settled * (touched ? 1 : 0.3)
          ).toFixed(3)})`;
          ctx.beginPath();
          ctx.arc(x, y, 1.3 - k * 0.2, 0, Math.PI * 2);
          ctx.fill();
        }
      }
    }
  }

  private drawPoints(now: number) {
    const { ctx } = this;
    for (const bucket of this.buckets) bucket.length = 0;
    const push = !this.reduced && !this.held && this.pointerX > -1e3;
    const { radius, force, spring, damping } = POINTER;
    const breathe = this.reduced ? 0 : 1;
    const stand = this.emphasis();
    for (let i = 0; i < this.count; i += 1) {
      const p = this.progress(i, now);
      // Each point arcs to its seat, bending to the right of its flight so an
      // area gathers like a slow vortex rather than flying straight in.
      const dx0 = this.toX[i] - this.fromX[i];
      const dy0 = this.toY[i] - this.fromY[i];
      const arc = Math.sin(Math.PI * p) * (0.18 + 0.12 * this.seed[i]);
      let x = this.fromX[i] + dx0 * p - dy0 * arc;
      let y = this.fromY[i] + dy0 * p + dx0 * arc;
      x += breathe * Math.sin(now * 0.0005 + this.seed[i] * 40) * 0.7;
      y += breathe * Math.cos(now * 0.00043 + this.seed[i] * 31) * 0.7;
      if (push) {
        const dx = x + this.offX[i] - this.pointerX;
        const dy = y + this.offY[i] - this.pointerY;
        const d2 = dx * dx + dy * dy;
        if (d2 < radius * radius && d2 > 0.01) {
          const d = Math.sqrt(d2);
          const shove = (1 - d / radius) ** 2 * force;
          this.velX[i] += (dx / d) * shove;
          this.velY[i] += (dy / d) * shove;
        }
      }
      this.velX[i] = (this.velX[i] - this.offX[i] * spring) * damping;
      this.velY[i] = (this.velY[i] - this.offY[i] * spring) * damping;
      this.offX[i] += this.velX[i];
      this.offY[i] += this.velY[i];
      x += this.offX[i];
      y += this.offY[i];
      this.drawX[i] = x;
      this.drawY[i] = y;

      const area = this.currentArea(i, now);
      if (area < 0 || area >= this.placed.length) continue;
      let alpha = this.fromAlpha[i] + (this.toAlpha[i] - this.fromAlpha[i]) * p;
      alpha *= 0.82 + 0.18 * Math.sin(now * 0.0016 + this.seed[i] * 40) * breathe;
      if (stand.at >= 0) alpha *= area === stand.at ? stand.on : stand.off;
      if (alpha < 0.03) continue;
      const level = Math.min(LEVELS - 1, Math.max(0, Math.round(alpha * (LEVELS - 1))));
      this.buckets[area * LEVELS + level].push(i);
    }
    ctx.globalCompositeOperation = "lighter";
    // A wide faint disc under each point first, so dense areas bloom like light.
    for (const [styles, size] of [[this.glows, this.radius * 3.2], [this.fills, this.radius]] as const) {
      this.buckets.forEach((bucket, at) => {
        if (!bucket.length) return;
        ctx.fillStyle = styles[(at / LEVELS) | 0][at % LEVELS];
        ctx.beginPath();
        for (const i of bucket) {
          ctx.moveTo(this.drawX[i] + size, this.drawY[i]);
          ctx.arc(this.drawX[i], this.drawY[i], size, 0, Math.PI * 2);
        }
        ctx.fill();
      });
    }
    ctx.globalCompositeOperation = "source-over";
  }

  /** Areas with no recorded symbols: a hollow ring where their points would be. */
  private drawEmpty(settled: number) {
    if (!settled) return;
    const { ctx } = this;
    ctx.lineWidth = 1;
    ctx.setLineDash([2, 3]);
    this.placed.forEach((area, index) => {
      if (this.counts[index]) return;
      ctx.strokeStyle = `rgba(154,160,166,${(0.6 * settled).toFixed(3)})`;
      ctx.beginPath();
      ctx.arc(area.x, area.y, 6, 0, Math.PI * 2);
      ctx.stroke();
    });
    ctx.setLineDash([]);
  }

  private drawRoute(now: number, route: { at: number; travel: number; since: number }, settled: number) {
    const { ctx } = this;
    const shown = route.at === -1 ? this.anchors.length - 1 : route.at;
    if (shown < 0) return;
    const segment = (k: number) => {
      const a = this.anchors[k - 1];
      const b = this.anchors[k];
      return curveBetween(a.x, a.y, b.x, b.y, a.area === b.area ? 0.5 : 0.2);
    };
    ctx.lineCap = "round";
    // Finished legs stay drawn, each in the colour of the area it arrives in.
    for (let k = 1; k <= shown; k += 1) {
      const leg = segment(k);
      const [r, g, b] = this.colors[this.anchors[k].area];
      const last = k === shown && route.at !== -1;
      const upto = last ? route.travel : 1;
      ctx.strokeStyle = `rgba(${r},${g},${b},${((last ? 0.95 : 0.6) * settled).toFixed(3)})`;
      ctx.lineWidth = last ? 2.2 : 1.6;
      ctx.beginPath();
      ctx.moveTo(leg.x0, leg.y0);
      const steps = 28;
      for (let s = 1; s <= steps * upto; s += 1) {
        const [x, y] = bezier(leg, s / steps);
        ctx.lineTo(x, y);
      }
      ctx.stroke();
      if (last && route.travel < 1) {
        const [x, y] = bezier(leg, route.travel);
        ctx.fillStyle = "rgba(255,255,255,0.95)";
        ctx.beginPath();
        ctx.arc(x, y, 3, 0, Math.PI * 2);
        ctx.fill();
      }
    }
    // Stops: a filled seat with a ring; the current one ripples once on arrival.
    for (let k = 0; k <= shown; k += 1) {
      if (k === shown && route.travel < 1) break;
      const { x, y, area } = this.anchors[k];
      const [r, g, b] = this.colors[area];
      const current = k === shown && route.at !== -1;
      ctx.fillStyle = `rgba(${r},${g},${b},${settled.toFixed(3)})`;
      ctx.beginPath();
      ctx.arc(x, y, current ? 5 : 3.4, 0, Math.PI * 2);
      ctx.fill();
      ctx.strokeStyle = `rgba(255,255,255,${((current ? 0.9 : 0.35) * settled).toFixed(3)})`;
      ctx.lineWidth = 1.4;
      ctx.beginPath();
      ctx.arc(x, y, current ? 9 : 6, 0, Math.PI * 2);
      ctx.stroke();
      if (current && route.since >= 0 && route.since < 900) {
        const t = route.since / 900;
        ctx.strokeStyle = `rgba(${r},${g},${b},${(0.7 * (1 - t)).toFixed(3)})`;
        ctx.beginPath();
        ctx.arc(x, y, 9 + 26 * ease(t), 0, Math.PI * 2);
        ctx.stroke();
      }
    }
  }

  private reportRoute(route: { at: number; travel: number; since: number } | null) {
    let state: RouteState | null = null;
    if (route && route.at >= -1) {
      const anchor = this.anchors[route.at === -1 ? this.anchors.length - 1 : route.at];
      state = { at: route.at, x: anchor.x, y: anchor.y, moving: route.travel < 1 };
    }
    const key = state ? `${state.at}:${state.moving}:${Math.round(state.x)}:${Math.round(state.y)}` : "";
    if (key === this.lastRoute) return;
    this.lastRoute = key;
    this.events.onRoute?.(state);
  }
}
