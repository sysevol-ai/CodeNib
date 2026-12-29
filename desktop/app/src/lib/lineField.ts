// All of a repository's code at once: every file is a strip, every line of it a
// stroke as long as the line, at its indent. A line is bright when it is
// written and cools as other work comes after it. The replay plays commits over it and
// a review lights the lines of one behaviour in it.

export interface FieldFile {
  path: string;
  /** The shapes of its lines before the first step (see replay.py). */
  before: string;
}

export interface FieldStep {
  /** `[file, hunks]`, a hunk being `[line, lines gone, shapes written]`. */
  changes: [number, [number, number, string][]][];
}

/** A file as one step left it. */
interface Version {
  step: number;
  /** For each line the step that wrote it; -1 from before the first. */
  born: Int16Array;
  /** Its indent and length, as `indent << 8 | length`. */
  shape: Uint16Array;
  /** Lines of the version before that this step took out. */
  gone: [number, number][];
}

interface Strip {
  path: string;
  versions: Version[];
  /** The most lines it ever has here. */
  most: number;
  x: number;
  y: number;
  /** Its height with the most lines. */
  room: number;
}

const digit = (text: string, at: number) => {
  const code = text.charCodeAt(at);
  return code > 92 ? code - 36 : code - 35;
};

function shapesOf(text: string): Uint16Array {
  const out = new Uint16Array(text.length / 2);
  for (let i = 0; i < out.length; i++) out[i] = (digit(text, 2 * i) << 8) | digit(text, 2 * i + 1);
  return out;
}

/** A long file is told by less than its length, so that short ones are seen. */
const units = (lines: number) => (lines ? Math.max(3, Math.pow(lines, 0.72)) : 0);

/** So few files are drawn large: see `layout`. */
export const FEW = 12;
const GAP = 7;
const LABEL = 24;
/** How many steps a line takes to cool. */
const COOL = 14;
const SHADES = 16;

type Rgb = [number, number, number];
const HOT: Rgb = [226, 244, 255];
const NIB: Rgb = [61, 184, 240];
const COLD: Rgb = [52, 72, 86];
const OLD = "#262d32";
const GONE = "224, 122, 128";

const mix = (a: Rgb, b: Rgb, t: number): Rgb => [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t];
const css = (c: Rgb) => `rgb(${c.map(Math.round).join(",")})`;
/** From just written to cold. */
const HEAT = Array.from({ length: SHADES }, (_, i) => {
  const t = i / (SHADES - 1);
  return css(t < 0.18 ? mix(HOT, NIB, t / 0.18) : mix(NIB, COLD, Math.sqrt((t - 0.18) / 0.82)));
});

export interface Spot {
  file: number;
  /** The line under the pointer, from 1. */
  line: number;
}

export class LineField {
  readonly strips: Strip[];
  private readonly steps: FieldStep[];
  private width = 0;
  private height = 0;
  private dpr = 1;
  private column = 20;
  /** How much taller than wide a strip is drawn; see `layout`. */
  private stretch = 1;
  labels: { text: string; x: number; room: number }[] = [];
  /** The field at rest, drawn once for each step. */
  private readonly still = document.createElement("canvas");
  private stillOf = "";
  /** Of the lines a step wrote, those to light; all of them without it. */
  private lit: ((file: number, line: number) => boolean) | null = null;
  /** The widest a strip is. */
  widest = 64;

  constructor(files: FieldFile[], steps: FieldStep[]) {
    this.steps = steps;
    this.strips = files.map(({ path, before }) => {
      const shape = shapesOf(before);
      return {
        path,
        versions: [{ step: -1, born: new Int16Array(shape.length).fill(-1), shape, gone: [] }],
        most: shape.length,
        x: 0,
        y: 0,
        room: 0,
      };
    });
    steps.forEach((step, n) => {
      for (const [file, hunks] of step.changes) {
        const strip = this.strips[file];
        const was = strip.versions[strip.versions.length - 1];
        const parts = hunks.map(([at, gone, text]) => ({ at, gone, shape: shapesOf(text) }));
        const length = parts.reduce((sum, h) => sum + h.shape.length - h.gone, was.shape.length);
        const born = new Int16Array(length);
        const shape = new Uint16Array(length);
        let from = 0;
        let to = 0;
        const keep = (until: number) => {
          born.set(was.born.subarray(from, until), to);
          shape.set(was.shape.subarray(from, until), to);
          to += until - from;
        };
        for (const h of parts) {
          keep(h.at);
          born.fill(n, to, to + h.shape.length);
          shape.set(h.shape, to);
          to += h.shape.length;
          from = h.at + h.gone;
        }
        keep(was.shape.length);
        strip.versions.push({ step: n, born, shape, gone: parts.filter((h) => h.gone).map((h) => [h.at, h.at + h.gone]) });
        strip.most = Math.max(strip.most, length);
      }
    });
  }

  /** How wide a strip is drawn. */
  get wide() {
    return this.column;
  }

  /** The file as it was after *step*. */
  at(file: number, step: number): Version {
    const { versions } = this.strips[file];
    let low = 0;
    let high = versions.length - 1;
    while (low < high) {
      const middle = (low + high + 1) >> 1;
      if (versions[middle].step <= step) low = middle;
      else high = middle - 1;
    }
    return versions[low];
  }

  /** The steps that changed a file. */
  touching(file: number): number[] {
    return this.strips[file].versions.slice(1).map((v) => v.step);
  }

  /** Give every strip its place: folders side by side, as large as fits. */
  layout(width: number, height: number, dpr: number) {
    if (!width || !height || (width === this.width && height === this.height && dpr === this.dpr)) return;
    Object.assign(this, { width, height, dpr });
    this.stillOf = "";
    this.still.width = Math.round(width * dpr);
    this.still.height = Math.round(height * dpr);
    const order = this.strips.map((_, i) => i).filter((i) => this.strips[i].most);
    const groups = grouped(order.map((i) => ({ i, path: this.strips[i].path, size: units(this.strips[i].most) })));
    let low = 0.05;
    // A handful of files may be drawn larger than a whole project's are, so
    // that a small change, or a young project, is not a mark in a corner.
    let high = order.length <= FEW ? 24 : 8;
    for (let i = 0; i < 18; i++) {
      const middle = (low + high) / 2;
      if (this.place(groups, middle) <= width) low = middle;
      else high = middle;
    }
    this.stretch = 1;
    this.place(groups, low);
    if (order.length > FEW) return;
    // Few files reach their width long before their height: let them stand
    // taller, up to most of the room, as long as they still fit side by side.
    const lowest = Math.max(...order.map((i) => this.strips[i].y + this.strips[i].room));
    this.stretch = Math.max(1, Math.min(3, (height * 0.8 - LABEL) / Math.max(1, lowest - LABEL)));
    if (this.place(groups, low) > width) {
      this.stretch = 1;
      this.place(groups, low);
    }
  }

  private place(groups: Group[], scale: number): number {
    this.column = Math.round(Math.min(this.widest, Math.max(9, 12 + 14 * scale)));
    const bottom = this.height - 2;
    const column = this.column + GAP;
    this.labels = [];
    let x = 0;
    for (const group of groups) {
      const start = x;
      let y = LABEL;
      for (const { i, size } of group.files) {
        const room = Math.min(bottom - LABEL, size * scale * this.stretch);
        if (y > LABEL && y + room > bottom) {
          x += column;
          y = LABEL;
        }
        Object.assign(this.strips[i], { x, y, room });
        y += room + Math.max(2, Math.min(7, scale * 5));
      }
      x += column;
      this.labels.push({ text: group.name, x: start, room: x - start - GAP });
      x += 12;
    }
    return x - 12 - GAP;
  }

  /** Light only some of the lines just written; the others stand cold. */
  light(lit: ((file: number, line: number) => boolean) | null) {
    this.lit = lit;
    this.stillOf = "";
  }

  /** What is under a point of the field at *step*. */
  spot(x: number, y: number, step: number): Spot | null {
    for (let file = 0; file < this.strips.length; file++) {
      const s = this.strips[file];
      if (!s.room || x < s.x - 2 || x > s.x + this.column + 2 || y < s.y - 1 || y > s.y + s.room + 1) continue;
      const lines = this.at(file, step).shape.length;
      const height = this.tall(s, lines);
      if (!lines || y > s.y + height + 2) return null;
      return { file, line: Math.min(lines, Math.max(1, Math.ceil(((y - s.y) / height) * lines))) };
    }
    return null;
  }

  private tall(s: Strip, lines: number) {
    return s.most ? (s.room * units(lines)) / units(s.most) : 0;
  }

  /** The rows of a version as they are drawn: a row that stands for several
   *  lines shows the newest of them. */
  private rows(s: Strip, v: Version, each: (y: number, h: number, x: number, w: number, born: number, first: number, last: number) => void) {
    const lines = v.shape.length;
    if (!lines) return;
    const { dpr } = this;
    const tall = this.tall(s, lines) * dpr;
    const pitch = Math.max(dpr > 1 ? 2 : 1, tall / lines);
    const count = Math.max(1, Math.min(lines, Math.floor(tall / pitch)));
    // Rows that stand far apart are drawn heavier, so that they still read as one file.
    const h = pitch >= 3 ? Math.min(pitch - 1, Math.max(3 * dpr, 0.5 * pitch)) : pitch >= 2 ? pitch - 0.8 : 1;
    const wide = (this.column * dpr) / 88;
    for (let r = 0; r < count; r++) {
      const first = Math.floor((r * lines) / count);
      const last = Math.max(first + 1, Math.floor(((r + 1) * lines) / count));
      let pick = first;
      for (let i = first + 1; i < last; i++) if (v.born[i] > v.born[pick] || (v.born[i] === v.born[pick] && (v.shape[i] & 255) > (v.shape[pick] & 255))) pick = i;
      const indent = v.shape[pick] >> 8;
      const length = v.shape[pick] & 255;
      if (length > indent) each(s.y * dpr + r * pitch, h, (s.x * dpr) + indent * wide, Math.max(dpr, (length - indent) * wide), v.born[pick], first, last);
    }
  }

  private draw(ctx: CanvasRenderingContext2D, file: number, step: number, dim: number) {
    const s = this.strips[file];
    const paths: (Path2D | undefined)[] = [];
    this.rows(s, this.at(file, step), (y, h, x, w, born, first, last) => {
      if (this.lit && born === step) {
        let on = false;
        for (let i = first; i < last && !on; i++) on = this.lit(file, i + 1);
        if (!on) born = step - COOL;
      }
      const shade = born < 0 ? SHADES : Math.min(SHADES - 1, Math.floor(((step - born) / COOL) * (SHADES - 1)));
      (paths[shade] ??= new Path2D()).rect(x, y, w, h);
    });
    ctx.globalAlpha = dim;
    paths.forEach((path, shade) => {
      if (!path) return;
      ctx.fillStyle = shade === SHADES ? OLD : HEAT[shade];
      ctx.fill(path);
    });
    ctx.globalAlpha = 1;
  }

  /**
   * One frame: the field after *step*, its own change drawn as far as
   * *progress* (0 to 1). First what goes, in red; then what comes, written
   * down the strip.
   */
  frame(ctx: CanvasRenderingContext2D, step: number, progress: number, only: number | null) {
    const { dpr } = this;
    const moving = progress < 1 && step >= 0 ? new Set(this.steps[step].changes.map(([file]) => file)) : new Set<number>();
    const key = `${step} ${moving.size ? "moving" : "still"} ${only}`;
    if (this.stillOf !== key) {
      const under = this.still.getContext("2d")!;
      under.clearRect(0, 0, this.still.width, this.still.height);
      for (let file = 0; file < this.strips.length; file++)
        if (this.strips[file].room && !moving.has(file)) this.draw(under, file, step, only === null || only === file ? 1 : 0.35);
      this.stillOf = key;
    }
    ctx.clearRect(0, 0, ctx.canvas.width, ctx.canvas.height);
    ctx.drawImage(this.still, 0, 0);
    if (!moving.size) return;
    const leaving = Math.max(0, 1 - progress / 0.3);
    const coming = Math.max(0, (progress - 0.25) / 0.6);
    for (const [file] of this.steps[step].changes) {
      const s = this.strips[file];
      if (!s.room) continue;
      const dim = only === null || only === file ? 1 : 0.35;
      if (leaving > 0) {
        this.draw(ctx, file, step - 1, dim);
        const { gone } = this.at(file, step);
        if (gone.length) {
          const path = new Path2D();
          this.rows(s, this.at(file, step - 1), (y, h, _x, _w, _born, first, last) => {
            if (gone.some(([a, b]) => a < last && b > first)) path.rect((s.x - 1) * dpr, y, (this.column + 2) * dpr * (1 - leaving * 0.4), h);
          });
          ctx.fillStyle = `rgba(${GONE}, ${0.9 * leaving * dim})`;
          ctx.fill(path);
        }
        continue;
      }
      const v = this.at(file, step);
      const old = new Path2D();
      const fresh = new Path2D();
      const cooled: (Path2D | undefined)[] = [];
      const head = coming * v.shape.length;
      this.rows(s, v, (y, h, x, w, born, first) => {
        if (born === step) {
          if (first > head) return;
          fresh.rect(x, y, w, h);
        } else if (born < 0) old.rect(x, y, w, h);
        else (cooled[Math.min(SHADES - 1, Math.floor(((step - born) / COOL) * (SHADES - 1)))] ??= new Path2D()).rect(x, y, w, h);
      });
      ctx.globalAlpha = dim;
      ctx.fillStyle = OLD;
      ctx.fill(old);
      cooled.forEach((path, shade) => {
        ctx.fillStyle = HEAT[shade];
        if (path) ctx.fill(path);
      });
      ctx.fillStyle = HEAT[0];
      ctx.fill(fresh);
      ctx.globalAlpha = 1;
    }
  }

}

interface Group {
  name: string;
  files: { i: number; path: string; size: number }[];
}

/** Files by folder: a folder that holds much of the field is told by the ones
 *  in it, and the small ones stand together at the end. */
function grouped(files: Group["files"]): Group[] {
  const all = files.reduce((sum, f) => sum + f.size, 0);
  const split = (own: Group["files"], depth: number): Group[] => {
    const by = new Map<string, Group["files"]>();
    for (const f of own) {
      const parts = f.path.split("/");
      const name = parts.length > depth + 1 ? parts.slice(0, depth + 1).join("/") : parts.slice(0, -1).join("/") || "/";
      by.set(name, [...(by.get(name) ?? []), f]);
    }
    return [...by].flatMap(([name, inside]) => {
      const size = inside.reduce((sum, f) => sum + f.size, 0);
      const deeper = inside.some((f) => f.path.split("/").length > depth + 2);
      return size > all * 0.3 && deeper && depth < 5 ? split(inside, depth + 1) : [{ name, files: inside }];
    });
  };
  const groups = split(files, 0);
  const size = (g: Group) => g.files.reduce((sum, f) => sum + f.size, 0);
  const large = groups.filter((g) => size(g) >= all * 0.035);
  const small = groups.filter((g) => size(g) < all * 0.035).flatMap((g) => g.files);
  return small.length ? [...large, { name: large.length ? "elsewhere" : "files", files: small }] : large;
}
