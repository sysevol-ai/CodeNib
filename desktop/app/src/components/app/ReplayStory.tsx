import { ChevronRight, FileText } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useCut } from "@/hooks/use-box";
import { message } from "@/lib/backend";
import { ago } from "@/lib/model";
import { titled, type Asked, type Step } from "@/lib/replay";
import { useStore } from "@/lib/store";
import { RecordDialog } from "./History";
import { IconButton } from "./IconButton";
import { Quoted } from "./markdown";
import { Near } from "./Near";
import { HunkDiff } from "./ReviewView";

// What stands beside the field in the time machine. For a commit: the words
// that led to it, what the agent answered, and every file it changed. For one
// file: each change to it, with the words behind that one.

interface FileChange {
  path: string;
  wrote: number;
  gone: number;
  /** Why its lines are not here. */
  left?: "made" | "binary" | "long";
  hunks: { line: number; was: number; lines: string[] }[];
}

const kept = new Map<string, Promise<{ files: FileChange[] }>>();

/** What a commit changed, in all its files or in one. */
function useChange(repo: string, base: string | null, sha: string | undefined, path = "") {
  const { call } = useStore();
  const [got, setGot] = useState<{ key: string; files: FileChange[]; error?: string } | null>(null);
  const key = `${repo} ${sha} ${path}`;
  useEffect(() => {
    if (!sha || !base) return;
    let live = true;
    // Drawn along quickly, only the commit rested on is asked for.
    const timer = window.setTimeout(
      () => {
        let asked = kept.get(key);
        if (!asked) {
          asked = call<{ files: FileChange[] }>(repo, "GET", `${base}/commit?sha=${sha}${path ? `&path=${encodeURIComponent(path)}` : ""}`);
          kept.set(key, asked);
          if (kept.size > 200) kept.delete(kept.keys().next().value!);
          asked.catch(() => kept.delete(key));
        }
        asked.then((of) => live && setGot({ key, files: of.files })).catch((e) => live && setGot({ key, files: [], error: message(e) }));
      },
      kept.has(key) ? 0 : 90,
    );
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
  }, [repo, base, sha, path, call, key]);
  return { files: got?.files ?? [], error: got?.error, current: got?.key === key };
}

export function Counts({ wrote, gone }: { wrote: number; gone: number }) {
  if (!wrote && !gone) return null;
  return (
    <span className="rp-count">
      {wrote > 0 && <span className="is-add">+{wrote.toLocaleString()}</span>} {gone > 0 && <span className="is-del">−{gone.toLocaleString()}</span>}
    </span>
  );
}

/** A path whose folders give way before its name does. */
function PathName({ path }: { path: string }) {
  const at = path.lastIndexOf("/") + 1;
  return (
    <span className="mono" title={path}>
      <span className="rp-folder">{path.slice(0, at)}</span>
      <span className="rp-name">{path.slice(at)}</span>
    </span>
  );
}

const prose = /\.(md|rst|txt)$/;
/** Code first, then what is written about it, then what tools made. */
const rank = (f: FileChange) => (f.left === "made" || f.left === "binary" ? 2 : prose.test(f.path) ? 1 : 0);
const LEFT = { made: "Written by a tool", binary: "Not text", long: "A long change" };

/** One thing the person said, and what the agent answered; only the answer
 *  where the page's title is what they said (*inTitle*). */
function Exchange({ repo, asked, inTitle }: { repo: string; asked: Asked; inTitle: boolean }) {
  const { go } = useStore();
  const [whole, setWhole] = useState(false);
  const [record, setRecord] = useState<string | null>(null);
  const { talk, ask, lines } = asked;
  const [words, answer] = [useRef<HTMLParagraphElement>(null), useRef<HTMLParagraphElement>(null)];
  const cut = [useCut(words, ask.text, whole), useCut(answer, ask.answer, whole)].includes(true);
  return (
    <div className="rp-ask">
      <p className="rp-who">
        <span>You to {talk.agent}</span>
        <time dateTime={ask.at} title={new Date(ask.at).toLocaleString()}>
          {ago(ask.at)}
        </time>
        {lines > 0 && <span>{lines === 1 ? "1 line" : `${lines.toLocaleString()} lines`} of this</span>}
        <button type="button" className="sb-link" onClick={() => (talk.task ? go({ kind: "task", repo, task: talk.task }) : setRecord(talk.key))}>
          Open the {talk.task ? "thread" : "session"}
        </button>
      </p>
      {!inTitle && (
        <p ref={words} className="rp-said" data-whole={whole || undefined}>
          <Quoted text={ask.text} />
        </p>
      )}
      {ask.answer && (
        <p ref={answer} className="rp-answer" data-whole={whole || undefined}>
          <Quoted text={ask.answer} />
        </p>
      )}
      {cut && (
        <button type="button" className="sb-link rp-more" onClick={() => setWhole(!whole)}>
          {whole ? "Show less" : "Show all"}
        </button>
      )}
      <RecordDialog repo={repo} recordKey={record} onClose={() => setRecord(null)} />
    </div>
  );
}

function Hunks({ file }: { file: FileChange }) {
  return file.hunks.map((h) => (
    <HunkDiff
      key={`${h.line} ${h.was}`}
      bare
      hunk={{
        path: file.path,
        header: `@@ -${h.was} +${h.line} @@`,
        lines: h.lines,
      }}
    />
  ));
}

/** One file of the change, whole. */
function ChangedFile({ repo, base, sha, file, first }: { repo: string; base: string | null; sha: string; file: FileChange; first: boolean }) {
  const { go } = useStore();
  const [open, setOpen] = useState(!file.left);
  // One left out of the whole answer is asked for by itself.
  const alone = useChange(repo, base, open && file.left && file.left !== "binary" ? sha : undefined, file.path);
  const shown = file.left ? alone.files[0] : file;
  const rows = file.hunks.reduce((sum, h) => sum + h.lines.length, 0);
  return (
    <section className="rp-file" data-open={open || undefined}>
      <header className="rp-file-head">
        <button type="button" className="rp-file-name" aria-expanded={open} disabled={file.left === "binary"} onClick={() => setOpen(!open)}>
          <ChevronRight aria-hidden="true" />
          <PathName path={file.path} />
          {file.left && !open && <span className="rp-left">{LEFT[file.left]}</span>}
          <Counts wrote={file.wrote} gone={file.gone} />
        </button>
        <IconButton label="Open the file as it is now" onClick={() => go({ kind: "files", repo, page: "", file: file.path })}>
          <FileText />
        </IconButton>
      </header>
      {open &&
        (shown?.hunks.length ? (
          <Near now={first} height={Math.max(rows, 4) * 20}>
            {() => <Hunks file={shown} />}
          </Near>
        ) : (
          <p className="rp-none">{file.left && !alone.current ? "Reading…" : alone.error || "Only its mode or its name changed."}</p>
        ))}
    </section>
  );
}

/** A commit: who asked for it, and all it changed. */
export function CommitStory({ repo, base, step, asks, said }: { repo: string; base: string | null; step: Step; asks: Asked[]; said: boolean }) {
  const { files, error, current } = useChange(repo, base, step.sha);
  const top = useRef<HTMLElement>(null);
  useEffect(() => {
    top.current?.scrollTo({ top: 0 });
  }, [step.sha]);
  const order = [...files].sort((a, b) => rank(a) - rank(b) || b.wrote + b.gone - a.wrote - a.gone);
  return (
    <aside className="rp-story" ref={top} aria-label="What was asked, and what changed" data-behind={!current || undefined}>
      {asks.map((a) => (
        <Exchange key={`${a.talk.key} ${a.ask.at}`} repo={repo} asked={a} inTitle={said && asks.length === 1} />
      ))}
      {!asks.length && step.body && <p className="rp-body">{step.body}</p>}
      {error ? (
        <p className="rp-none">{error}</p>
      ) : (
        <>
          {order.length > 0 && (
            <h2 className="rp-files">{order.length === 1 ? "1 file changed" : `${order.length} files changed`}</h2>
          )}
          {order.map((f, i) => (
            <ChangedFile key={`${step.sha} ${f.path}`} repo={repo} base={base} sha={step.sha} file={f} first={i === 0} />
          ))}
          {current && !order.length && <p className="rp-none">This commit joined two lines of work and changed nothing itself.</p>}
        </>
      )}
    </aside>
  );
}

/** One file: every change to it in the time played, the newest first, and the
 *  one it stands at open. */
export function FileStory({
  repo,
  base,
  path,
  steps,
  stops,
  at,
  step,
  asksOf,
  onStep,
}: {
  repo: string;
  base: string | null;
  path: string;
  steps: Step[];
  stops: number[];
  /** The change it has at the step shown, one of *stops*. */
  at: number;
  step: number;
  asksOf: (step: number) => Asked[];
  onStep: (step: number) => void;
}) {
  const { go } = useStore();
  const { files, error, current } = useChange(repo, base, steps[at]?.sha, path);
  const here = useRef<HTMLLIElement>(null);
  useEffect(() => {
    here.current?.scrollIntoView({ block: "nearest" });
  }, [at, path]);
  return (
    <aside className="rp-story" aria-label={`The story of ${path}`}>
      <header className="rp-file-head is-story">
        <PathName path={path} />
        <IconButton label="Open the file as it is now" onClick={() => go({ kind: "files", repo, page: "", file: path })}>
          <FileText />
        </IconButton>
      </header>
      <p className="rp-none">
        {stops.length === 1 ? "Changed once" : `Changed ${stops.length} times`} in these {steps.length} commits
        {at < step ? ", last before the one shown" : at > step ? ", first after the one shown" : ""}
      </p>
      <ol className="rp-changes">
        {[...stops].reverse().map((n) => {
          const s = steps[n];
          const asks = asksOf(n);
          const said = s.said ?? asks[asks.length - 1]?.ask.text;
          const open = n === at;
          return (
            <li key={s.sha} ref={open ? here : undefined} data-open={open || undefined}>
              <button type="button" className="rp-change" aria-expanded={open} onClick={() => onStep(n)}>
                <span className="rp-change-words">{said || titled(s.subject).words}</span>
                <span className="rp-who">
                  {said && <span className="rp-change-title">{titled(s.subject).words}</span>}
                  <span>{s.agent ?? s.author}</span>
                  <time dateTime={s.date}>{ago(s.date)}</time>
                </span>
              </button>
              {open && (
                <div className="rp-change-in" data-behind={!current || undefined}>
                  {error && <p className="rp-none">{error}</p>}
                  {files.map((f) => (
                    <Hunks key={f.path} file={f} />
                  ))}
                </div>
              )}
            </li>
          );
        })}
      </ol>
    </aside>
  );
}
