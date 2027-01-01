import { useEffect, useMemo, useRef } from "react";
import { X } from "lucide-react";
import { highlightLines } from "@/lib/highlight";
import { CodeLine, Coloured } from "../CodeLines";
import { fmt, time, us, type Selection, type Experiment } from "./model";

function Assembly({ s }: { s: Selection }) {
  const { e, b, c } = s;
  const sys = e.evidence;
  if (!sys)
    return (
      <>
        {[b, c].map((v, j) => (
          <p key={j}>
            {v.label}
            <br />
            <code>{v.sass || "No binary digest recorded."}</code>
          </p>
        ))}
        <p>Only binary digests are available. No disassembly was recorded.</p>
      </>
    );
  const groups = [b, c].map((v) => {
    const rows = new Map<number, string[]>();
    for (const { kernel } of v.launches)
      sys.sass[kernel]?.forEach((op, j) => {
        const line = sys.sass_lines[kernel][j] || 0;
        if (!rows.has(line)) rows.set(line, []);
        rows.get(line)!.push(op);
      });
    return rows;
  });
  const lines = [...new Set(groups.flatMap((g) => [...g.keys()]))].sort((a, b) => a - b);
  return (
    <div data-ref={sys.source + " · $.sass_lines and $.sass · all instructions grouped by source line"}>
      <p>
        {sys.compiler} · {b.label} → {c.label} · all launches
      </p>
      {lines.map((line) => {
        const [a, z] = groups.map((g) => g.get(line) || []);
        return (
          <details key={line}>
            <summary>
              {line ? "L" + line : "Unmapped"} · {a.length} → {z.length} <code>{sys.lines[line - 1]?.trim()}</code>
            </summary>
            {[a, z].map((rows, j) => (
              <div key={j}>
                <h3>{j ? c.label : b.label}</h3>
                <pre>{rows.join("\n")}</pre>
              </div>
            ))}
          </details>
        );
      })}
    </div>
  );
}

function Roofline({ s }: { s: Selection }) {
  const sys = s.e.evidence,
    roof = s.e.chip.dram;
  if (!sys || !roof) return null;
  const peak = sys.spec?.fp32_tflops;
  const rows = [s.base, s.cand].map((id) => {
    const v = s.variants[id];
    const ops = v.launches.reduce((n, l) => n + sys.work[l.kernel][2], 0) * s.point.n ** 2;
    return { label: v.label, ai: ops / v.bytes[s.i], rate: ops / s.value(id) / 1e6 };
  });
  const x = (v: number) => Math.min(392, Math.max(8, 8 + 96 * (Math.log10(v) + 2))),
    y = (v: number) => Math.max(8, Math.min(214, 214 - 41 * (Math.log10(v) + 3)));
  return (
    <div data-ref={sys.source + " · $.work.*[2] × side² ÷ logical bytes or median time · $.spec and $.chip.dram rated"}>
      <p>Static FP32 operations ÷ logical bytes and median time. Dashed limits are rated. Per-level traffic and measured ceilings are unavailable.</p>
      <p>TFLOP/s</p>
      <svg viewBox="0 0 400 224" width="100%">
        <path d="M8 8 V214 H392" stroke="var(--muted-ink)" fill="none" />
        <polyline
          points={[[0.01, roof / 1e14], ...(peak ? [[(peak * 1e12) / roof, peak]] : []), [100, peak ?? roof / 1e10]]
            .map(([a, b]) => x(a) + "," + y(b))
            .join(" ")}
          strokeDasharray="5 4"
          stroke="var(--muted-ink)"
          fill="none"
        />
        {rows.map((r, j) => (
          <circle key={j} cx={x(r.ai)} cy={y(r.rate)} r={j ? 4 : 7} fill="none" stroke={j ? "var(--nib)" : "var(--ink)"} strokeWidth="2" />
        ))}
      </svg>
      <p>
        0.01 – 100 FLOP/B · log axes · rated {roof / 1e12} TB/s {peak && " · " + peak + " TFLOP/s"}
      </p>
      {rows.map((r, j) => (
        <p key={j}>
          {r.label} · {fmt(r.ai)} FLOP/B · {fmt(r.rate)} TFLOP/s
        </p>
      ))}
    </div>
  );
}

export function Details({
  kind,
  s,
  runs,
  change,
  close,
  onLine,
  onDraft,
}: {
  kind: string;
  s: Selection;
  runs: Experiment[];
  change: (e: Experiment) => void;
  close: () => void;
  onLine?: (e: Experiment, file: string, n: number) => void;
  onDraft?: (text: string) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const { e, i, samples, variants, field } = s;
  const lines = kind === "Source" ? e.evidence?.lines : undefined;
  const coloured = useMemo(() => (lines ? highlightLines(lines.join("\n"), e.file) : []), [lines, e.file]);
  useEffect(() => {
    const node = dialog.current!;
    node.showModal();
    return () => node.close();
  }, []);
  function download() {
    const url = URL.createObjectURL(new Blob([JSON.stringify(e, null, 2)], { type: "application/json" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = "experiment.json";
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  return (
    <dialog
      className="ade-drawer"
      ref={dialog}
      aria-label={kind}
      onCancel={close}
      onClick={(ev) => {
        if (ev.target === dialog.current && ev.clientX < dialog.current.getBoundingClientRect().left) close();
      }}
    >
      <button aria-label="Close" onClick={close}>
        <X />
      </button>
      <h2>{kind}</h2>
      {kind === "Runs" && (
        <>
          {runs.map((r) => (
            <button className="ade-record" aria-pressed={r === e} key={r.at + r.source} onClick={() => change(r)}>
              {time(r)} · {r.source}
            </button>
          ))}
          <p>
            {e.chip.name} · {e.measured} · {e.runs} runs per point
          </p>
          <table data-ref={s.timingRef(i)}>
            <thead>
              <tr>
                <th>{s.point.n}² · µs</th>
                <th>Min</th>
                <th>Median</th>
                <th>Max</th>
              </tr>
            </thead>
            <tbody>
              {s.chain.map((k) => (
                <tr key={k}>
                  <td>{variants[k].label}</td>
                  {[1, 0, 2].map((j) => (
                    <td key={j}>{us(samples[k][i][j])}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
          <p>{e.notes?.join(" · ")}</p>
          <p>Launch plan {s.target.recorded ? "saved by runner" : "derived from runner source"}. Logical bytes and occupancy are estimates.</p>
          <button onClick={download}>Save experiment.json</button>
          {onDraft && (
            <button
              onClick={() =>
                onDraft(
                  [
                    e.source,
                    e.file,
                    s.target.name,
                    s.mode.label,
                    s.point.n + "²",
                    s.answer,
                    s.reason,
                    ...(e.notes || []),
                    "Check the evidence and suggest a minimal next experiment.",
                  ]
                    .filter(Boolean)
                    .join("\n"),
                )
              }
            >
              Draft next experiment
            </button>
          )}
        </>
      )}
      {kind === "SASS" && <Assembly s={s} />}
      {kind === "Roofline" && <Roofline s={s} />}
      {kind === "Source" && (
        <div className="ade-excerpt" data-ref={e.evidence?.source ? e.evidence.source + " · $.lines" : field("links")}>
          {!e.current && <p>Source differs from the saved run.</p>}
          {coloured.map((line, j) => (
            <button key={j} disabled={!onLine || !e.current} onClick={() => onLine?.(e, e.file, j + 1)}>
              <span>{j + 1}</span>
              <Coloured as="code" className="hljs" html={line} />
            </button>
          ))}
          {s.target.links?.map((l, j) => (
            <button key={j} disabled={!onLine || !e.current} onClick={() => onLine?.(e, e.files?.[l.side] || e.file, l.line)}>
              <span>{l.line}</span>
              <code>
                {l.side} · <CodeLine text={l.code} lang={e.files?.[l.side] || e.file} />
              </code>
            </button>
          ))}
          {!e.evidence && !s.target.links?.length && <p>No source lines recorded.</p>}
        </div>
      )}
    </dialog>
  );
}
