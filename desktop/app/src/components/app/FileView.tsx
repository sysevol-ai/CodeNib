import { Code2, ExternalLink, FileText, GitBranch, History, ListTree, MessageSquarePlus, Save, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { toast } from "sonner";
import { ScrollArea } from "@/components/ui/scroll-area";
import { pick, showOnScreen } from "@/lib/agent";
import { backend, message } from "@/lib/backend";
import { PAGE, WHOLE_LINES, cachedText, fileKey, filePages, joinPages, pagePaths, rawPath, readPages, readText, rememberText } from "@/lib/fileCache";
import type { OutlineItem } from "@/lib/outline";
import { useShown, withPlace } from "@/lib/places";
import { repoPath, useStore } from "@/lib/store";
import { FileEditor, type EditorHandle, type LineNote, type LineComment } from "./FileEditor";
import { FileHistory } from "./History";
import { IconButton } from "./IconButton";
import { Markdown } from "./markdown";
import { useAnnotate } from "./WikiView";

let editorName: Promise<string | null> | null = null;
/** The installed code editor's name, asked once. */
function useEditor(): string | null {
  const [name, setName] = useState<string | null>(null);
  useEffect(() => {
    editorName ??= backend.codeEditor().catch(() => null);
    void editorName.then(setName);
  }, []);
  return name;
}

/** Where a repository's file is: its full path, and the SSH host if on one. */
export function fileOnDisk(repo: string, file: string): { path: string; alias: string | null } {
  // A host's repository is "alias:/path"; one on this Mac is "/path".
  const remote = !repo.startsWith("/") && repo.includes(":/");
  const root = remote ? repo.slice(repo.indexOf(":") + 1) : repo;
  return { path: `${root.replace(/\/$/, "")}/${file}`, alias: remote ? repo.slice(0, repo.indexOf(":")) : null };
}

interface BlameCommit {
  sha: string;
  author: string;
  date: string;
  subject: string;
  uncommitted: boolean;
}

interface Blame {
  status: "ready" | "untracked" | "failed";
  error?: string;
  runs: { start: number; end: number; sha: string }[];
  commits: Record<string, BlameCommit>;
}

/** "Nov 28", or "Nov 28, 2025" for another year. */
function shortDay(iso: string): string {
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return "";
  const year = at.getFullYear() === new Date().getFullYear() ? undefined : "numeric";
  return at.toLocaleDateString(undefined, { month: "short", day: "numeric", year });
}

/** "3 days ago", "1 month ago": how old a line's last change is. */
function longAgo(iso: string): string {
  const then = Date.parse(iso);
  if (!Number.isFinite(then)) return "";
  const days = Math.floor((Date.now() - then) / 86_400_000);
  const say = (n: number, unit: string) => `${n} ${unit}${n === 1 ? "" : "s"} ago`;
  if (days < 1) return "today";
  if (days < 30) return say(days, "day");
  if (days < 365) return say(Math.floor(days / 30), "month");
  return say(Math.floor(days / 365), "year");
}

/** Who last changed each line of a file's text, as it is on disk. */
function useBlame(repo: string, file: string, at: string, text: string | null) {
  const { data, call } = useStore();
  const d = data[repo];
  const [blame, setBlame] = useState<Blame | null>(null);
  useEffect(() => {
    setBlame(null);
    const path = text !== null ? repoPath(d, withPlace(`/blame?path=${encodeURIComponent(file)}`, at)) : null;
    if (!path) return;
    let live = true;
    call<Blame>(repo, "GET", path)
      .then((b) => live && setBlame(b))
      .catch((e) => live && setBlame({ status: "failed", error: message(e), runs: [], commits: {} }));
    return () => {
      live = false;
    };
    // Ask again when the file's text changes, or where the Wiki is in git.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [repo, file, at, text, d?.info?.id, d?.info?.commit_short]);
  return useMemo(() => {
    if (!blame || blame.status !== "ready") return { blame };
    const shaOf = new Map<number, string>();
    for (const run of blame.runs) for (let n = run.start; n <= run.end; n++) shaOf.set(n, run.sha);
    const at = (line: number) => blame.commits[shaOf.get(line) ?? ""];
    return {
      blame,
      /** The note at the end of a line. */
      note: (line: number): LineNote | null => {
        const c = at(line);
        if (!c) return null;
        if (c.uncommitted) return { text: "You, not committed" };
        return {
          text: `${c.author}, ${longAgo(c.date)}`,
          title: `${c.subject}\n${shortDay(c.date)} · ${c.sha.slice(0, 10)}`,
        };
      },
    };
  }, [blame]);
}

interface Definition {
  name: string;
  kind: string;
  file: string;
  line: number;
}

const MARKDOWN_FILE = /\.(md|mdx|markdown)$/i;

/** A picture opens as itself, not as its bytes read as text. The service
 *  serves these kinds (up to 8 MB) for pages and Markdown files too. */
const PICTURE_FILE = /\.(png|jpe?g|gif|webp|svg|avif|bmp)$/i;
const pictures = new Map<string, Promise<{ url: string; bytes: number }>>();

function PictureFile({ repo, file, at }: { repo: string; file: string; at: string }) {
  const { data, call } = useStore();
  const d = data[repo];
  const api = repoPath(d, withPlace(`/files/image?path=${encodeURIComponent(file)}`, at));
  const [shown, setShown] = useState<{ url: string; bytes: number } | null>(null);
  const [size, setSize] = useState<{ w: number; h: number } | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!api) return;
    const key = `${repo}\0${at}\0${file}`;
    let made = pictures.get(key);
    if (!made) {
      made = call<{ type: string; data: string }>(repo, "GET", api).then((r) => ({
        url: `data:${r.type};base64,${r.data}`,
        bytes: Math.floor((r.data.length * 3) / 4),
      }));
      pictures.set(key, made);
      made.catch(() => pictures.delete(key));
      // Keep the last few pictures, not every one ever opened.
      if (pictures.size > 12) pictures.delete(pictures.keys().next().value!);
    }
    let live = true;
    setError("");
    made.then((p) => live && setShown(p)).catch((e) => live && setError(message(e)));
    return () => {
      live = false;
    };
    // The file names the picture; the API path only changes with the service.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [repo, file, at, !!api]);
  if (error) return <p className="file-error">{error}</p>;
  const kb = shown ? (shown.bytes < 1024 ? `${shown.bytes} B` : `${Math.round(shown.bytes / 1024)} KB`) : "";
  return (
    <figure className="file-picture">
      <div className="file-picture-frame">
        {shown ? (
          <img
            src={shown.url}
            alt={file.split("/").pop()}
            onLoad={(e) => setSize({ w: e.currentTarget.naturalWidth, h: e.currentTarget.naturalHeight })}
          />
        ) : (
          <span className="file-picture-wait" aria-label="Reading the picture" />
        )}
      </div>
      <figcaption className="file-note-where mono">{size ? `${size.w} × ${size.h} · ${kb}` : kb}</figcaption>
    </figure>
  );
}

function MarkdownFile({ repo, file, at, checkout }: { repo: string; file: string; at: string; checkout?: string }) {
  const { data, call, go } = useStore();
  const d = data[repo];
  const [text, setText] = useState<string | null>(null);
  const [error, setError] = useState("");
  const path = repoPath(d, withPlace(`/files/markdown?path=${encodeURIComponent(file)}`, at));
  useEffect(() => {
    if (!path) return;
    let live = true;
    setText(null);
    setError("");
    call<{ markdown: string }>(repo, "GET", path)
      .then((r) => live && setText(r.markdown))
      .catch((e) => live && setError(message(e)));
    return () => {
      live = false;
    };
    // Read again when the file or the Wiki's view of the tree changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [repo, file, at, !!path, d?.info?.id]);
  if (error) return <p className="file-error">{error}</p>;
  if (text === null) return <p className="file-note-where">Reading {file.split("/").pop()}…</p>;
  return (
    <article className="article md-file">
      <Markdown text={text} repo={repo} at={at} onPage={(page) => go({ kind: "page", repo, page, checkout })} />
    </article>
  );
}

/** The file's text on disk: at once when it was read before, and again when
 *  something may have changed it. One that cannot be edited whole (too large,
 *  not UTF-8) is read a part at a time, to look at. */
function useText(repo: string, file: string, at: string, want: boolean) {
  const { data, call } = useStore();
  const d = data[repo];
  const id = d?.info?.id ?? "";
  const base = id ? `/api/repos/${encodeURIComponent(id)}` : null;
  const path = base && want ? rawPath(base, file, at) : null;
  const [text, setText] = useState<string | null>(() => cachedText(path) ?? null);
  const [part, setPart] = useState<{ text: string; why: string; more: boolean } | null>(null);
  const [error, setError] = useState("");
  const [upTo, setUpTo] = useState(WHOLE_LINES);
  const tree = d?.notes?.worktree?.state;
  const working = d?.notes?.tasks.filter((t) => t.status === "running").length;
  const [asked, setAsked] = useState(0);
  useEffect(() => {
    const again = () => setAsked((n) => n + 1);
    window.addEventListener("focus", again);
    return () => window.removeEventListener("focus", again);
  }, []);
  useEffect(() => {
    if (!path || !base) return;
    let live = true;
    readText(call, repo, path)
      .then((content) => {
        if (!live) return;
        setPart(null);
        setError("");
        setText(content);
      })
      .catch(async (e) => {
        if (!live || cachedText(path) !== undefined) return;
        const key = fileKey(repo, file, id, at);
        const pages = await readPages(call, repo, filePages(key), pagePaths(base, file, upTo, at), false);
        if (!live) return;
        const joined = joinPages(pages);
        if (joined) setPart({ text: joined.content, why: message(e), more: joined.end_line >= upTo });
        else setError(message(e));
      });
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, tree, working, asked, upTo]);
  const saved = useCallback((now: string) => (path && rememberText(path, now), setText(now)), [path]);
  return { text, part, error, saved, showMore: () => setUpTo((n) => n + 5 * PAGE) };
}

/** What the file defines, for the path bar: the class and function the
 *  cursor is in. */
function useOutline(repo: string, file: string, at: string, text: string | null) {
  const { data, call } = useStore();
  const path = repoPath(data[repo], "/files/outline");
  const [items, setItems] = useState<OutlineItem[]>([]);
  useEffect(() => {
    if (!path || text === null || MARKDOWN_FILE.test(file)) return;
    let live = true;
    call<{ available: boolean; items: OutlineItem[] }>(repo, "POST", path, { path: file, at })
      .then((r) => live && setItems(r.available ? r.items : []))
      .catch(() => live && setItems([]));
    return () => {
      live = false;
    };
  }, [repo, file, at, text, path, call]);
  return items;
}

/** A file: an editor that fills the window, with its tools as small icons on
 *  the path bar. Markdown opens as it reads, a picture as itself. */
export function FileView({
  repo,
  file,
  line,
  checkout,
  tools,
  trail,
  banner,
  about,
}: {
  repo: string;
  file: string;
  line?: number;
  /** The worktree or branch it is read from; absent for the Wiki source. */
  checkout?: string;
  /** Where its tools and the cursor's symbol go, on the path bar. */
  tools: HTMLElement | null;
  trail: HTMLElement | null;
  /** What stands above the code: the task whose worktree this is. */
  banner?: ReactNode;
  /** What the worktree or branch says of itself, behind an icon. */
  about?: ReactNode;
}) {
  const { data, call, go, loadFiles, setPalette, refreshNotes } = useStore();
  const d = data[repo];
  const shown = useShown(repo, checkout);
  const { at } = shown;
  const annotate = useAnnotate(repo, at);
  const editorApp = useEditor();
  const picture = PICTURE_FILE.test(file);
  const markdown = MARKDOWN_FILE.test(file);
  const [asSource, setAsSource] = useState(false);
  const rendered = markdown && !asSource && line == null;
  const { text, part, error, saved, showMore } = useText(repo, file, at, !picture);
  const disk = text ?? part?.text ?? null;
  const readOnly = shown.disk === null || text === null;
  const editor = useRef<EditorHandle>(null);
  const [changed, setChanged] = useState(false);
  const [cursor, setCursor] = useState(1);
  const [history, setHistory] = useState(false);
  // A clone that cannot be read from here says so at once.
  const [aboutOpen, setAboutOpen] = useState(shown.unread);
  const coding = !picture && !rendered && disk !== null;
  const { blame, note } = useBlame(repo, file, at, coding ? text : null);
  const items = useOutline(repo, file, at, coding ? text : null);
  const inside = items.filter((i) => i.kind !== "value" && i.line <= cursor && i.end_line >= cursor);

  useEffect(() => {
    showOnScreen({ repo, at, file });
    return () => showOnScreen(null);
  }, [repo, at, file]);
  useEffect(() => {
    if (!d?.files) void loadFiles(repo);
  }, [d?.files, loadFiles, repo]);
  /** Comments typed on lines: one request with all of them, or a note each. */
  const sendComments = async (comments: LineComment[], want: "send" | "note") => {
    const on = (a: LineComment, b: LineComment, quote: string) => ({
      path: file,
      start_line: a.line,
      end_line: b.line,
      quote: quote.slice(0, 400),
    });
    if (want === "note") {
      for (const c of comments) await annotate("note", c.text, on(c, c, c.quote));
      toast(`Saved ${comments.length} ${comments.length === 1 ? "note" : "notes"}`);
    } else {
      const said = comments.map((c) => `Line ${c.line} (\`${c.quote.trim().slice(0, 80)}\`): ${c.text}`).join("\n");
      const quote = comments.map((c) => c.quote).join("\n");
      await annotate("ask", `Comments on ${file}:\n${said}`, on(comments[0], comments[comments.length - 1], quote));
      toast(`Sent ${comments.length} ${comments.length === 1 ? "comment" : "comments"}`);
    }
    await refreshNotes(repo);
  };

  // ⌘-click on a name: where it is defined, from the symbol graph.
  const [choices, setChoices] = useState<{ word: string; found: Definition[] } | null>(null);
  const jump = (to: Definition) => {
    setChoices(null);
    go({ kind: "files", repo, page: "", file: to.file, line: to.line, checkout });
  };
  const goToDefinition = async (word: string) => {
    const path = repoPath(d, withPlace(`/symbols?q=${encodeURIComponent(word)}&limit=20`, at));
    if (!path) return;
    try {
      const r = await call<{ available: boolean; symbols: Definition[] }>(repo, "GET", path);
      if (!r.available) return toast("This repository has no symbol graph yet");
      // Names come as "Class.method()": compare the last part, without "()".
      const leaf = (name: string) => name.replace(/\(.*\)$/, "").split(/\.|::/).pop();
      const found = r.symbols.filter((s) => leaf(s.name) === word);
      if (found.length === 0) return toast(`No definition of ${word} in the index`);
      if (found.length === 1) return jump(found[0]);
      setChoices({ word, found: found.slice(0, 8) });
    } catch (e) {
      toast.error(message(e));
    }
  };

  const showCommit = (sha: string) => {
    if (blame?.status !== "ready") return;
    const run = blame.runs.find((r) => r.sha.startsWith(sha) || sha.startsWith(r.sha));
    if (!run) return toast("None of this commit's lines are still in the file");
    setAsSource(true);
    editor.current?.goTo(run.start);
  };
  return (
    <div className="file-pane">
      {tools &&
        createPortal(
          <>
            {changed && (
              <IconButton label="Save" keys="⌘S" className="is-unsaved" onClick={() => editor.current?.save()}>
                <Save />
              </IconButton>
            )}
            {markdown && (
              <IconButton
                label={rendered ? "Edit the source" : "Read it rendered"}
                on={!rendered}
                onClick={() => setAsSource(rendered)}
              >
                {rendered ? <Code2 /> : <FileText />}
              </IconButton>
            )}
            {coding && (
              <>
                <IconButton label="Symbols" keys="⌘J" onClick={() => setPalette({ open: true, mode: "outline" })}>
                  <ListTree />
                </IconButton>
                <IconButton label="Comment on lines" onClick={() => editor.current?.toggleComments()}>
                  <MessageSquarePlus />
                </IconButton>
              </>
            )}
            {about && (
              <IconButton
                label={shown.branch !== null ? "This branch" : "This worktree"}
                on={aboutOpen}
                onClick={() => setAboutOpen((x) => !x)}
              >
                <GitBranch />
              </IconButton>
            )}
            <IconButton label="History" on={history} onClick={() => setHistory((x) => !x)}>
              <History />
            </IconButton>
            {shown.disk && editorApp && (
              <IconButton
                label={`Open in ${editorApp}`}
                onClick={() => {
                  const { path, alias } = fileOnDisk(shown.disk!, file);
                  backend.openInEditor(path, cursor, alias).catch((e) => toast.error(message(e)));
                }}
              >
                <ExternalLink />
              </IconButton>
            )}
          </>,
          tools,
        )}
      {trail &&
        coding &&
        createPortal(
          inside.slice(-2).map((i) => (
            <button
              key={`${i.name}:${i.line}`}
              type="button"
              className="crumb-pick crumb-symbol"
              data-kind={i.kind}
              title="Symbols (⌘J)"
              onClick={() => setPalette({ open: true, mode: "outline" })}
            >
              <span className="crumb-head">{i.head}</span> {i.name}
            </button>
          )),
          trail,
        )}
      {banner}
      {aboutOpen && about}
      {history && (
        <div className="file-drawer">
          <FileHistory repo={repo} file={file} at={at} bare onCommit={showCommit} />
          <IconButton label="Close" onClick={() => setHistory(false)}>
            <X />
          </IconButton>
        </div>
      )}
      {choices && (
        <div className="def-choices" role="dialog" aria-label={`Definitions of ${choices.word}`}>
          <header>
            <span>
              {choices.found.length} definitions of <span className="mono">{choices.word}</span>
            </span>
            <button type="button" className="blame-clear" onClick={() => setChoices(null)} aria-label="Close">
              <X />
            </button>
          </header>
          {choices.found.map((c) => (
            <button key={`${c.file}:${c.line}`} type="button" className="def-choice" onClick={() => jump(c)}>
              <span className="mono">{c.name}</span>
              <span className="def-where mono">
                {c.file}:{c.line}
              </span>
            </button>
          ))}
        </div>
      )}
      {picture || rendered ? (
        <ScrollArea className="main-scroll">
          <div className="view file-view">
            {picture ? (
              <PictureFile repo={repo} file={file} at={at} />
            ) : (
              <MarkdownFile repo={repo} file={file} at={at} checkout={checkout} />
            )}
          </div>
        </ScrollArea>
      ) : disk !== null ? (
        <>
          {part && (
            <div className="fe-strip" role="status">
              <span>Read-only: {part.why}</span>
              {part.more && (
                <button type="button" onClick={showMore}>
                  Show more lines
                </button>
              )}
            </div>
          )}
          <FileEditor
            ref={editor}
            repo={repo}
            file={file}
            at={at}
            disk={disk}
            readOnly={readOnly}
            line={line}
            onSaved={saved}
            onChanged={setChanged}
            onCursor={setCursor}
            onPick={pick}
            onName={(word) => void goToDefinition(word)}
            onComments={sendComments}
            blame={note}
          />
        </>
      ) : (
        <p className="file-wait">{error || ""}</p>
      )}
    </div>
  );
}
