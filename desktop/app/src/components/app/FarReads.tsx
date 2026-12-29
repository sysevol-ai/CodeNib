// What the functions a change edited read from far memory more than once, at
// the end of the conversation that made it: each names the line that had it
// before, so that one can keep it near instead. The source says so; what it
// costs, only a measurement can.

import { Check, Repeat2 } from "lucide-react";
import { useState } from "react";
import { firstAt, type Again, type DataPaths } from "@/lib/dataPath";
import { useLookup } from "@/lib/lookup";

/** `of` tells one state of the change from the next. */
export const useDataPaths = (repo: string, base: string | null, of: string | null | undefined) =>
  useLookup<DataPaths>(repo, base && `${base}/data-path`, of);

/** Rows shown before the rest is asked for. */
const SHOWN = 6;

export function FarReads({ paths, onOpen }: { paths: DataPaths | null; onOpen: (path: string, line?: number) => void }) {
  const [all, setAll] = useState(false);
  if (!paths) return null;
  const again = paths.functions.flatMap((f) => f.again.map((a): Again & { path: string; of: string[] } => ({ ...a, path: f.path, of: f.kernels })));
  // What the change brought in comes first, then what it took out.
  const rows = [...again.filter((a) => a.new), ...paths.gone, ...again.filter((a) => !a.new)];
  if (!rows.length) return null;
  const memory = [...new Set(rows.map((r) => r.memory))].join(" or ");
  const unread = paths.functions.reduce((n, f) => n + f.unread.length, 0);
  return (
    <section className="tp-impact tp-far" aria-label={`Read from ${memory} memory more than once`}>
      <h3>Read from {memory} memory more than once</h3>
      <ul>
        {(all ? rows : rows.slice(0, SHOWN)).map((r) => {
          const gone = "way" in r;
          return (
            <li key={`${r.path}:${r.line}:${r.what}:${gone}`}>
              <button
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
            </li>
          );
        })}
      </ul>
      {rows.length > SHOWN && !all && (
        <button type="button" className="tp-checks-again" onClick={() => setAll(true)}>
          Show {rows.length - SHOWN} more
        </button>
      )}
      {unread > 0 && <p className="tp-far-unread">{unread === 1 ? "1 line" : `${unread} lines`} could not be followed to the end</p>}
      {!paths.whole && <p className="tp-far-unread">More kernels may run this code than were read</p>}
    </section>
  );
}
