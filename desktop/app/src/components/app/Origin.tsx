import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { backend, message } from "@/lib/backend";
import { highlightLines } from "@/lib/highlight";
import { ago } from "@/lib/model";
import { withPlace } from "@/lib/places";
import { repoPath, useStore } from "@/lib/store";
import { Coloured } from "./CodeLines";
import { showUses, type Found } from "./CodeNav";

// Why some lines are there: what was asked for when they were written, what
// uses them, and which documents describe them (codenib/web/code_origin.py).

interface Wrote {
  sha: string;
  author: string;
  date: string;
  subject: string;
  uncommitted: boolean;
  agent?: string;
  task?: string;
  title?: string;
  /** What the person had asked the thread for, in their words. */
  said?: string;
  /** Issues and pull requests its commit names. */
  refs: number[];
  lines: number;
  line: number;
}

interface Answer {
  symbol: { name: string; leaf: string; kind: string; line: number; end_line: number } | null;
  origins: Wrote[];
  sessions: { key: string; agent: string; started: string; title: string }[];
  uses: {
    total: number;
    tests: number;
    precision: "exact" | "name" | "";
    /** So many definitions share the name that its uses are not told apart. */
    shared: number;
    column: number;
    places: { path: string; line: number; text: string; test: boolean }[];
  } | null;
  /** Past sessions are still being read: more may come. */
  reading: boolean;
  docs: { path: string; line: number; names: string; section: string; older: boolean }[];
}

/** Lines of a file as saved, and where they are in the window. */
export interface Asking {
  start: number;
  end: number;
  lines: string[];
  box: { left: number; top: number; bottom: number };
}

const tail = (path: string) => path.split("/").pop() ?? path;
const plural = (n: number, one: string) => `${n} ${one}${n === 1 ? "" : "s"}`;

/** How long it looks before it says that it does. */
const QUIET_MS = 250;

export function Origin({
  repo,
  file,
  at,
  checkout,
  asking,
  onOpen,
  onClose,
}: {
  repo: string;
  file: string;
  at: string;
  checkout?: string;
  asking: Asking;
  /** The thread that wrote them, or without one the file's history. */
  onOpen: (task: string | undefined, lines: string[]) => void;
  /** *back*: the editor takes the keys again. */
  onClose: (back: boolean) => void;
}) {
  const { data, repos, call, go } = useStore();
  const base = repoPath(data[repo], "");
  const remote = repos.find((r) => r.path === repo)?.remote;
  const ref = useRef<HTMLDivElement>(null);
  const [answer, setAnswer] = useState<Answer | null>(null);
  const [error, setError] = useState("");
  const [waiting, setWaiting] = useState(false);
  const [spot, setSpot] = useState<{ left: number; top: number } | null>(null);
  const close = useRef(onClose);
  close.current = onClose;

  useEffect(() => {
    if (base === null) return;
    let live = true;
    setAnswer(null);
    setError("");
    const timer = window.setTimeout(() => live && setWaiting(true), QUIET_MS);
    let again = 0;
    let turns = 0;
    const ask = () =>
      void call<Answer>(
        repo,
        "GET",
        withPlace(`${base}/origin?path=${encodeURIComponent(file)}&start=${asking.start}&end=${asking.end}`, at),
      )
        .then((got) => {
          if (!live) return;
          setAnswer(got);
          if (got.reading && turns++ < 20) again = window.setTimeout(ask, 1000);
        })
        .catch((e) => live && setError(message(e)));
    ask();
    return () => {
      live = false;
      window.clearTimeout(timer);
      window.clearTimeout(again);
    };
  }, [repo, base, file, at, asking, call]);

  const shown = !!answer || !!error || waiting;
  // Below the lines, or above them when there is more room there.
  useLayoutEffect(() => {
    const place = () => {
      const el = ref.current;
      if (!el) return;
      const { width, height } = el.getBoundingClientRect();
      const { left, top, bottom } = asking.box;
      const below = window.innerHeight - bottom - 18;
      setSpot({
        left: Math.max(12, Math.min(left, window.innerWidth - width - 12)),
        top: height <= below || below > top - 60 ? Math.max(48, Math.min(bottom + 6, window.innerHeight - height - 12)) : Math.max(48, top - height - 6),
      });
    };
    place();
    window.addEventListener("resize", place);
    return () => window.removeEventListener("resize", place);
  }, [asking, answer, error, shown]);
  const here = answer !== null;
  useEffect(() => {
    if (here) ref.current?.querySelector("button")?.focus({ preventScroll: true });
  }, [here]);

  useEffect(() => {
    const press = (e: MouseEvent) => {
      if (!(e.target instanceof Node) || !ref.current?.contains(e.target)) close.current(false);
    };
    const scroll = (e: Event) => {
      if (!(e.target instanceof Node) || !ref.current?.contains(e.target)) close.current(false);
    };
    // Before the editor, the page and its panes hear it.
    const key = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.preventDefault();
      e.stopPropagation();
      close.current(true);
    };
    window.addEventListener("mousedown", press);
    window.addEventListener("keydown", key, true);
    window.addEventListener("wheel", scroll, { capture: true, passive: true });
    return () => {
      window.removeEventListener("mousedown", press);
      window.removeEventListener("keydown", key, true);
      window.removeEventListener("wheel", scroll, { capture: true });
    };
  }, []);

  if (!shown) return null;
  const jump = (path: string, line: number) => {
    onClose(false);
    go({ kind: "files", repo, page: "", file: path, line, checkout });
  };
  const allUses = async () => {
    const symbol = answer?.symbol;
    if (!symbol || !answer.uses) return;
    onClose(false);
    const at_ = `path=${encodeURIComponent(file)}&line=${symbol.line}&column=${answer.uses.column}`;
    try {
      const { found } = await call<{ found: Found | null }>(
        repo,
        "GET",
        withPlace(`${base}/nav/at?${at_}&word=${encodeURIComponent(symbol.leaf)}`, at),
      );
      if (found) showUses({ repo, at, found });
    } catch (e) {
      toast.error(message(e));
    }
  };
  const uses = answer?.uses;
  const name = answer?.symbol?.name;
  return (
    <div
      ref={ref}
      className="origin"
      role="dialog"
      aria-label="Why these lines are here"
      style={spot ?? { visibility: "hidden", left: 0, top: 0 }}
      onKeyDown={(e) => {
        if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
        e.preventDefault();
        const rows = [...(ref.current?.querySelectorAll<HTMLElement>("button") ?? [])];
        const now = rows.indexOf(document.activeElement as HTMLElement);
        rows[Math.max(0, Math.min(rows.length - 1, now + (e.key === "ArrowDown" ? 1 : -1)))]?.focus();
      }}
    >
      {!answer && <p className="origin-none" role="status">{error || "Looking…"}</p>}
      {answer && (
        <>
          <section aria-label="What it was written for">
            <h3>Written for</h3>
            {answer.origins.map((o) => (
              <div key={o.sha + (o.task ?? "")} className="origin-by">
                <button
                  type="button"
                  className="origin-row is-said"
                  title={o.task ? "Open the thread where it was written" : "Open the file's history"}
                  onClick={() => {
                    onClose(false);
                    onOpen(o.task, asking.lines);
                  }}
                >
                  <span className="origin-words" data-said={o.said ? "yes" : undefined}>
                    {o.said || o.title || (o.uncommitted ? "Not committed yet" : o.subject)}
                  </span>
                </button>
                <p className="origin-who">
                  {[
                    o.agent || (o.uncommitted ? "You" : o.author),
                    o.uncommitted ? "not committed" : ago(o.date),
                    answer.origins.length > 1 ? plural(o.lines, "line") : "",
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                  {remote &&
                    o.refs.map((n) => (
                      <button
                        key={n}
                        type="button"
                        className="sb-link origin-ref"
                        title={`Open #${n} on GitHub`}
                        onClick={() => void backend.openExternal(`https://github.com/${remote}/issues/${n}`)}
                      >
                        #{n}
                      </button>
                    ))}
                </p>
              </div>
            ))}
            {!answer.origins.length && <p className="origin-none">Git does not track this file yet</p>}
          </section>
          {uses && (
            <section aria-label="What uses it">
              <h3>
                {uses.total ? `Used in ${plural(uses.total, "place")}` : "Uses"}
                {uses.tests > 0 && <span>{uses.tests === uses.total ? "all tests" : `${uses.tests} in tests`}</span>}
                {uses.total > 0 && uses.precision === "name" && <span>matched by name</span>}
              </h3>
              {uses.places.map((p) => (
                <button key={`${p.path}:${p.line}`} type="button" className="origin-row" title={`${p.path}:${p.line}`} onClick={() => jump(p.path, p.line)}>
                  <Coloured as="code" html={highlightLines(p.text, p.path)[0] ?? ""} />
                  <span className="origin-at mono">
                    {tail(p.path)}:{p.line}
                  </span>
                </button>
              ))}
              {uses.total > uses.places.length && uses.places.length > 0 && (
                <button type="button" className="origin-row is-more" onClick={() => void allUses()}>
                  Show all of them
                </button>
              )}
              {!uses.total && (
                <p className="origin-none">
                  {uses.shared
                    ? `${uses.shared} definitions share the name ${answer.symbol?.leaf}; its own uses show once the project is read`
                    : uses.precision === "exact"
                      ? `No other code uses ${name}`
                      : `No use of ${name} found by its name`}
                </p>
              )}
            </section>
          )}
          {answer.docs.length > 0 && (
            <section aria-label="Documents about it">
              <h3>{answer.docs[0].names ? "Described in" : "Docs that name this file"}</h3>
              {answer.docs.map((doc) => (
                <button key={doc.path} type="button" className="origin-row" title={`${doc.path}:${doc.line}`} onClick={() => jump(doc.path, doc.line)}>
                  <span className="origin-doc">
                    {tail(doc.path)}
                    {doc.section && <span> › {doc.section}</span>}
                  </span>
                  {doc.older && (
                    <span className="origin-at" title="This line was written before the code last changed: check that it still holds">
                      older than the code
                    </span>
                  )}
                </button>
              ))}
            </section>
          )}
          {/* Last: these may come a moment later, and move nothing above. */}
          {answer.sessions.length > 0 && (
            <section aria-label="Conversations about it">
              <h3>Talked about in</h3>
              {answer.sessions.map((s) => (
                <button
                  key={s.key}
                  type="button"
                  className="origin-row"
                  title="Open the file's history"
                  onClick={() => {
                    onClose(false);
                    onOpen(undefined, asking.lines);
                  }}
                >
                  <span className="origin-doc">{s.title}</span>
                  <span className="origin-at">
                    {s.agent} · {ago(s.started)}
                  </span>
                </button>
              ))}
            </section>
          )}
        </>
      )}
    </div>
  );
}
