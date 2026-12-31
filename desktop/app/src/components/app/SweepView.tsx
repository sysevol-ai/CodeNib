import { Play } from "lucide-react";
import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";
import { message } from "@/lib/backend";
import { bytesOf, nsOf, nsPlain, rangeReadings, sideParts, sweepAgainst, sweepReadings, sweepSays, type Reading, type Sweep, type Sweeping, type SweepPoint, type SweptKernel } from "@/lib/dataPath";
import { repoPath, useStore } from "@/lib/store";
import { cn } from "@/lib/utils";

const TALL = 320;
const PAD = { left: 52, right: 16, top: 26, bottom: 34 };

/** A round number at or above the largest time, and four steps up to it. */
function scale(most: number): number[] {
  const unit = Math.pow(10, Math.floor(Math.log10(most)));
  const step = [0.1, 0.2, 0.25, 0.5, 1, 2].map((m) => m * unit).find((s) => s * 4 >= most) ?? unit * 2.5;
  return [0, 1, 2, 3, 4].map((n) => n * step);
}

/**
 * One kernel on one chip, over sizes: what an element costs as the data grows.
 * The version chosen is drawn in the app's colour with the reach of its runs
 * behind it, the others in grey, and a plain copy dashed. The sizes over which
 * an element comes to cost more are marked, because that is what the sweep is
 * run to find.
 */
function Chart({
  versions,
  chosen,
  picked,
  onPick,
  sizes: reach,
}: {
  versions: Sweep[];
  chosen: Sweep;
  /** The first and last point of the range picked, by their place in the chosen version. */
  picked?: [number, number] | null;
  onPick?: (range: [number, number] | null) => void;
  /** A sweep still running: the data of every size it will come to. */
  sizes?: number[];
}) {
  const box = useRef<HTMLDivElement>(null);
  const [wide, setWide] = useState(640);
  const [over, setOver] = useState<number | null>(null);
  // A drag under way, from the point it began at to the one under the pointer.
  const [drag, setDrag] = useState<[number, number] | null>(null);
  // Where a range picked with the keys began.
  const anchor = useRef(0);
  const clip = useId();
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    const fit = () => setWide(Math.max(320, el.clientWidth));
    const sizes = new ResizeObserver(fit);
    sizes.observe(el);
    fit();
    return () => sizes.disconnect();
  }, []);

  const drawn = useMemo(() => {
    const all = versions.flatMap((v) => v.points);
    const ends = [...all.map((p) => p.bytes), ...(reach ?? [])];
    const low = Math.log2(Math.min(...ends));
    const high = Math.log2(Math.max(...ends));
    // The scale is for the sizes past the start: there the lines lie close, and
    // the few smallest sizes, dear for another reason, may leave the top.
    const from = Math.max(...versions.map((v) => v.found.start?.bytes ?? 0));
    const ticks = scale(Math.max(1e-3, ...all.filter((p) => p.bytes >= from).flatMap((p) => [p.ns.worst, p.copy_ns?.best ?? 0])));
    const x = (bytes: number) => PAD.left + ((Math.log2(bytes) - low) / Math.max(1e-9, high - low)) * (wide - PAD.left - PAD.right);
    const y = (ns: number) => TALL - PAD.bottom - (ns / ticks[4]) * (TALL - PAD.top - PAD.bottom);
    const line = (points: [number, number][]) => points.map(([px, py], n) => `${n ? "L" : "M"}${px.toFixed(1)} ${py.toFixed(1)}`).join(" ");
    // A label every eighth of the data's reach, at most: whole powers of two.
    const every = Math.max(1, Math.ceil((high - low) / Math.max(2, Math.floor((wide - PAD.left - PAD.right) / 84))));
    const sizes: number[] = [];
    for (let power = Math.ceil(low); power <= high + 1e-9; power += every) sizes.push(2 ** power);
    return { x, y, line, ticks, sizes };
  }, [versions, wide, reach]);

  const { x, y, line, ticks, sizes } = drawn;
  const nearest = (clientX: number, el: HTMLElement) => {
    const left = clientX - el.getBoundingClientRect().left;
    let near = 0;
    chosen.points.forEach((p, n) => {
      if (Math.abs(x(p.bytes) - left) < Math.abs(x(chosen.points[near].bytes) - left)) near = n;
    });
    return near;
  };
  const range = drag ?? picked ?? null;
  const span = range && chosen.points.length ? ([Math.min(...range), Math.max(...range)] as [number, number]) : null;
  const step = chosen.found.step;
  const at = over === null ? null : chosen.points[over];
  const copied = chosen.points.filter((p) => p.copy_ns);
  return (
    <div
      className="sw-chart"
      ref={box}
      data-picks={onPick ? "yes" : undefined}
      tabIndex={onPick ? 0 : undefined}
      onKeyDown={(e) => {
        if (!onPick || !chosen.points.length) return;
        if (e.key === "Escape" && picked) return onPick(null);
        const by = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
        if (!by) return;
        e.preventDefault();
        const was = over ?? (by > 0 ? -1 : chosen.points.length);
        const next = Math.max(0, Math.min(chosen.points.length - 1, was + by));
        // With Shift the range grows from where the keys set out.
        if (!e.shiftKey) anchor.current = next;
        else onPick(anchor.current === next ? null : [Math.min(anchor.current, next), Math.max(anchor.current, next)]);
        setOver(next);
      }}
      onBlur={() => setOver(null)}
      onPointerDown={(e) => {
        if (!onPick || e.button || !chosen.points.length || (e.target as HTMLElement).closest(".sw-legend")) return;
        e.currentTarget.setPointerCapture(e.pointerId);
        const at = nearest(e.clientX, e.currentTarget);
        anchor.current = at;
        setDrag([at, at]);
      }}
      onPointerMove={(e) => {
        if (!chosen.points.length) return;
        const near = nearest(e.clientX, e.currentTarget);
        setOver(near);
        if (drag) setDrag([drag[0], near]);
      }}
      onPointerUp={() => {
        if (!drag) return;
        // A press without a drag lets go of the range.
        onPick?.(drag[0] === drag[1] ? null : [Math.min(...drag), Math.max(...drag)]);
        setDrag(null);
      }}
      onPointerCancel={() => setDrag(null)}
      onPointerLeave={() => setOver(null)}
    >
      <svg width={wide} height={TALL} role="img" aria-label={`${chosen.kernel} on ${chosen.chip}: the time for one ${chosen.element} against the data it works on`}>
        {ticks.map((t) => (
          <g key={t}>
            <line className="sw-grid" x1={PAD.left} x2={wide - PAD.right} y1={y(t)} y2={y(t)} />
            <text className="sw-tick" x={PAD.left - 8} y={y(t) + 4} textAnchor="end">
              {t ? Number(t.toPrecision(3)) : "0"}
            </text>
          </g>
        ))}
        <text className="sw-tick" x={PAD.left - 44} y={14}>
          ns for one {chosen.element}
        </text>
        {sizes.map((s) => (
          <g key={s}>
            <line className="sw-grid" x1={x(s)} x2={x(s)} y1={PAD.top} y2={TALL - PAD.bottom} />
            <text className="sw-tick" x={x(s)} y={TALL - 12} textAnchor="middle">
              {bytesOf(s)}
            </text>
          </g>
        ))}
        <line className="sw-axis" x1={PAD.left} x2={wide - PAD.right} y1={TALL - PAD.bottom} y2={TALL - PAD.bottom} />
        {step && (
          <g>
            <rect className="sw-step" x={x(step.from)} width={Math.max(1, x(step.to) - x(step.from))} y={PAD.top} height={TALL - PAD.top - PAD.bottom} />
            <text className="sw-step-words" x={(x(step.from) + x(step.to)) / 2} y={PAD.top - 8} textAnchor="middle">
              costs {step.times.toFixed(1)}× more past here
            </text>
          </g>
        )}
        {span && (
          <rect
            className="sw-picked"
            x={x(chosen.points[span[0]].bytes)}
            width={Math.max(2, x(chosen.points[span[1]].bytes) - x(chosen.points[span[0]].bytes))}
            y={PAD.top}
            height={TALL - PAD.top - PAD.bottom}
          />
        )}
        {reach?.map((bytes) => <line key={bytes} className="sw-ahead" x1={x(bytes)} x2={x(bytes)} y1={TALL - PAD.bottom - 5} y2={TALL - PAD.bottom} />)}
        <clipPath id={clip}>
          <rect x={PAD.left} y={PAD.top - 2} width={wide - PAD.left - PAD.right + 6} height={TALL - PAD.top - PAD.bottom + 4} />
        </clipPath>
        <g clipPath={`url(#${clip})`}>
        {copied.length > 1 && <path className="sw-copy" d={line(copied.map((p) => [x(p.bytes), y(p.copy_ns!.best)]))} />}
        {versions
          .filter((v) => v !== chosen)
          .map((v) => (
            <path key={v.name} className="sw-other" d={line(v.points.map((p) => [x(p.bytes), y(p.ns.best)]))} />
          ))}
        {/* How far the runs of each size lie apart, behind the best of them. */}
        {chosen.points.length > 1 && <path className="sw-reach" d={`${line(chosen.points.map((p) => [x(p.bytes), y(p.ns.worst)]))} ${line([...chosen.points].reverse().map((p) => [x(p.bytes), y(p.ns.best)])).replace("M", "L")} Z`} />}
        {chosen.points.length > 1 && <path className="sw-line" d={line(chosen.points.map((p) => [x(p.bytes), y(p.ns.best)]))} />}
        {/* Every size measured is a mark on the line: the line between is drawn, not measured. */}
        {chosen.points.map((p) => (
          <circle key={p.bytes} className={reach ? "sw-dot sw-came" : "sw-mark"} cx={x(p.bytes)} cy={y(p.ns.best)} r={reach ? 3 : 2} />
        ))}
        </g>
        {at && (
          <g>
            <line className="sw-cross" x1={x(at.bytes)} x2={x(at.bytes)} y1={PAD.top} y2={TALL - PAD.bottom} />
            {at.ns.best <= ticks[4] && (
              <>
                <line className="sw-cross" x1={PAD.left} x2={wide - PAD.right} y1={y(at.ns.best)} y2={y(at.ns.best)} />
                <circle className="sw-dot" cx={x(at.bytes)} cy={y(at.ns.best)} r={4} />
                {/* Read off both axes, as on a scope. */}
                <rect className="sw-read" x={0} y={y(at.ns.best) - 10} width={PAD.left - 4} height={20} rx={3} />
                <text className="sw-read-words" x={PAD.left - 8} y={y(at.ns.best) + 4} textAnchor="end">
                  {at.ns.best.toFixed(3)}
                </text>
              </>
            )}
          </g>
        )}
      </svg>
      {at && !drag && (
        <div className="sw-tip" style={{ left: x(at.bytes) }} data-left={x(at.bytes) > wide / 2 || undefined}>
          <strong>
            {bytesOf(at.bytes)}
            {at.side ? ` · ${at.side}×${at.side}` : ""}
          </strong>
          <span>
            {chosen.name}: {nsOf(at.ns.best)} <span className="dp-quiet">to {nsOf(at.ns.worst)}</span>
          </span>
          {versions
            .filter((v) => v !== chosen)
            .map((v) => {
              const same = v.points.find((p) => p.bytes === at.bytes);
              return same ? (
                <span key={v.name}>
                  {v.name}: {nsOf(same.ns.best)}
                </span>
              ) : null;
            })}
          {at.copy_ns && <span>plain copy: {nsOf(at.copy_ns.best)}</span>}
        </div>
      )}
      <p className="sw-legend">
        <span className="sw-key sw-key-line" />
        {chosen.name}
        {versions
          .filter((v) => v !== chosen)
          .map((v) => (
            <span key={v.name}>
              <span className="sw-key sw-key-other" />
              {v.name}
            </span>
          ))}
        {copied.length > 1 && (
          <span>
            <span className="sw-key sw-key-copy" />
            plain copy
          </span>
        )}
        <span className="dp-quiet">
          best of {chosen.runs ?? "the"} runs; the band reaches to the worst{onPick && !reach ? "; drag across sizes to read them alone" : ""}
        </span>
      </p>
    </div>
  );
}

/** Run the size sweep on one of the project's kernels, on this machine. */
function Run({ repo, known, onDone, onLive }: { repo: string; known: Sweep[]; onDone: () => void; onLive: (live: Sweeping | null) => void }) {
  const { data, call } = useStore();
  const base = repoPath(data[repo], "/datapaths");
  const [kernels, setKernels] = useState<string[] | null>(null);
  const [open, setOpen] = useState(false);
  const [file, setFile] = useState("");
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!base) return;
    void call<{ kernels: string[] }>(repo, "GET", `${base}/kernels`)
      .then((r) => setKernels(r.kernels))
      .catch(() => setKernels([]));
  }, [call, repo, base]);
  if (!kernels?.length || !base) return null;
  const chosen = file || kernels[0];
  // What it came from: the last version swept of a kernel in the same file's folder.
  const before = known[known.length - 1]?.name ?? "";
  const start = async () => {
    setBusy(true);
    try {
      const version = name.trim() || (known.length ? `version ${known.length + 1}` : "baseline");
      let stands = await call<Sweeping>(repo, "POST", `${base}/sweep`, { file: chosen, name: version, from: known.length ? before : "" });
      setOpen(false);
      setName("");
      // Each size is drawn as it is measured.
      while (stands.state === "running") {
        onLive(stands);
        await new Promise((r) => window.setTimeout(r, 300));
        stands = await call<Sweeping>(repo, "GET", `${base}/sweep`);
      }
      if (stands.state === "failed") toast.error(stands.error || "The sweep stopped");
      else toast.success(`Swept: ${stands.kept}`);
      onDone();
    } catch (e) {
      toast.error(message(e));
    } finally {
      onLive(null);
      setBusy(false);
    }
  };
  if (busy && !open) return <span className="sw-busy dp-quiet">Sweeping on this machine…</span>;
  if (!open)
    return (
      <button type="button" className="dp-add" onClick={() => setOpen(true)}>
        <Play aria-hidden="true" />
        Sweep a kernel
      </button>
    );
  return (
    <form
      className="sw-run"
      onSubmit={(e) => {
        e.preventDefault();
        void start();
      }}
    >
      <select aria-label="Kernel" value={chosen} onChange={(e) => setFile(e.target.value)} disabled={busy}>
        {kernels.map((k) => (
          <option key={k}>{k}</option>
        ))}
      </select>
      <input aria-label="What to call this version" placeholder={known.length ? "Name this version" : "baseline"} value={name} onChange={(e) => setName(e.target.value)} disabled={busy} />
      <button type="submit" className="dp-ask" disabled={busy}>
        {busy ? "Sweeping, about a minute…" : "Run on this Mac"}
      </button>
    </form>
  );
}

/** A sweep under way: each size as it comes, and how many are still to come.
 *  Nothing is said of what the times show until all of them are in. */
function Live({ live }: { live: Sweeping }) {
  const points = live.points ?? [];
  const sizes = live.sizes ?? [];
  const last = points[points.length - 1];
  const sweep = {
    kernel: live.file ?? "",
    chip: "this machine",
    name: live.name ?? "",
    element: "pixel",
    runs: null,
    points,
    found: { floor: { bytes: 0, ns: 0 }, spread: 0 },
  } as unknown as Sweep;
  return (
    <article className="sw-one sw-live" aria-live="polite">
      <h3>
        {live.name}
        <span className="dp-quiet">{live.file} · measuring now</span>
      </h3>
      <dl className="sw-readings">
        <div>
          <dd className="mono">
            {points.length}
            <span className="sw-unit">of {sizes.length || "…"}</span>
          </dd>
          <dt>sizes measured</dt>
        </div>
        {last && (
          <div>
            <dd className="mono">
              <Counted value={last.ns.best} digits={3} />
              <span className="sw-unit">ns</span>
            </dd>
            <dt>
              a pixel at {bytesOf(last.bytes)}
              {last.side ? `, ${last.side}×${last.side}` : ""}
            </dt>
          </div>
        )}
      </dl>
      <Chart versions={[sweep]} chosen={sweep} sizes={sizes.length ? sizes : undefined} />
    </article>
  );
}

function Readings({ readings }: { readings: Reading[] }) {
  return (
    <dl className="sw-readings">
      {readings.map((r) => (
        <div key={r.what} data-warn={r.warn ? "yes" : undefined}>
          <dd className="mono">
            <Counted value={r.value} digits={r.digits} />
            <span className="sw-unit">{r.unit}</span>
          </dd>
          <dt>{r.what}</dt>
        </div>
      ))}
    </dl>
  );
}

/** The sizes picked on the chart, one a row: what was measured at each. */
function Picked({ chosen, others, points, onClear }: { chosen: Sweep; others: Sweep[]; points: SweepPoint[]; onClear: () => void }) {
  return (
    <div className="sw-range">
      <p className="sw-range-head">
        <strong>
          {bytesOf(points[0].bytes)} to {bytesOf(points[points.length - 1].bytes)}
        </strong>
        <span className="dp-quiet">{points.length} sizes picked</span>
        <button type="button" className="sw-range-clear" onClick={onClear}>
          Whole sweep
        </button>
      </p>
      <table className="sw-table mono">
        <thead>
          <tr>
            <th>data</th>
            <th>picture</th>
            <th>{chosen.name}, ns</th>
            <th>to worst, ns</th>
            {others.map((o) => (
              <th key={o.name}>{o.name}, ns</th>
            ))}
            <th>plain copy, ns</th>
          </tr>
        </thead>
        <tbody>
          {points.map((p) => (
            <tr key={p.bytes}>
              <td>{bytesOf(p.bytes)}</td>
              <td>{p.side ? `${p.side}×${p.side}` : ""}</td>
              <td className="is-own">{nsPlain(p.ns.best)}</td>
              <td>{nsPlain(p.ns.worst)}</td>
              {others.map((o) => {
                const same = o.points.find((q) => q.bytes === p.bytes);
                return <td key={o.name}>{same ? nsPlain(same.ns.best) : ""}</td>;
              })}
              <td>{p.copy_ns ? nsPlain(p.copy_ns.best) : ""}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** A number that moves to its new value when the version changes, so the eye
 *  sees which readings changed and which stayed. */
function Counted({ value, digits }: { value: number; digits: number }) {
  const [shown, setShown] = useState(value);
  const from = useRef(value);
  useEffect(() => {
    const start = from.current;
    from.current = value;
    if (start === value || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return setShown(value);
    const began = performance.now();
    let frame = 0;
    const step = (now: number) => {
      const t = Math.min(1, (now - began) / 240);
      setShown(start + (value - start) * (1 - (1 - t) ** 3));
      if (t < 1) frame = requestAnimationFrame(step);
    };
    frame = requestAnimationFrame(step);
    return () => cancelAnimationFrame(frame);
  }, [value]);
  return <>{shown.toFixed(digits)}</>;
}

/**
 * The size sweep of each kernel: the one lens that needs nothing from the
 * chip's maker. What is drawn was measured on a machine; the sentences under
 * it say what the times show and no more.
 */
export function SweepView({ repo, sweeps, onRan }: { repo: string; sweeps: SweptKernel[]; onRan: () => void }) {
  const [picked, setPicked] = useState<Record<string, string>>({});
  const [ranges, setRanges] = useState<Record<string, [number, number] | null>>({});
  const [live, setLive] = useState<Sweeping | null>(null);
  const every = sweeps.flatMap((k) => k.chips.flatMap((c) => c.versions));
  return (
    <section className="sw" aria-label="Size sweeps">
      <header className="sw-head">
        <div>
          <h2>Over sizes</h2>
          <p className="dp-quiet">The same kernel on little data and on much: where the chip starts to hold it up, measured rather than read from the code.</p>
        </div>
        <Run repo={repo} known={every} onDone={onRan} onLive={setLive} />
      </header>
      {live && <Live live={live} />}
      {sweeps.map((k) =>
        k.chips.map((c) => {
          const key = `${k.kernel}\0${c.chip}`;
          const chosen = c.versions.find((v) => v.name === picked[key]) ?? c.versions[c.versions.length - 1];
          const facts = Object.entries(chosen.environment);
          const range = ranges[key] && ranges[key]![1] < chosen.points.length ? ranges[key]! : null;
          const inRange = range ? chosen.points.slice(range[0], range[1] + 1) : [];
          const others = c.versions.filter((v) => v !== chosen);
          return (
            <article key={key} className="sw-one" data-sweep={k.kernel}>
              <h3>
                {k.kernel}
                <span className="dp-quiet">
                  on {c.chip}
                  {chosen.file ? ` · ${chosen.file}` : ""}
                </span>
              </h3>
              <Readings readings={range ? rangeReadings(chosen, others, inRange[0].bytes, inRange[inRange.length - 1].bytes) : sweepReadings(chosen)} />
              <Chart versions={c.versions} chosen={chosen} picked={range} onPick={(r) => setRanges((was) => ({ ...was, [key]: r }))} />
              {range ? (
                <>
                  <Picked chosen={chosen} others={others} points={inRange} onClear={() => setRanges((was) => ({ ...was, [key]: null }))} />
                </>
              ) : (
                <>
                  <ul className="sw-says">
                    {sweepSays(chosen).map((line) => (
                      <li key={line}>{line}</li>
                    ))}
                  </ul>
                </>
              )}
              {c.versions.length > 1 && (
                <table className="sw-versions">
                  <thead>
                    <tr>
                      <th>version</th>
                      <th className="is-n">cheapest</th>
                      <th>from</th>
                      <th>below the step</th>
                      <th>past the step</th>
                      <th className="is-n">runs apart</th>
                    </tr>
                  </thead>
                  <tbody>
                    {c.versions.map((v) => {
                      const { against, small, large, all } = v.against;
                      const pick = () => setPicked((was) => ({ ...was, [key]: v.name }));
                      // The ratio always; coloured only when the runs can tell a difference.
                      const cell = (side: typeof small) => {
                        const said = sideParts(side);
                        if (!said) return <td />;
                        return (
                          <td className={cn(said.way === "same" && "is-same", said.way === "faster" && "is-faster", said.way === "slower" && "is-slower")}>
                            <span className="mono">{said.ratio}</span> {said.word}
                          </td>
                        );
                      };
                      return (
                        <tr
                          key={v.name}
                          className={cn("sw-version", v === chosen && "is-on")}
                          tabIndex={0}
                          aria-selected={v === chosen}
                          title={sweepAgainst(v) || "Where it started"}
                          onClick={pick}
                          onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && (e.preventDefault(), pick())}
                        >
                          <td className="sw-version-name">
                            {v.name}
                            {v.branch && <span className="dp-quiet"> on {v.branch}</span>}
                          </td>
                          <td className="is-n mono">{nsOf(v.found.floor.ns)}</td>
                          <td>{against || <span className="dp-quiet">where it started</span>}</td>
                          {against && all ? (
                            <>
                              {cell(all)}
                              {cell(all)}
                            </>
                          ) : (
                            <>
                              {cell(against ? small : undefined)}
                              {cell(against ? large : undefined)}
                            </>
                          )}
                          <td className="is-n mono">{Math.round(v.found.spread * 100)}%</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              )}
              <p className="sw-facts dp-quiet">
                {[chosen.measured && `Measured ${chosen.measured}`, ...facts.map(([k2, v]) => `${k2} ${v}`)].filter(Boolean).join(" · ")}
                {chosen.source && (
                  <>
                    {" · "}
                    <span className="mono">{chosen.source}</span>
                  </>
                )}
              </p>
            </article>
          );
        }),
      )}
    </section>
  );
}
