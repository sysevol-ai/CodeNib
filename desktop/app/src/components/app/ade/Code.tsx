import { memo, useMemo, useState, type KeyboardEvent } from "react";
import { highlightLines } from "@/lib/highlight";
import { Coloured } from "../CodeLines";
import { ExperimentFigure } from "./ExperimentLayout";
import { fmt, type Reading, type Selection } from "./model";

type Row = { a?: number; b?: number; text: string; kind: "same" | "del" | "add" };

/** Lines of two small files, matched by their longest common run. */
function lines(a: string[], b: string[]): Row[] {
  const n = a.length,
    m = b.length;
  const run = Array.from({ length: n + 1 }, () => new Int32Array(m + 1));
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) run[i][j] = a[i] === b[j] ? run[i + 1][j + 1] + 1 : Math.max(run[i + 1][j], run[i][j + 1]);
  const rows: Row[] = [];
  let i = 0,
    j = 0;
  while (i < n || j < m) {
    if (i < n && j < m && a[i] === b[j]) rows.push({ a: ++i, b: ++j, text: a[i - 1], kind: "same" });
    else if (i < n && (j === m || run[i + 1][j] >= run[i][j + 1])) rows.push({ a: ++i, text: a[i - 1], kind: "del" });
    else rows.push({ b: ++j, text: b[j - 1], kind: "add" });
  }
  return rows;
}

/** Where a line reads or writes, told only from names in the file:
 * arrays declared __shared__ and the kernel's pointer parameters. */
function places(text: string) {
  const shared = [...text.matchAll(/__shared__\s+[\w\s]+?\s(\w+)\s*\[/g)].map((m) => m[1]);
  const global = [
    ...text.matchAll(/\b(?:float\d?|double\d?|half\d?|__half\d?|__nv_bfloat16\d?|int\d?|unsigned|char|short|long|u?int\d+_t|bool|void)\s*\*\s*(?:__restrict__\s+)?(\w+)/g),
  ].map((m) => m[1]);
  return (line: string) => {
    const words = new Set(line.match(/\w+/g) ?? []);
    const out: string[] = [];
    if (line.includes("__shared__") || shared.some((w) => words.has(w))) out.push("shared");
    if (!/^\s*(extern|__device__|__global__)/.test(line) && global.some((w) => words.has(w) && new RegExp("\\b" + w + "\\s*\\[").test(line)))
      out.push("global");
    return out;
  };
}

/** The level of the path each tag belongs to. */
const LEVEL: Record<string, string> = { shared: "conflicts", global: "dram" };

function texts(s: Selection) {
  const { e, base, cand } = s;
  const code = (e as { code?: Record<string, string> }).code;
  const from = e.files?.[base],
    to = e.files?.[cand];
  if (!code || !from || !to || code[from] == null || code[to] == null) return;
  return { from, to, rows: lines(code[from].split("\n"), code[to].split("\n")), tag: places(code[to] + "\n" + code[from]) };
}

/** Changed lines of the new version, by the level of the path they touch. */
export function touched(s: Selection) {
  const t = texts(s);
  const out: Record<string, number[]> = {};
  if (!t) return out;
  for (const r of t.rows)
    if (r.kind === "add") for (const name of t.tag(r.text)) (out[LEVEL[name]] ??= []).push(r.b!);
  return out;
}

const reading = (k: string, r: Reading) => {
  const [a, z] = typeof r === "number" ? [r, r] : r;
  const v = (x: number) => (k === "conflicts" ? (x >= 1e6 ? fmt(x / 1e6) + "M" : x >= 1e3 ? fmt(x / 1e3) + "k" : fmt(x)) : fmt(x));
  return v(a) + (a === z ? "" : "–" + v(z));
};
const NAMES: Record<string, string> = { dram: "HBM %", l2: "L2 %", sm: "SM %", occupancy: "occupancy %", conflicts: "bank conflicts" };

/** What the agent is handed with a note on a line: the line, the verdict
 * and the counters, and how to come back with a measured version. */
export function brief(s: Selection, file: string, line: number, text: string, note: string) {
  const { e, b, c, base, cand, target } = s;
  const counters = target.counters;
  const read = (k: string) =>
    counters?.values[k]
      ? Object.entries(counters.values[k])
          .filter(([n]) => NAMES[n])
          .map(([n, v]) => NAMES[n] + " " + reading(n, v))
          .join(", ")
      : "";
  const next = e.files?.[cand];
  return [
    note.trim(),
    "",
    "About " + file + ":" + line + " in " + c.label + ", measured on " + e.chip.name + " (" + e.source + "):",
    "    " + text.trim(),
    "Against " + b.label + ": " + s.answer + " " + s.reason,
    counters ? "ncu at " + counters.at + "²: " + b.label + ": " + read(base) + "; " + c.label + ": " + read(cand) + "." : "Not profiled.",
    "",
    next
      ? "If you change the kernel, write the new version as its own file beside " +
        next +
        ", say which level of the path (HBM, L2, shared memory, SM) it is meant to move, and measure it against " +
        next +
        ":\npython -m codenib.lens.cuda --root . " +
        next +
        " <new file> --profile"
      : "If you change the kernel, say which level of the path it is meant to move, and measure it before and after.",
  ].join("\n");
}

export const Code = memo(function Code({
  s,
  onDraft,
  lit,
  light,
}: {
  s: Selection;
  onDraft?: (text: string) => void;
  lit?: string;
  light?: (level: string) => void;
}) {
  const { e, b, c, base, cand, field } = s;
  const [asking, ask] = useState(-1),
    [note, write] = useState("");
  const files = e.files;
  // The whole file is coloured and not the line alone, so a comment over several lines keeps its colour.
  const code = (e as { code?: Record<string, string> }).code;
  const [was, is] = [code?.[files?.[base] ?? ""], code?.[files?.[cand] ?? ""]];
  const coloured = useMemo(
    () => [was, is].map((text, j) => (text == null ? [] : highlightLines(text, files?.[j ? cand : base]))),
    [was, is, files, base, cand],
  );
  if (!files || !code) return null;
  const from = files[base],
    to = files[cand];
  if (!from || !to) return null;
  if (code[from] == null || code[to] == null)
    return (
      <ExperimentFigure title="What changed in the code" subtitle={from + " → " + to}>
        <p className="ade-code-note">The files changed since this run, so the measured text is not shown.</p>
      </ExperimentFigure>
    );
  const rows = lines(code[from].split("\n"), code[to].split("\n"));
  const near = new Set<number>();
  rows.forEach((r, k) => {
    if (r.kind !== "same") for (let d = -2; d <= 2; d++) near.add(k + d);
  });
  const tag = places(code[to] + "\n" + code[from]);
  const adds = rows.filter((r) => r.kind === "add").length,
    dels = rows.filter((r) => r.kind === "del").length;
  const told = adds === 1 && dels === 1 ? "One line changed" : [dels && dels + " out", adds && adds + " in"].filter(Boolean).join(", ") || "Same text";
  const links = s.target.links ?? [];
  const shown: (Row | null)[] = [];
  rows.forEach((r, k) => {
    if (near.has(k)) shown.push(r);
    else if (shown.length && shown[shown.length - 1] !== null) shown.push(null);
  });
  if (shown[shown.length - 1] === null) shown.pop();
  return (
    <ExperimentFigure
      title={
        <span data-ref={e.source + " · $.files · text read from the project, matching the recorded sha256"}>
          {s.same ? told + " · the SASS did not" : told}
        </span>
      }
      subtitle={
        <span data-ref={field("links", "Where the kernel reaches the changed function")}>
          {[b.label + " → " + c.label, ...links.map((l) => s.target.name + " calls " + l.symbol + " at line " + l.call)].join(" · ")}
        </span>
      }
    >
      <div className="ade-code" role="table" aria-label={"Diff of " + from + " and " + to} data-ref={from + " → " + to + " · line numbers of each file"}>
        {shown.map((r, k) => {
          if (r === null)
            return (
              <div key={k} className="ade-code-gap" role="row">
                <span role="cell">⋯</span>
              </div>
            );
          const file = r.b ? to : from,
            line = (r.b ?? r.a)!;
          const send = () => {
            if (!note.trim() || !onDraft) return;
            onDraft(brief(s, file, line, r.text, note));
            ask(-1);
            write("");
          };
          // Either number opens the note on this row; only one of them is a
          // stop for the keyboard and a screen reader, named for the line.
          const asks = "Ask the agent about line " + line + " of " + file;
          const number = (n: number | undefined, named: boolean) =>
            n == null || !onDraft ? (
              <span role="cell">{n ?? ""}</span>
            ) : (
              <button
                role="cell"
                className="ade-code-no"
                {...(named ? { "aria-label": asks } : { tabIndex: -1, "aria-hidden": true })}
                title={asks}
                onClick={() => ask(asking === k ? -1 : k)}
              >
                {n}
              </button>
            );
          const keys = (ev: KeyboardEvent) => {
            if (ev.key === "Escape") ask(-1);
            if (ev.key === "Enter" && (ev.metaKey || ev.ctrlKey)) {
              ev.preventDefault();
              send();
            }
          };
          return [
            <div
              key={k}
              className="ade-code-row"
              data-kind={r.kind}
              data-asking={asking === k}
              data-lit={r.kind === "add" && !!lit && tag(r.text).some((name) => LEVEL[name] === lit)}
              role="row"
            >
              {number(r.a, r.b == null)}
              {number(r.b, r.b != null)}
              <span role="cell">{r.kind === "add" ? "+" : r.kind === "del" ? "−" : ""}</span>
              <Coloured as="code" className="hljs" html={(r.b ? coloured[1][r.b - 1] : coloured[0][r.a! - 1]) || " "} />
              <span role="cell" className="ade-code-tags" data-ref={e.source + " · matched by name: __shared__ arrays and pointer parameters"}>
                {r.kind !== "same" &&
                  tag(r.text).map((name, j) => (
                    <span key={name} onPointerEnter={() => light?.(LEVEL[name])} onPointerLeave={() => light?.("")}>
                      {j ? " · " : ""}
                      {name}
                    </span>
                  ))}
              </span>
            </div>,
            asking === k && (
              <div key={k + "-ask"} className="ade-code-ask" role="row">
                <textarea
                  autoFocus
                  rows={2}
                  value={note}
                  placeholder={"Ask the agent about " + file.split("/").pop() + ":" + line + ". It gets this line, the verdict and the counters."}
                  onChange={(ev) => write(ev.target.value)}
                  onKeyDown={keys}
                />
                <div>
                  <small data-ref={e.source + " · the note goes to a new thread with this line, the verdict and the counters"}>
                    A new thread · ⌘↩ sends · Esc closes
                  </small>
                  <button disabled={!note.trim()} onClick={send}>
                    Send
                  </button>
                </div>
              </div>
            ),
          ];
        })}
      </div>
    </ExperimentFigure>
  );
});
