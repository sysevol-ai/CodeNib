import { useMemo, type ReactNode } from "react";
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
const CHUNKED_FROM = 400;
const CHUNK = 200;

export function CodeLines({
  text,
  start,
  from,
  to,
  highlight = [],
  className,
  file,
  gutter,
  rowClass,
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
}) {
  const lines = useMemo(() => highlightLines(text, file), [text, file]);
  const first = from ?? start;
  const last = to ?? start + lines.length - 1;
  const shown = lines.slice(first - start, last - start + 1);
  const marked = useMemo(() => new Set(highlight), [highlight]);
  const row = (line: string, i: number) => {
    const n = first + i;
    return (
      <span key={n} data-n={n} className={cn("code-row", marked.has(n) && "is-hl", rowClass?.(n))}>
        {gutter && gutter(n)}
        <span className="code-n" aria-hidden="true">
          {n}
        </span>
        <span className="code-t" dangerouslySetInnerHTML={{ __html: line }} />
      </span>
    );
  };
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
          <span key={c} className="code-chunk" style={{ containIntrinsicBlockSize: `auto ${rows.length * 20}px` }}>
            {rows.map((line, i) => row(line, c * CHUNK + i))}
          </span>
        ))}
      </code>
    </pre>
  );
}
