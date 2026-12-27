import { FileText, Pause, Play, RotateCcw, X } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { languageFor, highlightLines } from "@/lib/highlight";
import { LineField, type FieldFile, type FieldStep, type Spot } from "@/lib/lineField";
import { ago } from "@/lib/model";
import { message } from "@/lib/backend";
import { repoPath, useStore } from "@/lib/store";
import { cn } from "@/lib/utils";
import { IconButton } from "./IconButton";

interface Step extends FieldStep {
  sha: string;
  date: string;
  author: string;
  subject: string;
  body: string;
  agent?: string;
  task?: string;
  /** What the person had asked for, when a thread made it. */
  said?: string;
  wrote: number;
  gone: number;
  files: number;
}

interface Story {
  files: FieldFile[];
  left_out: number;
  steps: Step[];
}

interface Written {
  files: { path: string; hunks: { line: number; lines: string[] }[] }[];
  cut: boolean;
}

/** Commits played, and how long one takes at each speed. */
const STEPS = 120;
const SPEEDS = [1, 2, 4] as const;
const STEP_MS = 1500;
/** Lines of a change shown beside the field. */
const LENS_LINES = 60;

const quiet = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

/** "feat(desktop): draw…" as its kind and its words. */
function titled(subject: string): { kind: string; words: string } {
  const found = /^([a-z]+)(?:\(([^)]*)\))?!?:\s+(.*)$/.exec(subject);
  if (!found) return { kind: "", words: subject };
  return { kind: found[2] ? `${found[1]} · ${found[2]}` : found[1], words: found[3][0].toUpperCase() + found[3].slice(1) };
}

const day = (date: string) => new Date(date).toLocaleDateString(undefined, { month: "short", day: "numeric" });

/**
 * The project's last commits, played back over all of its code at once. Each
 * strip is a file and each stroke a line; what a commit wrote is bright and
 * cools as later work comes.
 */
export function ReplayView({ repo, file }: { repo: string; file?: string }) {
  const { data, call, go } = useStore();
  const base = repoPath(data[repo], "/replay");
  const [story, setStory] = useState<Story | null>(null);
  const [error, setError] = useState("");
  const [step, setStep] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState<(typeof SPEEDS)[number]>(1);
  /** The one file followed, by its place in the story. */
  const [only, setOnly] = useState<number | null>(null);
  const [over, setOver] = useState<(Spot & { x: number; y: number }) | null>(null);

  useEffect(() => {
    if (!base) return;
    let live = true;
    call<Story>(repo, "GET", `${base}?steps=${STEPS}`)
      .then((got) => {
        if (!live) return;
        setStory(got);
        const followed = file ? got.files.findIndex((f) => f.path === file) : -1;
        setOnly(followed < 0 ? null : followed);
        setStep(quiet() ? got.steps.length - 1 : 0);
        setPlaying(!quiet() && got.steps.length > 1);
      })
      .catch((e) => live && setError(message(e)));
    return () => {
      live = false;
    };
  }, [base, call, repo, file]);

  const field = useMemo(() => (story ? new LineField(story.files, story.steps) : null), [story]);
  const last = (story?.steps.length ?? 1) - 1;
  /** The steps played: all of them, or those that changed the one file. */
  const stops = useMemo(() => (field && only !== null ? field.touching(only) : null), [field, only]);
  const following = useCallback((from: number) => (stops ? stops.find((s) => s > from) : from < last ? from + 1 : undefined), [stops, last]);
  const before = useCallback((from: number) => (stops ? [...stops].reverse().find((s) => s < from) : from > 0 ? from - 1 : undefined), [stops]);

  const canvas = useRef<HTMLCanvasElement>(null);
  const now = useRef({ step, began: 0, only, speed });
  if (now.current.step !== step) now.current = { ...now.current, step, began: playing ? performance.now() : 0 };
  now.current.only = only;
  now.current.speed = speed;

  // Drawn while something moves, and once when it is at rest.
  useLayoutEffect(() => {
    const el = canvas.current;
    if (!el || !field) return;
    let frame = 0;
    const paint = (time: number) => {
      const { step, began, only, speed } = now.current;
      const progress = began ? Math.min(1, (time - began) / (STEP_MS / speed)) : 1;
      field.frame(el.getContext("2d")!, step, progress, only);
      if (progress < 1) frame = requestAnimationFrame(paint);
      else now.current.began = 0;
    };
    const fit = () => {
      const dpr = window.devicePixelRatio || 1;
      const { width, height } = el.getBoundingClientRect();
      el.width = Math.round(width * dpr);
      el.height = Math.round(height * dpr);
      field.layout(width, height, dpr);
      setLabels(field.labels);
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
  }, [field, step, only]);
  const [labels, setLabels] = useState<LineField["labels"]>([]);

  // One step after the other, each given its time.
  useEffect(() => {
    if (!playing || !story) return;
    const next = following(step);
    // The first is only read, and the end is rested on.
    const timer = window.setTimeout(() => (next === undefined ? setPlaying(false) : setStep(next)), STEP_MS / speed);
    return () => window.clearTimeout(timer);
  }, [playing, step, speed, story, following]);

  const jump = useCallback((to: number | undefined) => {
    if (to === undefined) return;
    setPlaying(false);
    setStep(to);
  }, []);
  const toggle = useCallback(() => {
    if (!playing && following(step) === undefined) setStep(stops?.[0] ?? 0);
    setPlaying(!playing);
  }, [playing, following, step, stops]);
  const leave = useCallback(() => go({ kind: "start", repo }), [go, repo]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey || document.querySelector("[role=dialog], [role=menu]")) return;
      const at = e.target as HTMLElement;
      if (at.closest("textarea, [contenteditable=true], input:not([type=range])")) return;
      if (e.key === " " && !at.closest("button")) toggle();
      else if (e.key === "ArrowRight") jump(following(step));
      else if (e.key === "ArrowLeft") jump(before(step));
      else if (e.key === "Home") jump(stops?.[0] ?? 0);
      else if (e.key === "End") jump(stops?.[stops.length - 1] ?? last);
      else if (e.key === "Escape") {
        if (only !== null) setOnly(null);
        else leave();
      } else return;
      e.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [toggle, jump, following, before, step, stops, last, only, leave]);

  if (error)
    return (
      <div className="empty-state">
        <h2>The history did not open</h2>
        <p>{error}</p>
      </div>
    );
  if (!story || !field) return <p className="empty-wait rp-wait">Reading the history…</p>;
  const shown = story.steps[step];
  if (!shown)
    return (
      <div className="empty-state">
        <h2>Nothing to play yet</h2>
        <p>Commits show here once the project has some.</p>
      </div>
    );
  const { kind, words: title } = titled(shown.subject);
  const pointed = over && field.at(over.file, step);
  const born = over && pointed ? pointed.born[over.line - 1] : -1;
  return (
    <section className="replay" aria-label="Time machine">
      <header className="rp-head">
        <div className="rp-words" key={shown.sha} data-moves={playing || undefined}>
          <h1 className={cn("rp-title", shown.said && "is-said")}>{shown.said ? `“${shown.said}”` : title}</h1>
          <p className="rp-sub">
            {shown.said ? <span>{title}</span> : kind && <span>{kind}</span>}
            <span>{shown.agent ?? shown.author}</span>
            <time dateTime={shown.date} title={new Date(shown.date).toLocaleString()}>
              {ago(shown.date)}
            </time>
            <span className="rp-count">
              {shown.wrote > 0 && <span className="is-add">+{shown.wrote.toLocaleString()}</span>}{" "}
              {shown.gone > 0 && <span className="is-del">−{shown.gone.toLocaleString()}</span>}
            </span>
            {shown.task && (
              <button type="button" className="sb-link" onClick={() => go({ kind: "task", repo, task: shown.task! })}>
                Open the thread
              </button>
            )}
          </p>
        </div>
        {only !== null && (
          <span className="rp-only">
            <span className="mono">{story.files[only].path.split("/").pop()}</span>
            <IconButton label="Follow all files again" keys="esc" onClick={() => setOnly(null)}>
              <X />
            </IconButton>
          </span>
        )}
      </header>
      <div className="rp-stage">
        <div
          className="rp-field"
          onPointerMove={(e) => {
            const own = e.currentTarget.getBoundingClientRect();
            const [x, y] = [e.clientX - own.left, e.clientY - own.top];
            const spot = field.spot(x, y, step);
            setOver(spot && { ...spot, x, y });
          }}
          onPointerLeave={() => setOver(null)}
          onClick={() => setOnly(over ? (over.file === only ? null : over.file) : null)}
        >
          <canvas ref={canvas} role="img" aria-label={`${story.files.length} files, each line a stroke`} data-over={over ? "yes" : undefined} />
          {labels.map((l) => (
            <span key={l.text + l.x} className="rp-label" style={{ left: l.x, maxWidth: Math.max(l.room + 12, 0) }} title={l.text}>
              {l.room >= 34 ? l.text.split("/").pop() : ""}
            </span>
          ))}
          {over && (
            <div className="rp-tip" style={{ left: over.x, top: over.y }} data-left={over.x > (canvas.current?.clientWidth ?? 0) / 2 || undefined}>
              <span className="mono">
                {story.files[over.file].path}:{over.line}
              </span>
              <span>{born >= 0 ? titled(story.steps[born].subject).words : "From before these commits"}</span>
            </div>
          )}
        </div>
        <Lens repo={repo} base={base} step={shown} path={only !== null ? story.files[only].path : undefined} moves={playing} />
      </div>
      <footer className="rp-foot">
        <IconButton label={playing ? "Pause" : "Play"} keys="space" className="rp-play" onClick={toggle}>
          {playing ? <Pause /> : following(step) === undefined ? <RotateCcw /> : <Play />}
        </IconButton>
        <Timeline steps={story.steps} step={step} stops={stops} onStep={jump} />
        <button
          type="button"
          className="rp-speed"
          aria-label={`Speed ${speed} times`}
          title="How fast it plays"
          onClick={() => setSpeed(SPEEDS[(SPEEDS.indexOf(speed) + 1) % SPEEDS.length])}
        >
          {speed}×
        </button>
      </footer>
    </section>
  );
}

/** The commits side by side: what each wrote stands up, what it took hangs. */
function Timeline({ steps, step, stops, onStep }: { steps: Step[]; step: number; stops: number[] | null; onStep: (to: number) => void }) {
  const most = Math.max(...steps.map((s) => Math.max(s.wrote, s.gone)), 1);
  const tall = (n: number) => (n ? Math.max(5, Math.sqrt(n / most) * 100) : 0);
  const touched = stops && new Set(stops);
  // A day is named where it starts, when there is room for its name.
  const days: { at: number; name: string }[] = [];
  steps.forEach((s, at) => {
    const name = day(s.date);
    if (days[days.length - 1]?.name !== name && (!days.length || at - days[days.length - 1].at > steps.length / 12)) days.push({ at, name });
  });
  return (
    <div className="rp-line">
      <div className="rp-bars" aria-hidden="true">
        {steps.map((s, i) => (
          <span key={s.sha} data-now={i === step || undefined} data-past={i < step || undefined} data-off={(touched && !touched.has(i)) || undefined}>
            <i style={{ height: `${tall(s.wrote) / 2}%` }} />
            <b style={{ height: `${tall(s.gone) / 2}%` }} />
          </span>
        ))}
      </div>
      <input
        type="range"
        min={0}
        max={steps.length - 1}
        value={step}
        aria-label="Commit"
        aria-valuetext={steps[step].subject}
        onChange={(e) => onStep(Number(e.target.value))}
      />
      <div className="rp-days" aria-hidden="true">
        {days.map((d) => (
          <span key={d.at} style={{ left: `${(d.at / steps.length) * 100}%` }}>
            {d.name}
          </span>
        ))}
      </div>
    </div>
  );
}

const read = new Map<string, Promise<Written>>();

/** The code itself as a commit wrote it: the largest part of its change, or
 *  what it did to the one file followed. */
function Lens({ repo, base, step, path, moves }: { repo: string; base: string | null; step: Step; path?: string; moves: boolean }) {
  const { call, go } = useStore();
  const [got, setGot] = useState<{ sha: string; path?: string; of: Written } | null>(null);
  useEffect(() => {
    let live = true;
    const key = `${repo} ${step.sha} ${path ?? ""}`;
    // Drawn along quickly, only the one rested on is asked for.
    const timer = window.setTimeout(
      () => {
        let asked = read.get(key);
        if (!asked) {
          asked = call<Written>(repo, "GET", `${base}/commit?sha=${step.sha}${path ? `&path=${encodeURIComponent(path)}` : ""}`);
          read.set(key, asked);
          asked.catch(() => read.delete(key));
        }
        asked.then((of) => live && setGot({ sha: step.sha, path, of })).catch(() => undefined);
      },
      read.has(key) ? 0 : 90,
    );
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
  }, [repo, base, step.sha, path, call]);

  const part = useMemo(() => {
    let best: { path: string; line: number; lines: string[] } | null = null;
    let most = -1;
    for (const f of got?.of.files ?? [])
      for (const h of f.hunks) {
        const wrote = h.lines.filter((l) => l.startsWith("+") && l.trim().length > 1).length;
        // Code before what was only written about it.
        const size = wrote * (/\.(md|rst|txt|json|lock)$/.test(f.path) ? 0.1 : 1);
        if (size > most) [most, best] = [size, { path: f.path, ...h }];
      }
    if (!best) return null;
    // What it took out is told in one line where it stood; when it only took
    // out, that is what there is to read.
    const only = most <= 0;
    const rows: { sign: string; text: string; n: number }[] = [];
    let n = best.line;
    let gone = 0;
    const told = () => {
      if (gone) rows.push({ sign: "gone", text: gone === 1 ? "1 line went" : `${gone} lines went`, n: 0 });
      gone = 0;
    };
    for (const l of best.lines) {
      if (l[0] === "-" && !only) {
        gone++;
        continue;
      }
      told();
      rows.push({ sign: l[0], text: l.slice(1), n: l[0] === "-" ? 0 : n++ });
      if (rows.length >= LENS_LINES) break;
    }
    told();
    const code = highlightLines(rows.map((r) => (r.sign === "gone" ? "" : r.text)).join("\n"), languageFor(best.path));
    return { ...best, rows: rows.map((r, i) => ({ ...r, html: code[i] ?? "" })) };
  }, [got]);

  const current = got?.sha === step.sha && got.path === path;
  return (
    <aside className="rp-lens" aria-label="What it wrote" data-behind={!current || undefined}>
      {part ? (
        <>
          <div className="rp-lens-head">
            <span className="mono" title={part.path}>
              {part.path.split("/").pop()}
            </span>
            <Button
              variant="ghost"
              size="icon-xs"
              aria-label={`Open ${part.path}`}
              title="Open the file as it is now"
              onClick={() => go({ kind: "files", repo, page: "", file: part.path })}
            >
              <FileText />
            </Button>
          </div>
          <div className="rp-code hljs" key={`${got!.sha} ${part.path}`} data-moves={moves || undefined}>
            {part.rows.map((row, i) => (
              <div key={i} className="rp-row" data-sign={row.sign === "+" ? "add" : row.sign === "-" ? "del" : row.sign === "gone" ? "gone" : undefined} style={{ animationDelay: `${Math.min(i, 40) * 14}ms` }}>
                <span className="rp-n">{row.n || ""}</span>
                {row.sign === "gone" ? <em>{row.text}</em> : <code dangerouslySetInnerHTML={{ __html: row.html || " " }} />}
              </div>
            ))}
          </div>
        </>
      ) : (
        got && current && <p className="rp-none">This commit wrote no text here.</p>
      )}
    </aside>
  );
}
