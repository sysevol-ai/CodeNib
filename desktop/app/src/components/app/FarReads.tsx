// What the functions a change edited read from far memory more than once, at
// the end of the conversation that made it: each names the line that had it
// before, so that one can keep it near instead. The source says so; what it
// costs, only a measurement can. Then what could not be followed, so that
// nobody takes silence for a function that stays near.

import { Check, CircleDashed, Repeat2 } from "lucide-react";
import { useState, type ReactElement } from "react";
import { firstAt, notFollowed, type Again, type DataPaths } from "@/lib/dataPath";
import { useLookup } from "@/lib/lookup";

/** `of` tells one state of the change from the next. */
export const useDataPaths = (repo: string, base: string | null, of: string | null | undefined) =>
  useLookup<DataPaths>(repo, base && `${base}/data-path`, of);

/** Rows shown before the rest is asked for. */
const SHOWN = 6;

export function FarReads({ paths, onOpen }: { paths: DataPaths | null; onOpen: (path: string, line?: number) => void }) {
  if (!paths) return null;
  const again = paths.functions.flatMap((f) => f.again.map((a): Again & { path: string; of: string[] } => ({ ...a, path: f.path, of: f.kernels })));
  // What the change brought in comes first, then what it took out.
  const rows = [...again.filter((a) => a.new), ...paths.gone, ...again.filter((a) => !a.new)];
  const memory = [...new Set(rows.map((r) => r.memory))].join(" or ");
  const lost = paths.functions.flatMap((f) => {
    const left = notFollowed(f);
    return left ? [{ ...left, name: f.name, path: f.path }] : [];
  });
  return (
    <>
      {rows.length > 0 && (
        <Listed title={`Read from ${memory} memory more than once`}>
          {rows.map((r) => {
            const gone = "way" in r;
            return (
              <button
                key={`${r.path}:${r.line}:${r.what}:${gone}`}
                type="button"
                className="tp-impact-row"
                data-new={(!gone && r.new) || undefined}
                onClick={() => onOpen(r.path, r.line)}
                title={gone ? r.name : r.kernels.length < r.of.length ? `In ${r.kernels.join(", ")}` : r.what}
              >
                {gone ? <Check aria-hidden="true" /> : <Repeat2 aria-hidden="true" />}
                <code className="tp-impact-code">{r.what}</code>
                <span className="tp-far-first">{gone ? (r.way === "out" ? "no longer read back" : "no longer read again") : firstAt(r, r.path)}</span>
                {!gone && r.new && <span className="tp-far-new">New</span>}
                <span className="tp-impact-at mono">
                  {!gone && <span className="tp-far-file">{r.path.split("/").pop()}</span>}
                  {gone ? r.name : `:${r.line}`}
                </span>
              </button>
            );
          })}
        </Listed>
      )}
      {lost.length > 0 && (
        <Listed title="Memory not fully followed">
          {lost.map((f) => (
            <button
              key={`${f.path}:${f.line}:${f.name}`}
              type="button"
              className="tp-impact-row"
              onClick={() => onOpen(f.path, f.line)}
              title={f.said || undefined}
            >
              <CircleDashed aria-hidden="true" />
              <code className="tp-impact-code">{f.name}</code>
              <span className="tp-far-first">{f.why}</span>
              <span className="tp-impact-at mono">
                <span className="tp-far-file">{f.path.split("/").pop()}</span>:{f.line}
              </span>
            </button>
          ))}
        </Listed>
      )}
    </>
  );
}

/** One list of them, its first rows until the rest is asked for. */
function Listed({ title, children }: { title: string; children: ReactElement[] }) {
  const [all, setAll] = useState(false);
  return (
    <section className="tp-impact tp-far" aria-label={title}>
      <h3>{title}</h3>
      <ul>
        {(all ? children : children.slice(0, SHOWN)).map((row) => (
          <li key={row.key}>{row}</li>
        ))}
      </ul>
      {children.length > SHOWN && !all && (
        <button type="button" className="tp-checks-again" onClick={() => setAll(true)}>
          Show {children.length - SHOWN} more
        </button>
      )}
    </section>
  );
}
