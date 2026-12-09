import { BookOpen, Code2, ExternalLink, FileText, GitCommitHorizontal, MessageSquareText, PencilLine, RefreshCw, TextCursorInput, X } from "lucide-react";
import { Fragment, useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { backend, message } from "@/lib/backend";
import { fileThreadRoots, taskNeed, type Source } from "@/lib/model";
import { repoPath, useStore } from "@/lib/store";
import { cn } from "@/lib/utils";
import { CodeLines } from "./CodeLines";
import { FileEditor, type Draft, type LineComment } from "./FileEditor";
import { Composer, NoteThread, threadsOf, useAnnotate } from "./WikiView";
import { FileHistory } from "./History";
import {
  PAGE,
  WHOLE_LINES,
  cachedSource,
  fileKey,
  filePages,
  forgetFile,
  fresh,
  joinPages,
  pagePaths,
  readPages,
  touchFile,
} from "@/lib/fileCache";
import { Markdown } from "./markdown";

/** The line a node of the code sits on, from its row's number. */
function lineOf(node: Node | null): number | null {
  const el = node instanceof Element ? node : node?.parentElement;
  const row = el?.closest(".code-row");
  const n = Number(row?.querySelector(".code-n")?.textContent?.trim());
  return Number.isFinite(n) && n > 0 ? n : null;
}

/** Ask about, or change, the selected lines of a file — or the whole file —
 *  from the code itself. Near requests join one open change (see routing). */
function FileAsk({
  repo,
  file,
  pick,
  onEdit,
  asking = null,
}: {
  repo: string;
  file: string;
  pick: Pick | null;
  onEdit?: () => void;
  /** Open with the question box ready, as when asked from the editor. */
  asking?: "ask" | "change" | null;
}) {
  const annotate = useAnnotate(repo);
  const [kind, setKind] = useState<"ask" | "change" | null>(asking);
  const lines = pick ? (pick.start === pick.end ? `line ${pick.start}` : `lines ${pick.start}–${pick.end}`) : "this file";
  return (
    <div className="file-ask">
      {kind ? (
        <Composer
          kind={kind}
          onClose={() => setKind(null)}
          onSend={async (text, agent) => {
            await annotate(
              kind,
              text,
              pick
                ? { path: file, start_line: pick.start, end_line: pick.end, quote: pick.quote.slice(0, 400) }
                : { path: file },
              undefined,
              agent,
            );
            toast(kind === "ask" ? "Asked. The answer arrives in the Inbox." : "Sent. Review the change from the Inbox.");
          }}
        />
      ) : (
        <>
          <span className="file-ask-what">{pick ? `Selected ${lines}` : "Select lines to ask about them, or"}</span>
          <Button size="sm" variant="outline" onClick={() => setKind("ask")}>
            <MessageSquareText /> Ask about {lines}
          </Button>
          {pick && onEdit && (
            <Button size="sm" variant="outline" onClick={onEdit} title="Edit these lines yourself, here">
              <TextCursorInput /> Edit {lines}
            </Button>
          )}
          <Button size="sm" onClick={() => setKind("change")}>
            <PencilLine /> Have the agent change {lines}
          </Button>
          <OpenInEditor repo={repo} file={file} line={pick?.start} />
        </>
      )}
    </div>
  );
}

interface Pick {
  start: number;
  end: number;
  quote: string;
}

/** Edit selected lines in place, as in an editor: Apply writes them to the
 *  file on disk (⌘S); "Send to the agent" asks the agent to make the edit,
 *  with the person's note (⌘↩). */
function LineEditor({
  repo,
  file,
  pick,
  original,
  onDone,
  onApplied,
}: {
  repo: string;
  file: string;
  pick: Pick;
  original: string;
  onDone: () => void;
  onApplied: (text: string) => void;
}) {
  const { data, call, taskAgent } = useStore();
  const annotate = useAnnotate(repo);
  const [text, setText] = useState(original);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const lines = pick.start === pick.end ? `line ${pick.start}` : `lines ${pick.start}–${pick.end}`;
  const changed = text !== original;
  const apply = async () => {
    const path = repoPath(data[repo], "/files/edit");
    if (!path || busy || !changed) return;
    setBusy(true);
    try {
      await call(repo, "POST", path, { path: file, start_line: pick.start, end_line: pick.end, expect: original, text });
      onApplied(text);
      toast(`Saved ${lines} of ${file.split("/").pop()}`);
      onDone();
    } catch (e) {
      toast.error(message(e));
    } finally {
      setBusy(false);
    }
  };
  const send = async () => {
    if (busy || (!changed && !note.trim())) return;
    setBusy(true);
    try {
      const ask = [
        note.trim() || `Make this edit to ${lines}.`,
        changed ? `\nThe edit I want for ${lines}:\n\n\`\`\`\n${text}\n\`\`\`` : "",
      ].join("\n");
      await annotate(
        "change",
        ask,
        { path: file, start_line: pick.start, end_line: pick.end, quote: original.slice(0, 400) },
        undefined,
        taskAgent,
      );
      toast("Sent. Review the change from the Inbox.");
      onDone();
    } catch (e) {
      toast.error(message(e));
    } finally {
      setBusy(false);
    }
  };
  const keys = (e: React.KeyboardEvent) => {
    if (e.key === "Escape") {
      e.preventDefault();
      onDone();
    } else if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s") {
      e.preventDefault();
      void apply();
    } else if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
      e.preventDefault();
      void send();
    }
  };
  return (
    <div className="line-editor" onKeyDown={keys}>
      <div className="le-head">Editing {lines}</div>
      <textarea
        className="le-code mono"
        value={text}
        spellCheck={false}
        autoFocus
        rows={Math.min(24, Math.max(2, text.split("\n").length + 1))}
        onChange={(e) => setText(e.target.value)}
      />
      <input
        className="le-note"
        placeholder="Add a note for the agent (optional)"
        value={note}
        onChange={(e) => setNote(e.target.value)}
      />
      <div className="le-acts">
        <Button size="sm" variant="ghost" onClick={onDone} disabled={busy}>
          Cancel
        </Button>
        <Button size="sm" variant="outline" onClick={() => void send()} disabled={busy || (!changed && !note.trim())}>
          Send to the agent <kbd className="le-kbd">⌘↩</kbd>
        </Button>
        <Button size="sm" onClick={() => void apply()} disabled={busy || !changed}>
          Apply <kbd className="le-kbd">⌘S</kbd>
        </Button>
      </div>
    </div>
  );
}

/** One empty list, so a file no page cites keeps the same marks each render. */
const NO_PAGES: never[] = [];

/** Calls ``onNear`` once when its content comes within a screen of view, so
 *  a long file keeps loading as you scroll; the button inside stays for the
 *  keyboard. Re-keyed per page, it fires again for the next one. */

function NearEnd({ onNear, children }: { onNear: () => void; children: React.ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  const fire = useRef(onNear);
  fire.current = onNear;
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof IntersectionObserver === "undefined") return;
    let done = false;
    const seen = new IntersectionObserver(
      (entries) => {
        if (!done && entries.some((e) => e.isIntersecting)) {
          done = true;
          fire.current();
        }
      },
      // About 300 lines ahead: a fast scroll does not reach the end and wait.
      // Measured against the pane that scrolls, which clips what is below
      // it: against the window, the margin never counted.
      { root: el.closest("[data-radix-scroll-area-viewport]"), rootMargin: "0px 0px 6000px 0px" },
    );
    seen.observe(el);
    return () => seen.disconnect();
  }, []);
  return <div ref={ref}>{children}</div>;
}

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

/** Open the file at a line in Cursor or VS Code; edits there reach the Wiki
 *  the same way an agent's do, once the working tree changes. */
export function OpenInEditor({ repo, file, line }: { repo: string; file: string; line?: number }) {
  const editor = useEditor();
  if (!editor) return null;
  return (
    <Button
      variant="outline"
      size="sm"
      onClick={() => {
        const { path, alias } = fileOnDisk(repo, file);
        backend.openInEditor(path, line ?? 1, alias).catch((e) => toast.error(message(e)));
      }}
      title={`Edit ${file} yourself in ${editor}; the Wiki follows your change`}
    >
      <ExternalLink />
      Open in {editor}
    </Button>
  );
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

/** An author's initials on a color of their own, made here (no picture is
 *  fetched), so each person's lines read at a glance. */
function Avatar({ name }: { name: string }) {
  const words = name.trim().split(/[\s._-]+/).filter(Boolean);
  const initials = ((words[0]?.[0] ?? "?") + (words.length > 1 ? words[words.length - 1][0] : "")).toUpperCase();
  let hash = 0;
  for (const ch of name) hash = (hash * 31 + ch.charCodeAt(0)) >>> 0;
  const style = { "--who": `${hash % 360}` } as CSSProperties;
  return (
    <span className="blame-avatar" style={style} aria-hidden="true">
      {initials}
    </span>
  );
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

/** Who last changed each line of a file, asked when blame is turned on. */
function useBlame(repo: string, file: string, on: boolean) {
  const { data, call } = useStore();
  const d = data[repo];
  const [blame, setBlame] = useState<Blame | null>(null);
  useEffect(() => {
    setBlame(null);
    const path = on ? repoPath(d, `/blame?path=${encodeURIComponent(file)}`) : null;
    if (!path) return;
    let live = true;
    call<Blame>(repo, "GET", path)
      .then((b) => live && setBlame(b))
      .catch((e) => live && setBlame({ status: "failed", error: message(e), runs: [], commits: {} }));
    return () => {
      live = false;
    };
    // Ask again when the file, or the Wiki's view of the tree, changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [repo, file, on, d?.info?.id, d?.notes?.worktree?.state]);
  const view = useMemo(() => {
    if (!blame || blame.status !== "ready") return null;
    const byLine = new Map<number, { sha: string; first: boolean }>();
    for (const run of blame.runs)
      for (let n = run.start; n <= run.end; n++) byLine.set(n, { sha: run.sha, first: n === run.start });
    // Newer commits get a stronger mark at the line's edge.
    const dates = [...new Set(Object.values(blame.commits).map((c) => c.date).filter(Boolean))].sort();
    const age = (sha: string) => {
      const c = blame.commits[sha];
      if (!c || c.uncommitted) return 1;
      const i = dates.indexOf(c.date);
      return dates.length > 1 ? i / (dates.length - 1) : 1;
    };
    const lines = (sha: string) => blame.runs.filter((r) => r.sha === sha).reduce((n, r) => n + r.end - r.start + 1, 0);
    return { byLine, age, lines };
  }, [blame]);
  return { blame, view };
}

/** One file of the repository, as it is on this Mac, with the Wiki pages
 *  that cite it: the code-to-Wiki side of the mapping. */
/** The identifier under a point of the page, if any. */
function wordAt(x: number, y: number): string {
  const range = document.caretRangeFromPoint?.(x, y);
  const node = range?.startContainer;
  if (!range || !node || node.nodeType !== Node.TEXT_NODE) return "";
  const text = node.textContent ?? "";
  let start = range.startOffset;
  let end = range.startOffset;
  while (start > 0 && /[\w$]/.test(text[start - 1])) start--;
  while (end < text.length && /[\w$]/.test(text[end])) end++;
  const word = text.slice(start, end);
  return /^[A-Za-z_$][\w$]*$/.test(word) ? word : "";
}

interface Definition {
  name: string;
  kind: string;
  file: string;
  line: number;
}

/** A Markdown file is read as its author wrote it to be read: rendered, with
 *  its tables, pictures and links to the repository's other documents. */
const LINE_BLAME = "codenib.line-blame";
const MARKDOWN_FILE = /\.(md|mdx|markdown)$/i;

/** A picture opens as itself, not as its bytes read as text. The service
 *  serves these kinds (up to 8 MB) for pages and Markdown files too. */
const PICTURE_FILE = /\.(png|jpe?g|gif|webp|svg|avif|bmp)$/i;
const pictures = new Map<string, Promise<{ url: string; bytes: number }>>();

function PictureFile({ repo, file }: { repo: string; file: string }) {
  const { data, call } = useStore();
  const d = data[repo];
  const api = repoPath(d, `/files/image?path=${encodeURIComponent(file)}`);
  const [shown, setShown] = useState<{ url: string; bytes: number } | null>(null);
  const [size, setSize] = useState<{ w: number; h: number } | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!api) return;
    const key = `${repo}\0${file}`;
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
  }, [repo, file, !!api]);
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

function MarkdownFile({ repo, file }: { repo: string; file: string }) {
  const { data, call, go } = useStore();
  const d = data[repo];
  const [text, setText] = useState<string | null>(null);
  const [error, setError] = useState("");
  const path = repoPath(d, `/files/markdown?path=${encodeURIComponent(file)}`);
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
  }, [repo, file, !!path, d?.info?.id]);
  if (error) return <p className="file-error">{error}</p>;
  if (text === null) return <p className="file-note-where">Reading {file.split("/").pop()}…</p>;
  return (
    <article className="article md-file">
      <Markdown text={text} repo={repo} onPage={(page) => go({ kind: "page", repo, page })} />
    </article>
  );
}

export function FileView({ repo, file, line }: { repo: string; file: string; line?: number }) {
  const { data, call, go, loadFiles } = useStore();
  const d = data[repo];
  const annotate = useAnnotate(repo);
  /** Comments typed in the editor's comment mode: one change request with
   *  all of them, or each kept as a note on its line. */
  const sendComments = async (comments: LineComment[], want: "change" | "note") => {
    if (want === "note") {
      for (const c of comments)
        await annotate("note", c.text, { path: file, start_line: c.line, end_line: c.line, quote: c.quote.slice(0, 400) });
      toast(`Saved ${comments.length} ${comments.length === 1 ? "note" : "notes"} on ${file.split("/").pop()}`);
      return;
    }
    const lines = comments.map((c) => c.line);
    const text = comments.map((c) => `Line ${c.line} (\`${c.quote.trim().slice(0, 80)}\`): ${c.text}`).join("\n");
    await annotate("change", `Comments on ${file}:\n${text}`, {
      path: file,
      start_line: Math.min(...lines),
      end_line: Math.max(...lines),
      quote: comments.map((c) => c.quote).join("\n").slice(0, 400),
    });
    toast(`Sent ${comments.length} ${comments.length === 1 ? "comment" : "comments"}. Review the change from the Inbox.`);
  };
  const id = d?.info?.id ?? "";
  const base = id ? `/api/repos/${encodeURIComponent(id)}` : null;
  const key = fileKey(repo, file, id);
  // A file read before (or under the pointer a moment ago) shows at once.
  const [source, setSource] = useState<Source | null>(() =>
    cachedSource(key, base, file, Math.max(WHOLE_LINES, (line ?? 0) + 200)),
  );
  const [error, setError] = useState("");
  // Most files are read whole at once: in WebKit a page of lines joining a
  // file already shown stalls the scroll for 50-150 ms, while a whole file
  // costs about the same to show as its first page. Longer files go on by
  // pages as the end comes near.
  const [upTo, setUpTo] = useState(() => Math.max(WHOLE_LINES, (line ?? 0) + 200));
  // ⌘-click on a name: where it is defined, from the symbol graph.
  const [choices, setChoices] = useState<{ word: string; found: Definition[] } | null>(null);
  const goToDefinition = async (x: number, y: number) => {
    const word = wordAt(x, y);
    const path = word ? repoPath(d, `/symbols?q=${encodeURIComponent(word)}&limit=20`) : null;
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
  const jump = (to: Definition) => {
    setChoices(null);
    go({ kind: "files", repo, page: "", file: to.file, line: to.line });
  };
  const [pick, setPick] = useState<Pick | null>(null);
  const [editing, setEditing] = useState<Pick | null>(null);
  const [blameOn, setBlameOn] = useState(false);
  // While editing, the blame button shows or hides the note on the current
  // line (the editor has no blame column); the choice is kept.
  const [lineBlameOn, setLineBlameOn] = useState(() => window.localStorage.getItem(LINE_BLAME) !== "no");
  const toggleLineBlame = () =>
    setLineBlameOn((on) => {
      window.localStorage.setItem(LINE_BLAME, on ? "no" : "yes");
      return !on;
    });
  // The whole file open to edit.
  const [whole, setWhole] = useState(false);
  // A Markdown file opens rendered; its source is a click away.
  const [asSource, setAsSource] = useState(false);
  const rendered = MARKDOWN_FILE.test(file) && !asSource && !whole && line == null;
  const picture = PICTURE_FILE.test(file);
  // A pick made in the editor opens the question box at once.
  const [askNow, setAskNow] = useState<"ask" | "change" | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [focus, setFocus] = useState<string | null>(null);
  const { blame, view: blamed } = useBlame(repo, file, blameOn);
  // While the whole file is edited: who last changed the current line.
  const { blame: lineBlame } = useBlame(repo, file, whole && lineBlameOn);
  const blameAt = useMemo(() => {
    if (!lineBlame || lineBlame.status !== "ready") return undefined;
    const shaOf = new Map<number, string>();
    for (const run of lineBlame.runs) for (let n = run.start; n <= run.end; n++) shaOf.set(n, run.sha);
    return (line: number) => {
      const c = lineBlame.commits[shaOf.get(line) ?? ""];
      if (!c) return null;
      if (c.uncommitted) return "Not committed yet";
      return `${c.author}, ${longAgo(c.date)}${c.subject ? ` · ${c.subject}` : ""}`;
    };
  }, [lineBlame]);
  const card = useRef<HTMLDivElement>(null);
  // A commit chosen in History: turn blame on, and go to its first line.
  const showCommit = (sha: string) => {
    setBlameOn(true);
    setFocus(sha);
  };
  // Opened at a line (a definition): show it, centred and marked.
  useEffect(() => {
    if (!line) return;
    if (line > upTo) {
      setUpTo(line + 200);
      return;
    }
    const row = card.current?.querySelector(`[data-n="${line}"]`);
    if (!row) return;
    row.scrollIntoView({ block: "center" });
    row.classList.add("is-target");
    const timer = window.setTimeout(() => row.classList.remove("is-target"), 1600);
    return () => window.clearTimeout(timer);
  }, [line, source, upTo]);
  // Lines that must be made at once in a long file: the one to scroll to,
  // and the first line of the commit picked in the blame column.
  const focusStart =
    focus && blame?.status === "ready"
      ? blame.runs.find((r) => r.sha.startsWith(focus) || focus.startsWith(r.sha))?.start
      : undefined;
  const readyLines = useMemo(
    () => [line, focusStart].filter((n): n is number => typeof n === "number" && n > 0),
    [line, focusStart],
  );
  useEffect(() => {
    if (!focus || !blame || blame.status !== "ready") return;
    const run = blame.runs.find((r) => r.sha.startsWith(focus) || focus.startsWith(r.sha));
    if (!run) return;
    card.current?.querySelector(`[data-n="${run.start}"]`)?.scrollIntoView({ block: "center", behavior: "smooth" });
  }, [focus, blame]);
  useEffect(() => {
    setFocus(null);
    setBlameOn(false);
    setEditing(null);
    setWhole(false);
    setAsSource(false);
  }, [file]);
  const choose = () => {
    const selection = window.getSelection();
    if (!selection || selection.isCollapsed || !card.current?.contains(selection.anchorNode)) return;
    const a = lineOf(selection.anchorNode);
    const b = lineOf(selection.focusNode);
    if (a == null || b == null) return;
    setPick({ start: Math.min(a, b), end: Math.max(a, b), quote: selection.toString() });
    setAskNow(null);
  };

  useEffect(() => {
    if (!d?.files) void loadFiles(repo);
  }, [d?.files, loadFiles, repo]);

  // Pages read already (this session, or on hover), by their API path:
  // showing more reads only the new ones. Kept pages older than a few
  // seconds are read again once, after the kept copy is on screen.
  useEffect(() => {
    // The server reads at most PAGE lines a request, so lines 1..upTo come
    // as pages, asked for at once and joined; a short page is the file's end.
    if (!base || picture) return;
    const paths = pagePaths(base, file, upTo);
    const got = filePages(key);
    const again = !fresh(key);
    // A file opened afresh shows its first page at once and the rest just
    // after it is drawn, before the person scrolls far: drawing every row
    // first would hold the file back by 0.2-0.3 s.
    const first = got.size === 0 && (line ?? 0) <= PAGE;
    let live = true;
    let later = 0;
    readPages(call, repo, got, paths, again, (page) => first && live && setSource((was) => was ?? page))
      .then((pages) => {
        if (!live) return;
        touchFile(key);
        const joined = joinPages(pages);
        if (!joined) throw new Error("Could not read the file");
        setError("");
        if (first && pages[0] && joined.end_line > pages[0].end_line) {
          setSource(pages[0]);
          later = window.setTimeout(() => live && setSource(joined), 150);
        } else
          setSource((was) =>
            was && was.content === joined.content && was.end_line === joined.end_line ? was : joined,
          );
      })
      .catch((e) => live && setError(message(e)));
    return () => {
      live = false;
      window.clearTimeout(later);
    };
    // Reload when the file or the amount shown changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [repo, file, upTo, id]);

  const citedBy = d?.files?.find((f) => f.path === file)?.cited_by ?? NO_PAGES;
  // A change to this file (yours, or a merged task's) reaches these pages:
  // while the Wiki catches up they say so.
  const follow = d?.notes?.worktree;
  const updating = follow?.state === "updating" && (follow.changed ?? []).includes(file);
  // Questions and changes asked from this file's code live here, as a page's
  // live beside it: the Inbox opens them on this file.
  const annotations = d?.notes?.annotations ?? [];
  const threads = threadsOf(fileThreadRoots(annotations, file), annotations, d?.notes?.tasks ?? []);
  const marked = useMemo(() => {
    const lines = new Set<number>();
    for (const page of citedBy)
      for (const [start, end] of page.lines) for (let n = start; n <= Math.min(end, start + 2000); n++) lines.add(n);
    return [...lines];
  }, [citedBy]);

  return (
    <div className="view file-view">
      <h1 className="view-title file-title">
        <span className="mono">{file.split("/").pop()}</span>{" "}
        <span className="two-tone mono">{file.split("/").slice(0, -1).join("/")}</span>
      </h1>
      {citedBy.length > 0 ? (
        <div className="file-cited">
          <span className="file-cited-label">Cited by</span>
          {citedBy.map((c) => (
            <button key={c.page} type="button" className="file-cited-page" onClick={() => go({ kind: "page", repo, page: c.page })}>
              {updating ? <RefreshCw className="spin" /> : <BookOpen />}
              {c.title}
              <span className="rail-count">{c.lines.length}</span>
            </button>
          ))}
          {updating && <span className="file-cited-label">Updating after your change…</span>}
        </div>
      ) : (
        d?.files && <p className="view-sub">No Wiki page cites this file yet.</p>
      )}
      {threads.length > 0 && (
        <section className="file-threads" aria-label="Asked about this file">
          {threads.map((thread) => {
            const { start_line: from, end_line: to } = thread.root.on;
            const lines = from ? (to && to !== from ? `Lines ${from}–${to}` : `Line ${from}`) : "This file";
            return (
              <aside
                key={thread.root.id}
                className={cn(
                  "note file-note",
                  thread.task && taskNeed(thread.task, annotations) === "needs" && "is-needs",
                )}
              >
                <div className="file-note-where mono">{lines}</div>
                <NoteThread repo={repo} thread={thread} onReview={(task) => go({ kind: "review", repo, task })} />
              </aside>
            );
          })}
        </section>
      )}
      <FileHistory repo={repo} file={file} onCommit={showCommit} />
      {picture && <PictureFile repo={repo} file={file} />}
      {!picture && (
        <FileAsk
          key={pick ? `${pick.start}-${pick.end}-${askNow ?? ""}` : "file"}
          repo={repo}
          file={file}
          pick={pick}
          asking={askNow}
          onEdit={source && !whole ? () => setEditing(pick) : undefined}
        />
      )}
      <div className="blame-bar" style={picture ? { display: "none" } : undefined}>
        {!whole && (
          <Button size="sm" variant="outline" onClick={() => (setWhole(true), setEditing(null))}>
            <PencilLine /> Edit file
          </Button>
        )}
        {MARKDOWN_FILE.test(file) && !whole && (
          <Button size="sm" variant="outline" onClick={() => setAsSource((x) => !x)} aria-pressed={!rendered}>
            {rendered ? <Code2 /> : <FileText />} {rendered ? "Show source" : "Show rendered"}
          </Button>
        )}
        {whole ? (
          <Button
            size="sm"
            variant={lineBlameOn ? "default" : "outline"}
            onClick={toggleLineBlame}
            aria-pressed={lineBlameOn}
            title="The note after the line the cursor is on: who last changed it, and in which commit"
          >
            <GitCommitHorizontal /> {lineBlameOn ? "Hide who changed this line" : "Who changed this line"}
          </Button>
        ) : (
          <Button
            size="sm"
            variant={blameOn ? "default" : "outline"}
            onClick={() => (setBlameOn((x) => !x), setFocus(null), setAsSource(true))}
            aria-pressed={blameOn}
          >
            <GitCommitHorizontal /> {blameOn ? "Hide who changed each line" : "Who changed each line"}
          </Button>
        )}
        {!whole && blameOn && !blame && <span className="blame-note">Reading git blame…</span>}
        {blame && blame.status !== "ready" && (
          <span className="blame-note">
            {blame.status === "untracked" ? "Git does not track this file yet." : `Could not read git blame: ${blame.error}`}
          </span>
        )}
        {focus && blame?.commits[focus] && blamed && (
          <span className="blame-focus">
            <strong>{blame.commits[focus].subject || "Not committed yet"}</strong>
            <span className="blame-note">
              {blame.commits[focus].author} · {shortDay(blame.commits[focus].date)} · <span className="mono">{focus.slice(0, 7)}</span> ·{" "}
              {blamed.lines(focus)} {blamed.lines(focus) === 1 ? "line" : "lines"} still from it
            </span>
            <button type="button" className="blame-clear" onClick={() => setFocus(null)} aria-label="Show every commit">
              <X />
            </button>
          </span>
        )}
        {focus && blame?.status === "ready" && !blame.commits[focus] && (
          <span className="blame-note">
            None of this commit's lines are still in the file.{" "}
            <button type="button" className="link-button" onClick={() => setFocus(null)}>
              Clear
            </button>
          </span>
        )}
      </div>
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
      {rendered && <MarkdownFile repo={repo} file={file} />}
      {whole && (
        <FileEditor
          repo={repo}
          file={file}
          draft={draft}
          blame={blameAt}
          lineNote={lineBlameOn}
          onComments={sendComments}
          onPick={({ want, ...p }) => {
            setPick(p);
            setAskNow(want);
            window.requestAnimationFrame(() =>
              document.querySelector(".file-ask")?.scrollIntoView({ block: "nearest", behavior: "smooth" }),
            );
          }}
          onClose={(saved, left) => {
            setWhole(false);
            setDraft(null);
            if (left) {
              toast(`Closed ${file.split("/").pop()} without saving`, {
                duration: 10000,
                action: { label: "Undo", onClick: () => (setDraft(left), setWhole(true)) },
              });
            }
            if (saved === null) return;
            forgetFile(key);
            // The view reads the indexed copy: show what was saved, as a
            // line edit does, until the Wiki catches up.
            setSource((was) => {
              const rows = saved.replace(/\n$/, "").split("\n");
              const shown = rows.slice(0, Math.max(upTo, was?.end_line ?? 0));
              return { file, start_line: 1, end_line: shown.length, content: shown.join("\n") };
            });
            setBlameOn(false);
          }}
        />
      )}
      <div
        className={cn("code-card file-code", blamed && "is-blamed", focus && "is-focused")}
        ref={card}
        onMouseUp={choose}
        onCopy={(e) => {
          // A long file makes far blocks only as they come near; a selection
          // over one that was never shown copies those lines from the file.
          const sel = window.getSelection();
          if (!source || !sel || sel.isCollapsed || !card.current?.querySelector(".code-chunk.is-waiting")) return;
          const a = lineOf(sel.anchorNode);
          const b = lineOf(sel.focusNode);
          if (a == null || b == null) return;
          const [lo, hi] = a < b ? [a, b] : [b, a];
          const skipped = [...card.current.querySelectorAll<HTMLElement>(".code-chunk.is-waiting")].some(
            (el) => Number(el.dataset.to) >= lo && Number(el.dataset.from) <= hi,
          );
          if (!skipped) return;
          e.preventDefault();
          const rows = source.content.split("\n").slice(lo - source.start_line, hi - source.start_line + 1);
          e.clipboardData.setData("text/plain", rows.join("\n"));
        }}
        onClick={(e) => {
          if (e.metaKey || e.ctrlKey) {
            e.preventDefault();
            void goToDefinition(e.clientX, e.clientY);
          }
        }}
        title="⌘-click a name to go to its definition"
        hidden={whole || rendered || picture}
      >
        {source ? (
          (editing ? [
            { from: source.start_line, to: editing.end },
            { from: editing.end + 1, to: source.end_line },
          ] : [{ from: source.start_line, to: source.end_line }])
            .filter((part) => part.from <= part.to)
            .map((part, i) => (
              <Fragment key={i}>
                <CodeLines
                  text={source.content}
                  start={source.start_line}
                  from={part.from}
                  to={part.to}
                  highlight={marked}
                  ready={readyLines}
                  file={file}
                  rowClass={blamed && focus ? (n) => blamed.byLine.get(n)?.sha === focus && "is-from-commit" : undefined}
                  gutter={
                    blamed
                      ? (n) => {
                          const at = blamed.byLine.get(n);
                          const c = at ? blame!.commits[at.sha] : null;
                          const style = { "--age": at ? blamed.age(at.sha) : 0 } as CSSProperties;
                          if (!at || !c) return <span className="blame-cell" style={style} aria-hidden="true" />;
                          return (
                            <span className={cn("blame-cell", !at.first && "is-cont")} style={style} aria-hidden={!at.first}>
                              {at.first && (
                                <button
                                  type="button"
                                  className="blame-who"
                                  title={`${c.subject}\n${c.author} · ${c.date ? new Date(c.date).toLocaleString() : ""} · ${c.sha.slice(0, 10)}`}
                                  onClick={() => setFocus(focus === at.sha ? null : at.sha)}
                                >
                                  <Avatar name={c.uncommitted ? "You" : c.author} />
                                  <span className="blame-day">{c.uncommitted ? "Now" : shortDay(c.date)}</span>
                                  <span className="blame-author">{c.uncommitted ? "You" : c.author}</span>
                                  <span className="blame-subject">{c.uncommitted ? "Not committed yet" : c.subject}</span>
                                </button>
                              )}
                            </span>
                          );
                        }
                      : undefined
                  }
                />
                {i === 0 && editing && (
                  <LineEditor
                    repo={repo}
                    file={file}
                    pick={editing}
                    original={source.content
                      .split("\n")
                      .slice(editing.start - source.start_line, editing.end - source.start_line + 1)
                      .join("\n")}
                    onDone={() => setEditing(null)}
                    onApplied={(text) =>
                      (forgetFile(key), true) &&
                      setSource((was) => {
                        if (!was) return was;
                        const rows = was.content.split("\n");
                        rows.splice(editing.start - was.start_line, editing.end - editing.start + 1, ...(text ? text.split("\n") : []));
                        const content = rows.join("\n");
                        return { ...was, content, end_line: was.start_line + rows.length - 1 };
                      })
                    }
                  />
                )}
              </Fragment>
            ))
        ) : (
          <p className="src-pop-wait">{error || "Reading the file…"}</p>
        )}
      </div>
      {source && source.end_line >= upTo && (
        <NearEnd key={upTo} onNear={() => setUpTo((n) => n + PAGE)}>
          <Button variant="outline" size="sm" onClick={() => setUpTo((n) => n + PAGE)}>
            Show the next {PAGE} lines
          </Button>
        </NearEnd>
      )}
    </div>
  );
}

