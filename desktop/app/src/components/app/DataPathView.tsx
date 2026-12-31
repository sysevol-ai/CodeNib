import { SweepView } from "./SweepView";
import { ArrowRight, CornerDownRight, Plus } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";
import { message } from "@/lib/backend";
import { askAbout, fasterOf, partOf, percent, speedOf, type Chip, type DataPaths, type Kernel, type Part, type Place, type Version } from "@/lib/dataPath";
import { cachedText, rawPath, readText } from "@/lib/fileCache";
import { highlightLines, languageFor } from "@/lib/highlight";
import { draftThread } from "@/lib/newThreads";
import { checkoutOf } from "@/lib/places";
import { repoPath, useStore } from "@/lib/store";
import { cn } from "@/lib/utils";
import { Coloured } from "./CodeLines";

/** Lines shown around the ones a measurement points to. */
const AROUND = 2;
/** How often the folder is read again while the screen is shown: an agent
 *  that measures a new version writes its file there. */
const AGAIN_MS = 5000;

/** How full one part was: a track, and as much of it filled. The fullest of
 *  its path is the one to look at. */
function Fill({ used, tight }: { used: number; tight: boolean }) {
  return (
    <span className={cn("dp-fill", tight && "is-tight")} aria-hidden="true">
      <span style={{ width: `${Math.max(2, used * 100)}%` }} />
    </span>
  );
}

/** The path of one version, drawn large: every part in the order the data
 *  reaches it, how full each was, and which one sets the speed. */
function Path({ chip, version, chosen, onChoose }: { chip: Chip; version: Version; chosen: string; onChoose: (id: string) => void }) {
  return (
    <ol className="dp-path" aria-label={`The data path of ${version.name}`}>
      {chip.parts.map((column, n) => {
        const part = partOf(version, column.id);
        const tight = column.id === version.tightest;
        // A part only another version measured keeps its column, empty.
        if (!part)
          return (
            <li key={column.id} className="dp-part">
              {n > 0 && <ArrowRight className="dp-then" aria-hidden="true" />}
              <span className="dp-part-in">
                <span className="dp-part-name">{column.name}</span>
                <span className="dp-part-of">Not measured in this version</span>
              </span>
            </li>
          );
        return (
          <li key={part.id} className="dp-part">
            {n > 0 && <ArrowRight className="dp-then" aria-hidden="true" />}
            <button
              type="button"
              className={cn("dp-part-in", tight && "is-tight", part.id === chosen && "is-on")}
              aria-pressed={part.id === chosen}
              onClick={() => onChoose(part.id)}
              title={`${part.name}: ${percent(part.used)}${part.of ? ` of ${part.of}` : ""}. ${part.at.length ? `Show the code that loads ${part.name}` : `The measurement names no lines for ${part.name}`}`}
            >
              <span className="dp-part-name">{part.name}</span>
              <span className="dp-part-used">{percent(part.used)}</span>
              <Fill used={part.used} tight={tight} />
              <span className="dp-part-of">{tight ? `Tightest${part.of ? ` · ${part.of}` : ""}` : part.of || "\u00a0"}</span>
            </button>
          </li>
        );
      })}
    </ol>
  );
}

/** What a version came to, set against the one it came from. */
function Outcome({ version, chip }: { version: Version; chip: Chip }) {
  const name = (id: string) => chip.parts.find((p) => p.id === id)?.name ?? id;
  const faster = fasterOf(version.faster);
  const said: React.ReactNode[] = [];
  if (!version.against) said.push(<span key="base">Where it started</span>);
  if (faster)
    said.push(
      <span key="fast" className={cn(faster.way === "faster" && "dp-good", faster.way === "slower" && "dp-bad")}>
        {faster.words} than {version.against}
      </span>,
    );
  if (version.moved_from)
    said.push(
      <span key="moved" className="dp-warn">
        tightest moved from {name(version.moved_from)} to {name(version.tightest)}
      </span>,
    );
  else if (version.against) said.push(<span key="stays">still tightest at {name(version.tightest)}</span>);
  if (version.aimed)
    said.push(
      <span key="aim">
        aimed at {name(version.aimed.id)}: {percent(version.aimed.before)} to {percent(version.aimed.after)}
      </span>,
    );
  if (version.error?.within === false)
    said.push(
      <span key="err" className="dp-bad">
        error {version.error.value} is over {version.error.limit}
      </span>,
    );
  if (version.changed.length)
    said.push(
      <span key="env" className="dp-warn" title="The same code under another driver or compiler is another result">
        measured with another {version.changed.join(", ")}
      </span>,
    );
  return (
    <span className="dp-outcome">
      {said.map((part, n) => (
        <span key={n}>
          {n > 0 && " · "}
          {part}
        </span>
      ))}
    </span>
  );
}

/** Every version measured on one chip, each with its own small path under
 *  the large one and in the same columns, so that where the tightest part
 *  went is seen down the page. */
function Versions({ chip, chosen, part, onChoose }: { chip: Chip; chosen: Version; part: string; onChoose: (v: Version, part?: string) => void }) {
  return (
    <ol className="dp-versions" aria-label={`Versions measured on ${chip.chip}`}>
      {chip.versions.map((version) => {
        const on = version === chosen;
        return (
          <li key={`${version.file}:${version.name}`} className={cn("dp-row", on && "is-on")}>
            <button type="button" className="dp-version" aria-pressed={on} onClick={() => onChoose(version)}>
              <span className="dp-version-name">
                <span>{version.name}</span>
                {version.commit && <span className="mono dp-commit">{version.commit.slice(0, 7)}</span>}
                {version.branch && <span className="dp-commit">on {version.branch}</span>}
                {version.aim && <span className="dp-aim">{version.aim}</span>}
                <span className="dp-speed mono">{speedOf(version.speed)}</span>
              </span>
              <Outcome version={version} chip={chip} />
            </button>
            <div className="dp-small" role="group" aria-label={`The path of ${version.name}`}>
              {chip.parts.map((p, n) => {
                const its = partOf(version, p.id);
                const tight = p.id === version.tightest;
                return (
                  <span key={p.id} className="dp-part">
                    {n > 0 && <span className="dp-then" aria-hidden="true" />}
                    {its ? (
                      <button
                        type="button"
                        className={cn("dp-cell", tight && "is-tight", on && p.id === part && "is-on")}
                        onClick={() => onChoose(version, p.id)}
                        title={`${p.name}: ${percent(its.used)}${its.of ? ` of ${its.of}` : ""}`}
                      >
                        <span className="mono">{percent(its.used)}</span>
                        <Fill used={its.used} tight={tight} />
                      </button>
                    ) : (
                      <span className="dp-cell" />
                    )}
                  </span>
                );
              })}
            </div>
          </li>
        );
      })}
    </ol>
  );
}

/** The lines one place names, with a few around them, as they are in the
 *  project now. */
function Lines({ repo, place, at, onOpen }: { repo: string; place: Place; at: string; onOpen: (p: Place) => void }) {
  const { data, call } = useStore();
  const base = repoPath(data[repo], "");
  const path = base ? rawPath(base, place.file, at) : null;
  const [text, setText] = useState<string | undefined>(() => cachedText(repo, path));
  const [missing, setMissing] = useState(false);
  useEffect(() => {
    setText(cachedText(repo, path));
    setMissing(false);
    if (!path) return;
    let live = true;
    readText(call, repo, path)
      .then((got) => live && setText(got))
      .catch(() => live && setMissing(true));
    return () => {
      live = false;
    };
  }, [call, repo, path]);
  const rows = useMemo(() => {
    if (text === undefined) return [];
    const all = text.split("\n");
    const first = Math.max(1, place.line - AROUND);
    const last = Math.min(all.length, place.end + AROUND);
    const html = highlightLines(all.slice(first - 1, last).join("\n"), languageFor(place.file));
    return html.map((line, n) => ({ line, at: first + n }));
  }, [text, place]);
  const gone = text !== undefined && place.line > text.split("\n").length;
  return (
    <li className="dp-place">
      <button type="button" className="dp-place-at" onClick={() => onOpen(place)} title="Open the file at these lines">
        <CornerDownRight aria-hidden="true" />
        <span className="mono">
          {place.file}:{place.line}
          {place.end > place.line ? `–${place.end}` : ""}
        </span>
      </button>
      {place.why && <p className="dp-why">{place.why}</p>}
      {missing || gone ? (
        <p className="dp-quiet">{missing ? "This file is not there as things are now." : "The file is shorter than that now."}</p>
      ) : (
        <pre className="dp-code">
          {rows.map((row) => (
            <span key={row.at} className={cn("dp-line", row.at >= place.line && row.at <= place.end && "is-at")}>
              <span className="dp-no">{row.at}</span>
              <Coloured as="code" className="hljs" html={row.line || " "} />
            </span>
          ))}
        </pre>
      )}
    </li>
  );
}

/** One part of one version: the code that loads it, and a thread about it. */
function About({ repo, kernel, chip, version, part, folder }: { repo: string; kernel: string; chip: Chip; version: Version; part: Part; folder: string }) {
  const { go } = useStore();
  const tight = part.id === version.tightest;
  return (
    <aside className="dp-about" aria-label={`${part.name} in ${version.name}`}>
      <h3>
        {part.name} <span className={cn("dp-about-used", tight && "dp-warn")}>{percent(part.used)}</span>
      </h3>
      <p className="dp-quiet">
        {part.of ? `of ${part.of} · ` : ""}
        {version.name} on {chip.chip}
      </p>
      {part.at.length ? (
        <ul className="dp-places">
          {part.at.map((place) => (
            <Lines
              key={`${version.at}:${place.file}:${place.line}`}
              repo={repo}
              place={place}
              at={version.at}
              onOpen={(p) => go({ kind: "files", repo, page: "", file: p.file, line: p.line, checkout: checkoutOf(repo, version.at || undefined) })}
            />
          ))}
        </ul>
      ) : (
        <p className="dp-quiet">The measurement names no lines for this part.</p>
      )}
      {part.at.length > 0 && version.commit && (
        <p className="dp-quiet">
          The lines are shown as they are now{version.branch ? ` on ${version.branch}` : ""}. It was measured at <span className="mono">{version.commit.slice(0, 7)}</span>.
        </p>
      )}
      <button
        type="button"
        className="dp-ask"
        onClick={() => {
          draftThread(repo, askAbout(kernel, chip.chip, version, part, folder));
          go({ kind: "start", repo });
        }}
        title="Start a thread from what was measured here; you finish the words and send it"
      >
        Start a thread about {part.name}
      </button>
      <dl className="dp-facts">
        {version.speed?.runs != null && (
          <>
            <dt>Runs</dt>
            <dd>{version.speed.runs}</dd>
          </>
        )}
        {version.error && (
          <>
            <dt>Error</dt>
            <dd className={cn(version.error.within === false && "dp-bad")}>
              {version.error.value}
              {version.error.limit != null ? ` (limit ${version.error.limit})` : ""}
            </dd>
          </>
        )}
        {version.tool && (
          <>
            <dt>Measured by</dt>
            <dd>{version.tool}</dd>
          </>
        )}
        {Object.entries(version.environment).map(([k, v]) => (
          <span key={k} className="contents">
            <dt>{k}</dt>
            <dd className={cn(version.changed.includes(k) && "dp-warn")}>{v}</dd>
          </span>
        ))}
        <dt>From</dt>
        <dd className="mono">{version.file}</dd>
      </dl>
    </aside>
  );
}

interface Chosen {
  chip: string;
  version: string;
  part: string;
}

/** Add a measurement: the files the person chooses are checked and kept in
 *  the project with the others. */
function Add({ repo, onAdded, children }: { repo: string; onAdded: () => void; children: React.ReactNode }) {
  const { data, call } = useStore();
  const input = useRef<HTMLInputElement>(null);
  const base = repoPath(data[repo], "/datapaths");
  const take = async (files: FileList | null) => {
    if (!files || !base) return;
    for (const file of [...files]) {
      try {
        const content = JSON.parse(await file.text()) as unknown;
        const kept = await call<{ file: string; count: number }>(repo, "POST", base, { name: file.name, content });
        toast.success(`${kept.count === 1 ? "One measurement" : `${kept.count} measurements`} kept in ${kept.file}`);
      } catch (e) {
        toast.error(`${file.name}: ${e instanceof SyntaxError ? "it is not JSON" : message(e)}`);
      }
    }
    onAdded();
  };
  return (
    <>
      <input
        ref={input}
        type="file"
        accept=".json,application/json"
        multiple
        hidden
        data-add-measurement
        onChange={(e) => {
          void take(e.target.files);
          e.target.value = "";
        }}
      />
      <button type="button" className="dp-add" onClick={() => input.current?.click()}>
        <Plus aria-hidden="true" />
        {children}
      </button>
    </>
  );
}

/** Read the project's measurements, and again while the screen is shown. */
export function useDataPaths(repo: string, again = 0): { told: DataPaths | null; error: string; reload: () => void } {
  const { data, call } = useStore();
  const base = repoPath(data[repo], "/datapaths");
  const [told, setTold] = useState<DataPaths | null>(null);
  const [error, setError] = useState("");
  const was = useRef("");
  const reload = useCallback(() => {
    if (!base) return;
    call<DataPaths>(repo, "GET", base)
      .then((got) => {
        // The same answer draws nothing again.
        const now = JSON.stringify(got);
        if (now !== was.current) {
          was.current = now;
          setTold(got);
        }
        setError("");
      })
      .catch((e) => setError(message(e)));
  }, [call, repo, base]);
  useEffect(() => {
    was.current = "";
    setTold(null);
    reload();
    if (!again) return;
    const timer = window.setInterval(() => document.visibilityState === "visible" && reload(), again);
    return () => window.clearInterval(timer);
  }, [reload, again]);
  return { told, error, reload };
}

/**
 * How data moves through the chip while a kernel runs, and where it is held
 * up: each chip's path drawn with how full every part was, the versions below
 * it with what each changed, and beside them the lines of code that load the
 * part chosen. Nothing here is measured by the app; it shows what the files in
 * the project's `measurements/` folder say.
 */
export function DataPathView({ repo }: { repo: string }) {
  const { told, error, reload } = useDataPaths(repo, AGAIN_MS);
  const [kernelName, setKernelName] = useState("");
  const [chosen, setChosen] = useState<Chosen | null>(null);

  const kernel: Kernel | undefined = told?.kernels.find((k) => k.name === kernelName) ?? told?.kernels[0];
  // The newest version of the first chip, at its tightest part, to begin with.
  const chip = kernel?.chips.find((c) => c.chip === chosen?.chip) ?? kernel?.chips[0];
  const version = chip?.versions.find((v) => v.name === chosen?.version) ?? chip?.versions[chip.versions.length - 1];
  const part = version ? (partOf(version, chosen?.part ?? "") ?? partOf(version, version.tightest)) : undefined;

  if (error && !told) return <p className="dp-wait dp-quiet">The measurements could not be read: {error}</p>;
  if (!told) return <p className="dp-wait dp-quiet">Reading the measurements…</p>;

  const problems = told.problems.length > 0 && (
    <ul className="dp-problems" aria-label="Files that could not be shown">
      {told.problems.map((p) => (
        <li key={p.file}>
          <span className="mono">{p.file}</span> is not shown: {p.problem}.
        </li>
      ))}
    </ul>
  );

  // What a sweep file holds is counted apart from what a measurement file reports.
  const swept = (told.sweeps ?? []).flatMap((k) => k.chips.flatMap((c) => c.versions));
  const sweptChips = [...new Set((told.sweeps ?? []).flatMap((k) => k.chips.map((c) => c.chip)))];
  const measured = `${swept.length} swept over sizes on ${sweptChips.length === 1 ? sweptChips[0] : `${sweptChips.length} chips`}`;
  const sweeps = told.sweeps?.length ? <SweepView repo={repo} sweeps={told.sweeps} onRan={reload} /> : null;
  if ((!kernel || !chip || !version || !part) && sweeps)
    return (
      <div className="dp">
        <header className="dp-head">
          <div>
            <h1>Data path</h1>
            <p className="dp-quiet">
              {swept.length === 1 ? "1 version" : `${swept.length} versions`} swept over sizes on {sweptChips.length === 1 ? sweptChips[0] : `${sweptChips.length} chips`}
            </p>
          </div>
          <Add repo={repo} onAdded={reload}>
            Add a measurement
          </Add>
        </header>
        {problems}
        {sweeps}
      </div>
    );
  if (!kernel || !chip || !version || !part)
    return (
      <div className="dp dp-none">
        <h1>Data path</h1>
        <p>
          The path the data takes through a chip while a kernel runs, how full each part of it was, and the lines of code that load the fullest part. Each version you
          measure stands beside the one it came from.
        </p>
        <p className="dp-quiet">
          Nothing is measured here yet. A measurement is a JSON file in <span className="mono">{told.folder}/</span> of this project that says{" "}
          <span className="mono">"schema": "{told.schema}"</span>, written from what your profiler reports: one version of one kernel on one chip.
        </p>
        <Add repo={repo} onAdded={reload}>
          Add a measurement
        </Add>
        <SweepView repo={repo} sweeps={[]} onRan={reload} />
        {problems}
      </div>
    );

  const count = kernel.chips.reduce((n, c) => n + c.versions.length, 0);
  return (
    <div className="dp">
      <header className="dp-head">
        <div>
          <h1>{kernel.name}</h1>
          <p className="dp-quiet">
            {count} {count === 1 ? "version" : "versions"} reported on {kernel.chips.length === 1 ? kernel.chips[0].chip : `${kernel.chips.length} chips`}
            {sweeps ? ` · ${measured}` : ""}
          </p>
        </div>
        {told.kernels.length > 1 && (
          <div className="seg" role="radiogroup" aria-label="Kernel">
            {told.kernels.map((k) => (
              <button key={k.name} type="button" role="radio" aria-checked={k === kernel} className={cn("seg-option", k === kernel && "is-on")} onClick={() => (setKernelName(k.name), setChosen(null))}>
                {k.name}
              </button>
            ))}
          </div>
        )}
        <Add repo={repo} onAdded={reload}>
          Add a measurement
        </Add>
      </header>
      {problems}
      {sweeps}
      {sweeps && (
        <header className="dp-section">
          <h2>Through the chip</h2>
          <p className="dp-quiet">
            How full each part of the path was, as the files in <span className="mono">{told.folder}/</span> report it.
          </p>
        </header>
      )}
      <div className="dp-body">
        <div className="dp-chips">
          {kernel.chips.map((c) => {
            const shown = c === chip ? version : c.versions[c.versions.length - 1];
            return (
              <section key={c.chip} className="dp-chip" aria-label={c.chip}>
                <h2>
                  {c.chip}
                  <span className="dp-quiet">
                    {shown.name}
                    {shown.speed ? ` · ${speedOf(shown.speed)}` : ""}
                  </span>
                  {sweeps && shown.tool && <span className="dp-quiet dp-by">Reported by: {shown.tool}</span>}
                </h2>
                <Path chip={c} version={shown} chosen={c === chip ? part.id : ""} onChoose={(id) => setChosen({ chip: c.chip, version: shown.name, part: id })} />
                <Versions chip={c} chosen={shown} part={c === chip ? part.id : ""} onChoose={(v, id) => setChosen({ chip: c.chip, version: v.name, part: id ?? v.tightest })} />
              </section>
            );
          })}
        </div>
        <About repo={repo} kernel={kernel.name} chip={chip} version={version} part={part} folder={told.folder} />
      </div>
    </div>
  );
}
