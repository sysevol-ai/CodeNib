import { memo, useEffect, useMemo, useRef, useState, type ReactNode, type RefObject } from "react";
import { highlightLines } from "@/lib/highlight";
import { cn } from "@/lib/utils";

/** Coloured code. React writes the words in again whenever it is handed
 *  another object for them, though they are the same: what is selected there is
 *  lost, and the page is short for a moment. So it is handed the same one. */
export function Coloured({ html, className, as: Tag = "span" }: { html: string; className?: string; as?: "span" | "code" }) {
  const inner = useMemo(() => ({ __html: html }), [html]);
  return <Tag className={className} dangerouslySetInnerHTML={inner} />;
}

/** One line of code, coloured for its language. Used where lines arrive one
 *  at a time, such as a diff; whole snippets go through CodeLines. */
export function CodeLine({ text, lang }: { text: string; lang?: string }) {
  const html = useMemo(() => highlightLines(text, lang)[0] ?? "", [text, lang]);
  return <Coloured className="hljs" html={html} />;
}

/** Past this many lines, rows go in blocks the browser may skip while they
 *  are off screen (``.code-chunk``), so a long file scrolls like a short one. */
const NONE: number[] = [];
const CHUNKED_FROM = 400;
const CHUNK = 100;
/** Past this many lines, a block's rows are made only when it comes near
 *  the screen (an empty block of the same height stands in until then): a
 *  long file opens, and takes in more lines, without building every row. */
const LAZY_FROM = 1000;
/** The blocks at the top are made at once, so the file shows straight away. */
const EAGER_BLOCKS = 5;
const ROW_PX = 22;
/** A long file shown in a scroll area keeps only the rows near the screen,
 *  in blocks of this many, as a native editor draws only what is visible:
 *  scrolling makes a few small blocks at a time, and the page never holds
 *  the whole file. Rows above and below stand in as one empty span each, of
 *  their exact height, so the scrollbar and the rows on screen never move. */
const BLOCK = 25;
/** How far past the screen's edges rows are kept made. */
const OVERSCAN_PX = 1200;

/** A long file is coloured in segments of this many lines, the size of a
 *  page the file view fetches, each kept once coloured: a page landing then
 *  colours only its own lines, not the whole file again. A string or comment
 *  that crosses a segment's edge may lose its colour there. */
const SEGMENT = 1000;
const segments = new Map<string, string[]>();

function highlightLong(text: string, file?: string): string[] {
  const all = text.split("\n");
  if (all.length <= SEGMENT) return highlightLines(text, file);
  const out: string[] = [];
  for (let i = 0; i < all.length; i += SEGMENT) {
    const part = all.slice(i, i + SEGMENT).join("\n");
    const key = `${file ?? ""}\u0000${part}`;
    let lines = segments.get(key);
    if (!lines) {
      lines = highlightLines(part, file);
      segments.set(key, lines);
      // Keep the last few files' segments, not every file ever opened.
      if (segments.size > 24) segments.delete(segments.keys().next().value!);
    }
    out.push(...lines);
  }
  return out;
}

type RowProps = {
  marked: Set<number>;
  gutter?: (n: number) => ReactNode;
  rowClass?: (n: number) => string | false | undefined;
};

function Row({ line, n, marked, gutter, rowClass }: RowProps & { line: string; n: number }) {
  return (
    <span data-n={n} className={cn("code-row", marked.has(n) && "is-hl", rowClass?.(n))}>
      {gutter && gutter(n)}
      <span className="code-n" aria-hidden="true">
        {n}
      </span>
      <Coloured className="code-t" html={line} />
    </span>
  );
}

/** One block of a long file. A page landing below leaves the blocks above
 *  as they were (their coloured lines are the same strings), so React does
 *  not rebuild thousands of rows each time. */
const Chunk = memo(
  function Chunk({ rows, base, lazy, ...rest }: RowProps & { rows: string[]; base: number; lazy: boolean }) {
    const ref = useRef<HTMLSpanElement>(null);
    // Once made, a block stays made: scrolling back costs nothing, and what
    // was seen stays selectable.
    const [near, setNear] = useState(!lazy);
    useEffect(() => {
      if (near) return;
      const el = ref.current;
      if (!el || typeof IntersectionObserver === "undefined") return setNear(true);
      const seen = new IntersectionObserver((entries) => entries.some((e) => e.isIntersecting) && setNear(true), {
        root: el.closest("[data-radix-scroll-area-viewport]"),
        rootMargin: "1500px 0px",
      });
      seen.observe(el);
      return () => seen.disconnect();
    }, [near]);
    useEffect(() => {
      if (!lazy) setNear(true);
    }, [lazy]);
    if (!near)
      return (
        <span
          ref={ref}
          className="code-chunk is-waiting"
          data-from={base}
          data-to={base + rows.length - 1}
          style={{ height: `${rows.length * ROW_PX}px` }}
          aria-hidden="true"
        />
      );
    return (
      <span ref={ref} className="code-chunk" style={{ containIntrinsicBlockSize: `auto ${rows.length * ROW_PX}px` }}>
        {rows.map((line, i) => (
          <Row key={base + i} line={line} n={base + i} {...rest} />
        ))}
      </span>
    );
  },
  (a, b) =>
    a.base === b.base &&
    a.lazy === b.lazy &&
    a.marked === b.marked &&
    a.gutter === b.gutter &&
    a.rowClass === b.rowClass &&
    a.rows.length === b.rows.length &&
    a.rows.every((line, i) => line === b.rows[i]),
);

/** The line a DOM node is on, by its row's ``data-n``. */
function rowLine(node: Node | null): number | null {
  const el = node instanceof Element ? node : node?.parentElement;
  const row = el?.closest<HTMLElement>("[data-n]");
  return row ? Number(row.dataset.n) : null;
}

/** The blocks to keep made: those near the visible part of the scroll area
 *  the code is in, or of the window when it is in none. */
function useNearBlocks(code: RefObject<HTMLElement | null>, blocks: number): { lo: number; hi: number } | null {
  const [near, setNear] = useState<{ lo: number; hi: number } | null>({
    lo: 0,
    hi: Math.min(blocks - 1, Math.ceil((1000 + OVERSCAN_PX) / (ROW_PX * BLOCK))),
  });
  useEffect(() => {
    const el = code.current;
    if (!el) return setNear(null);
    const viewport = el.closest<HTMLElement>("[data-radix-scroll-area-viewport]");
    let frame = 0;
    const measure = () => {
      frame = 0;
      const row = el.querySelector<HTMLElement>(".code-row");
      const rowPx = row?.offsetHeight || ROW_PX;
      // The stand-ins take the rows' real height, whatever the gutter adds.
      if (row) el.style.setProperty("--code-row-px", `${rowPx}px`);
      const blockPx = rowPx * BLOCK;
      const view = viewport ? viewport.getBoundingClientRect() : { top: 0, height: window.innerHeight };
      const above = view.top - el.getBoundingClientRect().top;
      const lo = Math.max(0, Math.floor((above - OVERSCAN_PX) / blockPx));
      const hi = Math.min(blocks - 1, Math.floor((above + view.height + OVERSCAN_PX) / blockPx));
      setNear((was) => (was && was.lo === lo && was.hi === hi ? was : { lo, hi }));
    };
    const later = () => {
      if (!frame) frame = requestAnimationFrame(measure);
    };
    measure();
    // Scroll events do not bubble: the window hears a nested scroller's only
    // when listening in the capture phase.
    const scroller: HTMLElement | Window = viewport ?? window;
    scroller.addEventListener("scroll", later, { passive: true, capture: !viewport });
    const resized = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(later);
    resized?.observe(viewport ?? document.documentElement);
    return () => {
      scroller.removeEventListener("scroll", later, { capture: !viewport });
      resized?.disconnect();
      if (frame) cancelAnimationFrame(frame);
    };
  }, [code, blocks]);
  return near;
}

/** The lines a selection in this code starts and ends on (or a caret's
 *  line, which a shift-click may extend), kept made while it lasts so
 *  scrolling away does not drop it. */
function useSelectedLines(code: RefObject<HTMLElement | null>): [number, number] | null {
  const [lines, setLines] = useState<[number, number] | null>(null);
  useEffect(() => {
    const changed = () => {
      const sel = window.getSelection();
      const el = code.current;
      const inside = sel && sel.rangeCount > 0 && el && (el.contains(sel.anchorNode) || el.contains(sel.focusNode));
      const a = inside ? rowLine(sel.anchorNode) : null;
      const b = inside ? rowLine(sel.focusNode) : null;
      setLines((was) => {
        if (a == null && b == null) return was ? null : was;
        const next: [number, number] = [a ?? b!, b ?? a!];
        return was && was[0] === next[0] && was[1] === next[1] ? was : next;
      });
    };
    document.addEventListener("selectionchange", changed);
    return () => document.removeEventListener("selectionchange", changed);
  }, [code]);
  return lines;
}

/** A long file: only the blocks near the screen (and those holding lines
 *  that must be there, or a selection's ends) are made. */
function WindowedLines({
  shown,
  first,
  widest,
  className,
  pinned,
  ...rest
}: RowProps & { shown: string[]; first: number; widest: number; className?: string; pinned: number[] }) {
  const code = useRef<HTMLElement>(null);
  const blocks = Math.ceil(shown.length / BLOCK);
  const near = useNearBlocks(code, blocks);
  const selected = useSelectedLines(code);
  const keep = new Set<number>();
  for (const n of [...pinned, ...(selected ?? [])]) {
    const b = Math.floor((n - first) / BLOCK);
    if (b >= 0 && b < blocks) keep.add(b);
  }
  const parts: ReactNode[] = [];
  let gap = -1;
  const closeGap = (upTo: number) => {
    if (gap < 0) return;
    const from = first + gap * BLOCK;
    const to = first + Math.min(shown.length, upTo * BLOCK) - 1;
    parts.push(
      <span
        key={`gap:${gap}`}
        className="code-chunk is-waiting"
        data-from={from}
        data-to={to}
        style={{ height: `calc(${to - from + 1} * var(--code-row-px, ${ROW_PX}px))` }}
        aria-hidden="true"
      />,
    );
    gap = -1;
  };
  for (let b = 0; b < blocks; b++) {
    const made = near === null || (b >= near.lo && b <= near.hi) || keep.has(b);
    if (!made) {
      if (gap < 0) gap = b;
      continue;
    }
    closeGap(b);
    parts.push(
      <Chunk key={b} rows={shown.slice(b * BLOCK, (b + 1) * BLOCK)} base={first + b * BLOCK} lazy={false} {...rest} />,
    );
  }
  closeGap(blocks);
  return (
    <pre className={cn("code-lines hljs", className)}>
      <code ref={code} className="code-windowed" style={{ minWidth: `max(100%, calc(${widest}ch + 100px))` }}>
        {parts}
      </code>
    </pre>
  );
}

export function CodeLines({
  text,
  start,
  from,
  to,
  highlight = NONE,
  className,
  file,
  gutter,
  rowClass,
  ready = NONE,
}: {
  text: string;
  start: number;
  from?: number;
  to?: number;
  highlight?: number[];
  className?: string;
  /** The file the code is from, for its language. */
  file?: string;
  /** Something shown left of each line's number, such as who last changed it. */
  gutter?: (n: number) => ReactNode;
  /** More classes for one line's row. */
  rowClass?: (n: number) => string | false | undefined;
  /** Lines that must be on the page at once, such as one to scroll to. */
  ready?: number[];
}) {
  const lines = useMemo(() => highlightLong(text, file), [text, file]);
  const first = from ?? start;
  const last = to ?? start + lines.length - 1;
  const shown = lines.slice(first - start, last - start + 1);
  const marked = useMemo(() => new Set(highlight), [highlight]);
  const row = (line: string, i: number) => (
    <Row key={first + i} line={line} n={first + i} marked={marked} gutter={gutter} rowClass={rowClass} />
  );
  // A skipped block has no width of its own, so the longest line sets the
  // width up front: horizontal scrolling does not change as blocks appear.
  const widest = useMemo(
    () =>
      shown.length < CHUNKED_FROM
        ? 0
        : text
            .split("\n")
            .slice(first - start, last - start + 1)
            .reduce((w, l) => Math.max(w, l.replace(/\t/g, "    ").length), 0),
    [text, first, last, start, shown.length],
  );
  if (shown.length < CHUNKED_FROM)
    return (
      <pre className={cn("code-lines hljs", className)}>
        <code>{shown.map(row)}</code>
      </pre>
    );
  if (shown.length >= LAZY_FROM)
    return (
      <WindowedLines
        shown={shown}
        first={first}
        widest={widest}
        className={className}
        pinned={ready}
        marked={marked}
        gutter={gutter}
        rowClass={rowClass}
      />
    );
  const chunks: string[][] = [];
  for (let i = 0; i < shown.length; i += CHUNK) chunks.push(shown.slice(i, i + CHUNK));
  return (
    <pre className={cn("code-lines hljs", className)}>
      <code style={{ minWidth: `max(100%, calc(${widest}ch + 100px))` }}>
        {chunks.map((rows, c) => (
          <Chunk
            key={c}
            rows={rows}
            base={first + c * CHUNK}
            lazy={
              shown.length >= LAZY_FROM &&
              c >= EAGER_BLOCKS &&
              ![...highlight, ...ready].some((n) => n >= first + c * CHUNK && n < first + c * CHUNK + rows.length)
            }
            marked={marked}
            gutter={gutter}
            rowClass={rowClass}
          />
        ))}
      </code>
    </pre>
  );
}
