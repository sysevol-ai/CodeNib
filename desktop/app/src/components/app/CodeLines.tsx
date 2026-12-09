import { memo, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { highlightLines } from "@/lib/highlight";
import { cn } from "@/lib/utils";

/** One line of code, coloured for its language. Used where lines arrive one
 *  at a time, such as a diff; whole snippets go through CodeLines. */
export function CodeLine({ text, lang }: { text: string; lang?: string }) {
  const html = useMemo(() => highlightLines(text, lang)[0] ?? "", [text, lang]);
  return <span className="hljs" dangerouslySetInnerHTML={{ __html: html }} />;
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
const ROW_PX = 20;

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
      <span className="code-t" dangerouslySetInnerHTML={{ __html: line }} />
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
