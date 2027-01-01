import { Pause, Play, RotateCcw, X } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { FEW, LineField, type Spot } from "@/lib/lineField";
import { ago } from "@/lib/model";
import { message } from "@/lib/backend";
import { repoPath, useStore } from "@/lib/store";
import { cn } from "@/lib/utils";
import { askedFor, mainAsk, rowsOf, titled, type Mark, type Step, type Story, type Talks } from "@/lib/replay";
import { IconButton } from "./IconButton";
import { NotOpened } from "./NotOpened";
import { CommitStory, Counts, FileStory } from "./ReplayStory";

/** Commits played, and how long one takes at each speed. */
const STEPS = 120;
const SPEEDS = [1, 2, 4] as const;
const STEP_MS = 1500;
/** The room the story beside the field is given, as dragged. */
const WIDE = "codenib.replay-width";

const day = (date: string) => new Date(date).toLocaleDateString(undefined, { month: "short", day: "numeric" });

/** How wide words are, in Latin letters: a Chinese character takes two. */
const wide = (words: string) => words.length + (words.match(/[\u2e80-\uffef]/g)?.length ?? 0);

/** What led to a commit, or its subject. Long words are set smaller, and those
 *  that still do not fit open over the field, which stays where it is. */
function Title({ words, said, children }: { words: string; said: boolean; children: ReactNode }) {
  const el = useRef<HTMLHeadingElement>(null);
  const [cut, setCut] = useState(false);
  const [whole, setWhole] = useState(false);
  useLayoutEffect(() => {
    const h = el.current;
    if (!h) return;
    const look = () => setCut((was) => (h.dataset.whole ? was : h.scrollHeight > h.clientHeight + 1));
    const sizes = new ResizeObserver(look);
    sizes.observe(h);
    look();
    return () => sizes.disconnect();
  }, [words]);
  const open = whole && cut;
  return (
    <div className="rp-told" data-whole={open || undefined}>
      <h1 ref={el} className={cn("rp-title", said && "is-said")} data-long={wide(words) > 110 || undefined} data-whole={open || undefined}>
        {words}
      </h1>
      <p className="rp-sub">
        {children}
        {cut && (
          <button type="button" className="sb-link" aria-expanded={open} onClick={() => setWhole(!whole)}>
            {open ? "Show less" : "Show all"}
          </button>
        )}
      </p>
    </div>
  );
}

/**
 * The project's last commits, played back over all of its code at once, with
 * the words that led to each. Each strip is a file and each stroke a line; what
 * a commit wrote is bright and cools as later work comes.
 */
export function ReplayView({ repo, file }: { repo: string; file?: string }) {
  const { data, call, go, goBack } = useStore();
  const base = repoPath(data[repo], "/replay");
  const [story, setStory] = useState<Story | null>(null);
  const [talks, setTalks] = useState<Talks | null>(null);
  const [error, setError] = useState("");
  const [tries, setTries] = useState(0);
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
        // It opens at rest on the project as it is; Play starts from the
        // beginning.
        const touched = followed < 0 ? [] : new LineField(got.files, got.steps).touching(followed);
        setStep(touched[touched.length - 1] ?? Math.max(0, got.steps.length - 1));
        setPlaying(false);
      })
      .catch((e) => live && setError(message(e)));
    // The conversations take longer to read, and it plays without them.
    call<Talks>(repo, "GET", `${base}/talks?steps=${STEPS}`)
      .then((got) => live && setTalks(got))
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [base, call, repo, file, tries]);

  const field = useMemo(() => (story ? Object.assign(new LineField(story.files, story.steps), story.files.length <= FEW ? { widest: 180 } : {}) : null), [story]);
  const last = (story?.steps.length ?? 1) - 1;
  /** The steps played: all of them, or those that changed the one file. */
  const stops = useMemo(() => (field && only !== null ? field.touching(only) : null), [field, only]);
  const following = useCallback((from: number) => (stops ? stops.find((s) => s > from) : from < last ? from + 1 : undefined), [stops, last]);
  const before = useCallback((from: number) => (stops ? [...stops].reverse().find((s) => s < from) : from > 0 ? from - 1 : undefined), [stops]);

  const stage = useRef<HTMLDivElement>(null);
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
  const leave = useCallback(() => {
    if (!goBack()) go({ kind: "start", repo });
  }, [go, goBack, repo]);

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
      <NotOpened
        what="The history"
        why={error}
        onAgain={() => {
          setError("");
          setTries((n) => n + 1);
        }}
      />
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
  const asksOf = (n: number) => askedFor(talks, story.steps[n].sha);
  const wordsOf = (n: number) => mainAsk(asksOf(n))?.ask.text ?? story.steps[n].said;
  const asks = asksOf(step);
  const said = wordsOf(step);
  // The change a followed file has at this commit: its last, or its first.
  const at = stops?.length ? ([...stops].reverse().find((n) => n <= step) ?? stops[0]) : undefined;
  const strip = only !== null ? field.strips[only] : null;
  const pointed = over && field.at(over.file, step);
  const born = over && pointed ? pointed.born[over.line - 1] : -1;
  return (
    <section className="replay" aria-label="Time machine">
      <header className="rp-head">
        <div className="rp-words" key={shown.sha} data-moves={playing || undefined}>
          <Title words={said ? `“${said}”` : title} said={!!said}>
            {said ? <span>{title}</span> : kind && <span>{kind}</span>}
            <span>{shown.agent ?? shown.author}</span>
            <time dateTime={shown.date} title={new Date(shown.date).toLocaleString()}>
              {ago(shown.date)}
            </time>
            <Counts wrote={shown.wrote} gone={shown.gone} />
          </Title>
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
      <div className="rp-stage" ref={stage}>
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
          {/* Said once, where the field is: what the strokes are. */}
          <p className="rp-legend">
            Each strip is a file and each stroke one of its lines. <span className="rp-legend-new">Bright</span> was just written; it cools as later commits
            come. Click a file to follow it.
          </p>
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
              <span className="rp-tip-words">
                {born < 0 ? "From before these commits" : wordsOf(born) ? `“${wordsOf(born)}”` : titled(story.steps[born].subject).words}
              </span>
              {born >= 0 && (
                <span className="rp-tip-by">
                  {story.steps[born].agent ?? story.steps[born].author}, {ago(story.steps[born].date)}
                </span>
              )}
            </div>
          )}
          {strip && strip.room > 0 && (
            <span className="rp-chosen" aria-hidden="true" style={{ left: strip.x - 4, top: strip.y - 4, width: field.wide + 8, height: strip.room + 8 }} />
          )}
        </div>
        <StoryEdge stage={stage} />
        {only !== null && stops && at !== undefined ? (
          <FileStory
            repo={repo}
            base={base}
            path={story.files[only].path}
            steps={story.steps}
            stops={stops}
            at={at}
            step={step}
            asksOf={asksOf}
            onStep={jump}
          />
        ) : (
          <CommitStory repo={repo} base={base} step={shown} asks={asks} said={!!said} />
        )}
      </div>
      <footer className="rp-foot">
        <IconButton label={playing ? "Pause" : "Play"} keys="space" className="rp-play" onClick={toggle}>
          {playing ? <Pause /> : following(step) === undefined ? <RotateCcw /> : <Play />}
        </IconButton>
        <Timeline steps={story.steps} talks={talks} step={step} stops={stops} onStep={jump} />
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

/** The commits side by side: what each wrote stands up, what it took hangs.
 *  Under them a line for each session with an agent, and on it a mark for each
 *  thing the person said. */
function Timeline({ steps, talks, step, stops, onStep }: { steps: Step[]; talks: Talks | null; step: number; stops: number[] | null; onStep: (to: number) => void }) {
  const rows = useMemo(() => rowsOf(talks, steps), [talks, steps]);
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
      {rows.map((row, i) => (
        <Sessions key={i} row={row} count={steps.length} step={step} onStep={onStep} />
      ))}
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

/** What was said in the sessions of one row. */
function Sessions({ row, count, step, onStep }: { row: ReturnType<typeof rowsOf>[number]; count: number; step: number; onStep: (to: number) => void }) {
  const [over, setOver] = useState<Mark | null>(null);
  const at = (x: number) => ((x + 0.5) / count) * 100;
  // The nearest mark answers, so that none has to be hit.
  const near = (e: React.PointerEvent | React.MouseEvent) => {
    const { left, width } = e.currentTarget.getBoundingClientRect();
    const x = ((e.clientX - left) / width) * count - 0.5;
    let best: Mark | null = null;
    for (const { marks } of row) for (const m of marks) if (!best || Math.abs(m.x - x) < Math.abs(best.x - x)) best = m;
    return best && (Math.abs(best.x - x) / count) * width < 14 ? best : null;
  };
  return (
    <div
      className="rp-talks"
      data-over={over ? "yes" : undefined}
      onPointerMove={(e) => setOver(near(e))}
      onPointerLeave={() => setOver(null)}
      onClick={(e) => {
        const mark = near(e);
        if (mark) onStep(mark.led ?? Math.min(count - 1, Math.ceil(mark.x)));
      }}
    >
      {row.map((line) => (
        <span key={line.talk.key} className="rp-talk" style={{ left: `${at(line.from)}%`, width: `${((line.to - line.from) / count) * 100}%` }} />
      ))}
      {row.flatMap(({ marks }) =>
        marks.map((m) => (
          <i
            key={`${m.talk.key} ${m.ask.at}`}
            style={{ left: `${at(m.x)}%` }}
            data-led={m.led !== undefined || undefined}
            data-now={m.led === step || undefined}
            data-over={m === over || undefined}
          />
        )),
      )}
      {over && (
        <div className="rp-tip is-said" style={{ left: `${at(over.x)}%` }} data-left={over.x > count / 2 || undefined}>
          <span className="rp-tip-words">“{over.ask.text}”</span>
          <span className="rp-tip-by">
            You to {over.talk.agent}, {ago(over.ask.at)}
            {over.led === undefined && ". No commit came of it here"}
          </span>
        </div>
      )}
    </div>
  );
}

const storyWidth = () => Number(localStorage.getItem(WIDE)) || 0;

/** The edge between the field and the story, to drag; a double click goes
 *  back to the usual width. */
function StoryEdge({ stage }: { stage: React.RefObject<HTMLDivElement | null> }) {
  const from = useRef<{ x: number; width: number; most: number } | null>(null);
  const apply = useCallback(
    (width: number) => {
      if (width) stage.current?.style.setProperty("--story-w", `${width}px`);
      else stage.current?.style.removeProperty("--story-w");
    },
    [stage],
  );
  useLayoutEffect(() => apply(storyWidth()), [apply]);
  const width = useRef(0);
  const done = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!from.current) return;
    from.current = null;
    document.documentElement.classList.remove("is-resizing");
    delete e.currentTarget.dataset.dragging;
    if (width.current) localStorage.setItem(WIDE, String(width.current));
  };
  return (
    <div
      className="rp-edge side-edge"
      role="separator"
      aria-orientation="vertical"
      aria-label="Story width"
      onPointerDown={(e) => {
        e.preventDefault();
        e.currentTarget.setPointerCapture(e.pointerId);
        const all = stage.current!.getBoundingClientRect().width;
        const now = stage.current!.querySelector(".rp-story")!.getBoundingClientRect().width;
        from.current = { x: e.clientX, width: now, most: all - 180 };
        width.current = 0;
        document.documentElement.classList.add("is-resizing");
        e.currentTarget.dataset.dragging = "yes";
      }}
      onPointerMove={(e) => {
        if (!from.current) return;
        const { x, width: was, most } = from.current;
        width.current = Math.round(Math.max(320, Math.min(most, was + x - e.clientX)));
        apply(width.current);
      }}
      onPointerUp={done}
      onPointerCancel={done}
      onDoubleClick={() => {
        localStorage.removeItem(WIDE);
        apply(0);
      }}
    />
  );
}
