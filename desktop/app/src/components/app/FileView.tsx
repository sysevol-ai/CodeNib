import { Code2, FileText, MessageSquarePlus, MoreHorizontal, Save, Search, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { toast } from "sonner";
import { ScrollArea } from "@/components/ui/scroll-area";
import { pick, showOnScreen } from "@/lib/agent";
import { message } from "@/lib/backend";
import { PAGE, WHOLE_LINES, cachedDocument, cachedText, fileKey, filePages, joinPages, pagePaths, rawPath, readDocument, readPages, readText, rememberText } from "@/lib/fileCache";
import type { OutlineItem } from "@/lib/outline";
import { ago } from "@/lib/model";
import { showSource, showsSource, takeWanted, wantTool, type LineTool } from "@/lib/docSource";
import { placeOf } from "@/lib/openFiles";
import { useShown, withPlace } from "@/lib/places";
import { repoPath, useStore } from "@/lib/store";
import { CODE_VIEW, flipCodeView, useCodeView } from "@/lib/codeView";
import { seekStep } from "@/lib/wrote";
import type { LineNote } from "./blame";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuShortcut, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { FileEditor, type EditorHandle, type LineComment } from "./FileEditor";
import { FileHistory } from "./History";
import { IconButton } from "./IconButton";
import { NotOpened } from "./NotOpened";
import { WroteMark } from "./WroteMark";
import { Markdown } from "./markdown";
import { useAnnotate } from "./WikiView";

interface BlameCommit {
  sha: string;
  author: string;
  date: string;
  subject: string;
  uncommitted: boolean;
  /** The agent that wrote it, and the thread it did so in. */
  agent?: string;
  task?: string;
  title?: string;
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
    const made = new Map<string, LineNote>();
    const at = (line: number) => blame.commits[shaOf.get(line) ?? ""];
    return {
      blame,
      /** The note at the end of a line. */
      note: (line: number): LineNote | null => {
        const c = at(line);
        if (!c) return null;
        const known = made.get(c.sha);
        if (known) return known;
        const who = c.agent || (c.uncommitted ? "You" : c.author);
        const in_ = c.title ? `\nIn the thread “${c.title}”` : "";
        const note: LineNote = {
          sha: c.sha,
          task: c.task,
          who,
          when: c.uncommitted ? "now" : ago(c.date),
          ...(c.uncommitted
            ? { text: `${who}, not committed`, title: `Not committed yet${in_}` }
            : { text: `${who}, ${longAgo(c.date)}`, title: `${c.subject}\n${c.author} · ${shortDay(c.date)} · ${c.sha.slice(0, 10)}${in_}` }),
        };
        made.set(c.sha, note);
        return note;
      },
    };
  }, [blame]);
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
  const [tries, setTries] = useState(0);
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
  }, [repo, file, at, !!api, tries]);
  if (error) return <NotOpened what="This picture" why={error} onAgain={() => setTries((n) => n + 1)} />;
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
      <figcaption className="mono">{size ? `${size.w} × ${size.h} · ${kb}` : kb}</figcaption>
    </figure>
  );
}

function MarkdownFile({ repo, file, at, checkout }: { repo: string; file: string; at: string; checkout?: string }) {
  const { data, call, go } = useStore();
  const d = data[repo];
  const path = repoPath(d, withPlace(`/files/markdown?path=${encodeURIComponent(file)}`, at));
  const [text, setText] = useState<string | null>(() => cachedDocument(repo, path) ?? null);
  const [error, setError] = useState("");
  const [tries, setTries] = useState(0);
  useEffect(() => {
    if (!path) return;
    let live = true;
    const kept = cachedDocument(repo, path);
    setText(kept ?? null);
    setError("");
    readDocument(call, repo, path)
      .then((markdown) => live && setText(markdown))
      .catch((e) => live && kept === undefined && setError(message(e)));
    return () => {
      live = false;
    };
    // Read again when the file or the Wiki's view of the tree changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [repo, file, at, !!path, d?.info?.id, tries]);
  if (error) return <NotOpened what="This document" why={error} onAgain={() => setTries((n) => n + 1)} />;
  if (text === null) return <p className="empty-wait">Reading {file.split("/").pop()}…</p>;
  return (
    <article className="article md-file">
      <Markdown whole text={text} repo={repo} at={at} onPage={(page) => go({ kind: "page", repo, page, checkout })} />
    </article>
  );
}

/** The file's text on disk: at once when it was read before, and again when
 *  something may have changed it. One that cannot be edited whole (too large,
 *  not UTF-8) is read a part at a time, to look at. */
function useText(repo: string, file: string, at: string, want: boolean) {
  const { data, call, repos } = useStore();
  // Read again when the service comes back (restarted, or updated on its
  // host): what failed against the old one may open now.
  const status = repos.find((r) => r.path === repo)?.status;
  const d = data[repo];
  const id = d?.info?.id ?? "";
  const base = id ? `/api/repos/${encodeURIComponent(id)}` : null;
  const path = base && want ? rawPath(base, file, at) : null;
  const [text, setText] = useState<string | null>(() => cachedText(repo, path) ?? null);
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
        if (!live || cachedText(repo, path) !== undefined) return;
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
  }, [repo, path, tree, working, asked, upTo, status]);
  const saved = useCallback((now: string) => (path && rememberText(repo, path, now), setText(now)), [repo, path]);
  const again = () => {
    setError("");
    setAsked((n) => n + 1);
  };
  return { text, part, error, again, saved, showMore: () => setUpTo((n) => n + 5 * PAGE) };
}

/** What the file defines, for the path bar: the class and function the
 *  cursor is in. */
function useOutline(repo: string, file: string, at: string, text: string | null) {
  const { data, call, repos } = useStore();
  const status = repos.find((r) => r.path === repo)?.status;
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
  }, [repo, file, at, text, path, call, status]);
  return items;
}

interface FileProps {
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
  /** It stands beside the file the window is about. */
  aside?: boolean;
}

/** How long the file before stays on screen while the next one is read. */
const HOLD_MS = 400;

/** The file asked for. One not read before takes a moment: the file before it
 *  stays until then, so the code and its line numbers never blink out. */
export function FileScreen(props: FileProps) {
  const { repo, file, line, checkout } = props;
  const { data, call } = useStore();
  const { at } = useShown(repo, checkout);
  const id = data[repo]?.info?.id;
  // A picture or a rendered document is not read as text.
  const asText = !PICTURE_FILE.test(file) && !(MARKDOWN_FILE.test(file) && line == null);
  const path = id && asText ? rawPath(`/api/repos/${encodeURIComponent(id)}`, file, at) : null;
  const key = `${repo}\0${checkout ?? ""}\0${file}`;
  const [ready, setReady] = useState(key);
  const last = useRef(props);
  const now = ready === key || !path || cachedText(repo, path) !== undefined || last.current.repo !== repo;
  useEffect(() => {
    if (now) last.current = props;
  });
  useEffect(() => {
    if (now || !path) return setReady(key);
    let live = true;
    const show = () => live && setReady(key);
    const timer = window.setTimeout(show, HOLD_MS);
    // A file that cannot be read whole says so in its own view.
    readText(call, repo, path).then(show, show);
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
  }, [now, key, path, repo, call]);
  const shown = now ? props : last.current;
  return (
    <FileView
      key={`${shown.repo}\0${shown.checkout ?? ""}\0${shown.file}`}
      {...shown}
      tools={props.tools}
      trail={props.trail}
    />
  );
}

/** What is asked of a file now and then: its history, and how code is shown. */
function FileMenu({ code, onSymbols, onReplace, history, onHistory, place, placeOpen, onPlace }: {
  code: boolean;
  onSymbols: () => void;
  /** Only for a file that can be written. */
  onReplace?: () => void;
  history: boolean;
  onHistory: () => void;
  place?: string;
  placeOpen: boolean;
  onPlace: () => void;
}) {
  const shows = useCodeView();
  // What a row opens takes the caret, once the menu has closed.
  const then = useRef<(() => void) | null>(null);
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button type="button" className="icon-tool" aria-label="More for this file" title="More for this file">
          <MoreHorizontal />
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent
        align="end"
        className="w-60"
        onCloseAutoFocus={(e) => {
          if (!then.current) return;
          // The caret goes where the row put it, not back to this key.
          e.preventDefault();
          then.current();
          then.current = null;
        }}
      >
        <DropdownMenuItem onSelect={onHistory}>{history ? "Hide history" : "History"}</DropdownMenuItem>
        {place && <DropdownMenuItem onSelect={onPlace}>{placeOpen ? `Hide this ${place}` : `About this ${place}`}</DropdownMenuItem>}
        {code && (
          <DropdownMenuItem onSelect={onSymbols}>
            Symbols<DropdownMenuShortcut>⌘J</DropdownMenuShortcut>
          </DropdownMenuItem>
        )}
        {code && onReplace && (
          <DropdownMenuItem onSelect={() => (then.current = onReplace)}>
            Replace…<DropdownMenuShortcut>⌥⌘F</DropdownMenuShortcut>
          </DropdownMenuItem>
        )}
        {code && <DropdownMenuSeparator />}
        {code && CODE_VIEW.map((x) => (
          <DropdownMenuItem key={x.what} onSelect={() => flipCodeView(x.what)}>
            {shows[x.what] ? x.on : x.off}
            {x.keys && <DropdownMenuShortcut>{x.keys}</DropdownMenuShortcut>}
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

/** The tools of the file in view, the same for code and for documents: a
 *  document has one more, to read it or see its source. */
export function FileTools({ reads, onReads, onFind, blame, onBlame, onComment, menu, children }: {
  /** A document as it reads; undefined for any other file. */
  reads?: boolean;
  onReads?: () => void;
  onFind: () => void;
  blame: boolean;
  onBlame: () => void;
  onComment: () => void;
  menu: ReactNode;
  children?: ReactNode;
}) {
  return (
    <>
      {children}
      {reads !== undefined && onReads && (
        <IconButton label={reads ? "Edit the source" : "Read it rendered"} on={!reads} onClick={onReads}>
          {reads ? <Code2 /> : <FileText />}
        </IconButton>
      )}
      <IconButton label="Find in this file" keys="⌘F" onClick={onFind}>
        <Search />
      </IconButton>
      <IconButton label="Who wrote each line" keys="⇧⌘B" on={blame} onClick={onBlame}>
        <WroteMark />
      </IconButton>
      <IconButton label="Comment on lines" onClick={onComment}>
        <MessageSquarePlus />
      </IconButton>
      {menu}
    </>
  );
}

const findInPage = () => window.dispatchEvent(new CustomEvent("codenib:find", { detail: "find" }));

/** The same tools over a document of the project as it reads. Those about its
 *  lines show its source. */
export function DocTools({ repo, file, checkout }: { repo: string; file: string; checkout?: string }) {
  const { go } = useStore();
  const shows = useCodeView();
  const source = (tool?: LineTool) => {
    showSource(placeOf(repo, checkout), file, true);
    if (tool) wantTool(tool);
    go({ kind: "files", repo, page: "", file, checkout });
  };
  return (
    <span className="file-tools">
      <FileTools
        reads
        onReads={() => source()}
        onFind={findInPage}
        blame={false}
        onBlame={() => {
          if (!shows.blame) flipCodeView("blame");
          source();
        }}
        onComment={() => source("comment")}
        menu={<FileMenu code={false} onSymbols={() => undefined} history={false} onHistory={() => source("history")} placeOpen={false} onPlace={() => undefined} />}
      />
    </span>
  );
}

/** A file: an editor that fills the window, with its tools as small icons at
 *  the end of its tabs; the path in the title bar lists its symbols. Markdown opens as it reads, a picture as itself. */
function FileView({ repo, file, line, checkout, tools, trail, banner, about, aside }: FileProps) {
  const { data, loadFiles, setPalette, refreshNotes, go } = useStore();
  const d = data[repo];
  const shown = useShown(repo, checkout);
  const { at } = shown;
  const annotate = useAnnotate(repo, at);
  const picture = PICTURE_FILE.test(file);
  const markdown = MARKDOWN_FILE.test(file);
  const where = placeOf(repo, checkout);
  const [asSource, setAsSource] = useState(() => showsSource(where, file));
  const rendered = markdown && !asSource && line == null;
  const { text, part, error, again, saved, showMore } = useText(repo, file, at, !picture);
  const disk = text ?? part?.text ?? null;
  const readOnly = shown.disk === null || text === null;
  const editor = useRef<EditorHandle>(null);
  const [changed, setChanged] = useState(false);
  const here = useRef(1);
  const [inside, setInside] = useState<OutlineItem[]>([]);
  // A tool pressed over the document as it reads is used once its lines show.
  const [wanted, setWanted] = useState(takeWanted);
  const [history, setHistory] = useState(wanted === "history");
  const shows = useCodeView();
  // A clone that cannot be read from here says so at once.
  const [aboutOpen, setAboutOpen] = useState(shown.unread);
  const coding = !picture && !rendered && disk !== null;
  const { blame, note } = useBlame(repo, file, at, coding ? text : null);
  const items = useOutline(repo, file, at, coding ? text : null);
  // The class and function the person is at, drawn again only as it changes.
  const place = useCallback(
    (line: number) => {
      here.current = line;
      const now = items.filter((i) => i.kind !== "value" && i.line <= line && i.end_line >= line).slice(-2);
      setInside((was) => (was.length === now.length && was.every((x, n) => x === now[n]) ? was : now));
    },
    [items],
  );
  useEffect(() => place(here.current), [place]);
  useEffect(() => {
    if (!coding || wanted !== "comment") return;
    setWanted(undefined);
    editor.current?.toggleComments();
  }, [coding, wanted]);
  /** A document as it reads, or its source. One of the project's documents
   *  reads as its page, with what is said about it beside. */
  const read = (on: boolean) => {
    showSource(where, file, !on);
    const doc = on && !checkout && !aside ? d?.tree?.docs?.find((x) => x.path === file) : undefined;
    if (doc) return go({ kind: "page", repo, page: doc.id });
    setAsSource(!on);
  };

  useEffect(() => {
    if (aside) return;
    showOnScreen({ repo, at, file });
    return () => showOnScreen(null);
  }, [repo, at, file, aside]);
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

  const showCommit = (sha: string) => {
    if (blame?.status !== "ready") return;
    const run = blame.runs.find((r) => r.sha.startsWith(sha) || sha.startsWith(r.sha));
    if (!run) return toast("None of this commit's lines are still in the file");
    if (rendered) read(false);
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
            {picture ? (
                <FileMenu
                  code={!picture && !rendered}
                  onSymbols={() => setPalette({ open: true, mode: "outline" })}
                  history={history}
                  onHistory={() => setHistory((x) => !x)}
                  place={about ? (shown.branch !== null ? "branch" : "worktree") : undefined}
                  placeOpen={aboutOpen}
                  onPlace={() => setAboutOpen((x) => !x)}
                />
            ) : (
              <FileTools
                reads={markdown ? rendered : undefined}
                onReads={() => read(!rendered)}
                onFind={() => (rendered ? findInPage() : editor.current?.find())}
                blame={!rendered && shows.blame}
                onBlame={() => {
                  if (!rendered || !shows.blame) flipCodeView("blame");
                  if (rendered) read(false);
                }}
                onComment={() => {
                  if (!rendered) return editor.current?.toggleComments();
                  setWanted("comment");
                  read(false);
                }}
                menu={
                <FileMenu
                  code={!picture && !rendered}
                  onSymbols={() => setPalette({ open: true, mode: "outline" })}
                  onReplace={readOnly ? undefined : () => editor.current?.replace()}
                  history={history}
                  onHistory={() => setHistory((x) => !x)}
                  place={about ? (shown.branch !== null ? "branch" : "worktree") : undefined}
                  placeOpen={aboutOpen}
                  onPlace={() => setAboutOpen((x) => !x)}
                />
                }
              />
            )}
          </>,
          tools,
        )}
      {trail &&
        coding &&
        createPortal(
          inside.map((i) => (
            <span
              key={`${i.name}:${i.line}`}
              className="crumb-symbol"
              data-kind={i.kind}
              // Drawn inside the path's button, but a click here is heard by
              // this view and never by that button.
              onClick={() => setPalette({ open: true, mode: "outline" })}
            >
              <span className="crumb-head">{i.head}</span> <span className="crumb-name">{i.name}</span>
            </span>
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
            checkout={checkout}
            line={line}
            onSaved={saved}
            onChanged={setChanged}
            onCursor={place}
            onPick={pick}
            onComments={sendComments}
            blame={note}
            onBlame={(n, l) => {
              if (!n.task) return setHistory(true);
              // The thread that wrote it, at the step that did.
              seekStep(n.task, { path: file, lines: [`+${(editor.current?.text() ?? "").split("\n")[l - 1] ?? ""}`] });
              go({ kind: "task", repo, task: n.task });
            }}
            onOrigin={(task, lines) => {
              if (!task) return setHistory(true);
              seekStep(task, { path: file, lines: lines.map((l) => `+${l}`) });
              go({ kind: "task", repo, task });
            }}
          />
        </>
      ) : (
        // Blank while it is read, which takes a moment: words would flash.
        error && <NotOpened what="This file" why={error} onAgain={again} />
      )}
    </div>
  );
}
