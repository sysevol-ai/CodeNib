import { useMemo, useState, type CSSProperties } from "react";
import { Braces } from "lucide-react";
import { endsOf, shapeOf } from "@/lib/output";

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** Past this many lines shown in full, a row for each would cost frames. */
const MANY = 2000;

/** What a command printed. Read for its shape first (a table, a list of
 *  fields, or text with its two ends kept); as printed on request. */
export function ToolOutput({ output, failed = false }: { output: string; failed?: boolean }) {
  const shaped = useMemo(() => shapeOf(output), [output]);
  const [raw, setRaw] = useState(false);
  const [all, setAll] = useState(false);
  if (!output.trim()) return <pre className="tp-output">It printed nothing.</pre>;
  if (shaped.kind === "text" || raw) {
    const lines = shaped.kind === "text" ? shaped.lines : output.replace(/\s+$/, "").split("\n");
    const ends = all || raw ? null : endsOf(lines);
    // The gutter is as wide as the last line's number, for both ends alike.
    const gutter = { "--to-n": `${String(lines.length).length}ch` } as CSSProperties;
    return (
      <div className="to" data-failed={failed ? "yes" : undefined} style={gutter}>
        {shaped.kind !== "text" && <Raw on onClick={() => setRaw(false)} />}
        {ends ? (
          <>
            <Lines lines={ends.head} start={1} />
            <button type="button" className="to-gap" onClick={() => setAll(true)}>
              Show all {lines.length} lines
              <span className="to-gap-n">{plural(ends.between, "line", "lines")} between</span>
            </button>
            <Lines lines={ends.tail} start={lines.length - ends.tail.length + 1} />
          </>
        ) : lines.length > MANY ? (
          <pre className="tp-output">{lines.join("\n")}</pre>
        ) : (
          <Lines lines={lines} start={1} />
        )}
      </div>
    );
  }
  return (
    <div className="to">
      <Raw on={false} onClick={() => setRaw(true)} />
      {shaped.kind === "table" ? (
        <>
          <table className="to-table">
            <thead>
              <tr>
                {shaped.columns.map((c) => (
                  <th key={c}>{c}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {shaped.rows.map((row, i) => (
                <tr key={i}>
                  {row.map((v, j) => (
                    <td key={j}>{v}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
          {shaped.more > 0 && <p className="to-more">{plural(shaped.more, "more row", "more rows")}: see it as printed.</p>}
        </>
      ) : (
        <dl className="to-fields">
          {shaped.pairs.map(([k, v]) => (
            <div key={k}>
              <dt>{k}</dt>
              <dd>{v}</dd>
            </div>
          ))}
        </dl>
      )}
    </div>
  );
}

/** Printed lines, each with its number in the whole printout beside it. */
function Lines({ lines, start }: { lines: string[]; start: number }) {
  return (
    <ol className="tp-output to-lines" style={{ counterReset: `n ${start - 1}` }}>
      {lines.map((line, i) => (
        <li key={i}>{line || "\n"}</li>
      ))}
    </ol>
  );
}

function Raw({ on, onClick }: { on: boolean; onClick: () => void }) {
  return (
    <button type="button" className="to-raw" aria-pressed={on} onClick={onClick} title={on ? "Read it as a table" : "See it as it was printed"}>
      <Braces aria-hidden="true" />
      As printed
    </button>
  );
}
