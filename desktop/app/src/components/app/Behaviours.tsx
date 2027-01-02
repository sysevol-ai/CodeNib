import { ChevronRight, FlaskConical, LoaderCircle, Undo2 } from "lucide-react";
import { type ReactNode, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { message } from "@/lib/backend";
import { LineField, type FieldFile, type FieldStep } from "@/lib/lineField";
import { useStore } from "@/lib/store";
import { Quoted } from "./markdown";
import type { Hunk } from "./ReviewView";

interface Behaviour {
  now: string;
  before: string;
  kind: "new" | "changed" | "fixed" | "removed" | "inside";
  asked: boolean;
  try: string;
  hunks: string[];
  lines: number;
  tested: boolean;
}

interface Told {
  state: "none" | "reading" | "ready" | "failed";
  error?: string;
  field: { files: (FieldFile & { marks: [number, number, string][] })[]; steps: FieldStep[] };
  behaviours?: Behaviour[];
  /** Changed lines there was no room to give the agent. */
  unread?: number;
  /** Parts of the change no behaviour names. */
  missed?: string[];
}

const KIND = { new: "New", changed: "Changed", fixed: "Fixed", removed: "Removed", inside: "Inside" };
const DRAW_MS = 1400;

/**
 * A change by what the program does now that it did not: each behaviour with
 * the code that makes it so, those nobody asked for marked. Above them the
 * changed files, where the lines of the one pointed at light up.
 */
export function Behaviours({
  repo,
  base,
  agent,
  hunks,
  settled,
  busy,
  draw,
  onLeaveOut,
  onFiles,
}: {
  repo: string;
  /** The task's path in the API. */
  base: string;
  agent: string;
  hunks: Hunk[];
  settled: boolean;
  busy: boolean;
  draw: (hunk: Hunk, label: string) => ReactNode;
  onLeaveOut: (ids: string[]) => void;
  onFiles: () => void;
}) {
  const { call } = useStore();
  const [told, setTold] = useState<Told | null>(null);
  const [error, setError] = useState("");
  const [at, setAt] = useState<number | null>(null);
  const [open, setOpen] = useState<ReadonlySet<number>>(new Set());
  const [turn, setTurn] = useState(0);
  const path = `${base}/behaviours`;
  // Another change is another answer.
  const change = hunks.map((h) => h.id).join(" ");

  useEffect(() => {
    let live = true;
    let timer = 0;
    const look = async (method: "GET" | "POST") => {
      try {
        const got = await call<Told>(repo, method, path);
        if (!live) return;
        setTold(got);
        setError("");
        if (got.state === "reading") timer = window.setTimeout(() => void look("GET"), 1200);
      } catch (e) {
        if (live) setError(message(e));
      }
    };
    // While the agent still works there is nothing to tell yet.
    void look(settled ? "POST" : "GET");
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
  }, [call, repo, path, settled, change, turn]);

  const list = told?.behaviours ?? [];
  const lit = at === null ? null : (list[at]?.hunks ?? null);
  const by = useMemo(() => new Map(hunks.map((h) => [h.id, h])), [hunks]);
  const codeOf = (b: Behaviour) => b.hunks.map((id) => by.get(id)).filter((h): h is Hunk => !!h);
  const isLeftOut = (b: Behaviour) => codeOf(b).length > 0 && codeOf(b).every((h) => h.state === "rejected");
  const failed = error || (told?.state === "failed" ? told.error || "The agent gave no answer" : "");
  const besides = list.filter((b) => !b.asked && !isLeftOut(b)).length;
  const parts = told?.missed?.length ?? 0;
  const flip = (n: number) =>
    setOpen((now) => {
      const next = new Set(now);
      if (!next.delete(n)) next.add(n);
      return next;
    });

  return (
    <div className="bh">
      {told && told.field.files.length > 0 && (
        <>
          <ChangeField field={told.field} lit={lit} />
          <p className="bh-legend">
            {told.field.files.length === 1 ? "The changed file" : `The ${told.field.files.length} changed files`}, each line a stroke.{" "}
            <span className="rp-legend-new">Bright</span> is what this change wrote; point at a behaviour below to see its lines alone.
          </p>
        </>
      )}
      {failed ? (
        <p className="bh-state">
          <span>{failed}</span>
          <Button variant="outline" size="sm" onClick={() => setTurn((n) => n + 1)}>
            Try again
          </Button>
        </p>
      ) : !settled && told?.state === "none" ? (
        <p className="bh-state">{agent} is still working. What the change does is told when it is done.</p>
      ) : told?.state !== "ready" ? (
        <p className="bh-state" role="status">
          <LoaderCircle className="bh-turning" aria-hidden="true" />
          {agent} is reading the change…
        </p>
      ) : (
        <>
          <p className="bh-sum">
            {list.length === 1 ? "1 thing is different." : `${list.length} things are different.`}{" "}
            {besides > 0 && <strong>{besides === 1 ? "1 of them you did not ask for." : `${besides} of them you did not ask for.`}</strong>}
          </p>
          <ol className="bh-list" onMouseLeave={() => setAt(null)}>
            {list.map((b, n) => {
              const own = codeOf(b);
              const out = isLeftOut(b);
              const files = new Set(own.map((h) => h.path)).size;
              const shared = list.some((o) => o !== b && o.hunks.some((id) => b.hunks.includes(id)));
              const undecided = own.filter((h) => h.state === "open");
              const shown = open.has(n);
              return (
                <li key={b.now} className="bh-one" data-kind={b.kind} data-at={at === n || undefined} data-out={out || undefined} onMouseEnter={() => setAt(n)}>
                  <button type="button" className="bh-head" aria-expanded={shown} onClick={() => flip(n)} onFocus={() => setAt(n)}>
                    <span className="bh-kind">{KIND[b.kind]}</span>
                    <span className="bh-words">
                      <span className="bh-now"><Quoted text={b.now} /></span>
                      {b.before && <span className="bh-before"><Quoted text={b.before} /></span>}
                      <span className="bh-meta">
                        {out ? <span>Left out</span> : !b.asked && <span className="bh-besides">Not asked for</span>}
                        <span>
                          {files} {files === 1 ? "file" : "files"}, {b.lines} {b.lines === 1 ? "line" : "lines"}
                        </span>
                        {b.tested && (
                          <span className="bh-tested" title="A test changed with it">
                            <FlaskConical aria-hidden="true" />
                            with a test
                          </span>
                        )}
                      </span>
                    </span>
                    <ChevronRight className="bh-more" aria-hidden="true" />
                  </button>
                  {shown && (
                    <div className="bh-code">
                      {b.try && (
                        <p className="bh-try">
                          <strong>See it:</strong> <Quoted text={b.try} />
                        </p>
                      )}
                      {settled && undecided.length > 0 && b.kind !== "inside" && (
                        <Button
                          variant="outline"
                          size="sm"
                          disabled={busy || shared}
                          title={shared ? "Its code is part of another behaviour too; discard single hunks below" : "Discard the code that does this, and keep the rest"}
                          onClick={() => onLeaveOut(undecided.map((h) => h.id))}
                        >
                          <Undo2 />
                          Leave this out
                        </Button>
                      )}
                      {[...new Set(own.map((h) => h.path))].map((path) => (
                        <div key={path} className="hunk rv-file">
                          <div className="hunk-head">
                            <span className="mono hunk-file">{path}</span>
                          </div>
                          {own.map((h, i) => h.path === path && draw(h, `Part ${i + 1} of ${own.length}: ${path}`))}
                        </div>
                      ))}
                    </div>
                  )}
                </li>
              );
            })}
          </ol>
          <p className="bh-foot">
            Told by {agent} from the code itself; the code has the last word.
            {(parts > 0 || !!told.unread) && (
              <>
                {" "}
                <strong>
                  Not covered:{" "}
                  {[
                    parts > 0 && `${parts} ${parts === 1 ? "part" : "parts"} of the change`,
                    !!told.unread && `${told.unread.toLocaleString()} lines too many to read`,
                  ]
                    .filter(Boolean)
                    .join(" and ")}
                  .
                </strong>{" "}
                <button type="button" className="sb-link" onClick={onFiles}>
                  See the files
                </button>
              </>
            )}
          </p>
        </>
      )}
    </div>
  );
}

/** The changed files, each line a stroke: what was written lights up, and of
 *  that only the lines pointed at. */
function ChangeField({ field, lit }: { field: Told["field"]; lit: string[] | null }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  // Asked about again while it is read, the change is the same: drawn once.
  const key = JSON.stringify(field.files.map((f) => [f.path, f.before.length, f.marks]));
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const lines = useMemo(() => Object.assign(new LineField(field.files, field.steps), { widest: field.files.length <= 3 ? 260 : 110 }), [key]);
  const began = useRef(0);
  // As tall as its longest file needs, two characters a line and one line a row.
  const tall = Math.min(172, 24 + 4 * Math.max(8, ...field.files.map((f) => f.before.length / 2 + f.marks.reduce((n, [a, b]) => n + b - a + 1, 0))));
  const [over, setOver] = useState<{ path: string; x: number } | null>(null);
  const of = useCallback((file: number, line: number) => field.files[file].marks.find(([a, b]) => a <= line && line <= b)?.[2], [field]);

  useLayoutEffect(() => {
    const el = canvas.current;
    if (!el) return;
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    began.current ||= still ? -Infinity : performance.now();
    lines.light(lit && ((file, line) => lit.includes(of(file, line) ?? "")));
    let frame = 0;
    const paint = (time: number) => {
      const progress = Math.min(1, (time - began.current) / DRAW_MS);
      lines.frame(el.getContext("2d")!, 0, progress, null);
      if (progress < 1) frame = requestAnimationFrame(paint);
    };
    const fit = () => {
      const dpr = window.devicePixelRatio || 1;
      const { width, height } = el.getBoundingClientRect();
      el.width = Math.round(width * dpr);
      el.height = Math.round(height * dpr);
      lines.layout(width, height, dpr);
      cancelAnimationFrame(frame);
      paint(performance.now());
    };
    const sizes = new ResizeObserver(fit);
    sizes.observe(el);
    fit();
    return () => {
      cancelAnimationFrame(frame);
      sizes.disconnect();
    };
  }, [lines, lit, of]);

  return (
    <div
      className="bh-field"
      style={{ height: tall }}
      onPointerMove={(e) => {
        const own = e.currentTarget.getBoundingClientRect();
        const spot = lines.spot(e.clientX - own.left, e.clientY - own.top, 0);
        setOver(spot && { path: field.files[spot.file].path, x: Math.min(e.clientX - own.left, own.width - 260) });
      }}
      onPointerLeave={() => setOver(null)}
    >
      <canvas ref={canvas} role="img" aria-label={`The ${field.files.length} changed files, each line a stroke`} />
      <span className="bh-over mono" style={{ left: over?.x ?? 0 }}>
        {over?.path}
      </span>
    </div>
  );
}
