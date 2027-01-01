import { autocompletion, closeBrackets, closeBracketsKeymap } from "@codemirror/autocomplete";
import { defaultKeymap, history, historyKeymap, indentWithTab } from "@codemirror/commands";
import {
  bracketMatching,
  foldGutter,
  HighlightStyle,
  indentOnInput,
  indentUnit,
  syntaxHighlighting,
  type LanguageSupport,
} from "@codemirror/language";
import { findNext, findPrevious, highlightSelectionMatches, openSearchPanel, search, searchKeymap } from "@codemirror/search";
import {
  Annotation,
  ChangeSet,
  Compartment,
  EditorSelection,
  EditorState,
  StateEffect,
  StateField,
  Text,
  Transaction,
} from "@codemirror/state";
import {
  crosshairCursor,
  Decoration,
  drawSelection,
  dropCursor,
  EditorView,
  highlightActiveLine,
  highlightActiveLineGutter,
  highlightSpecialChars,
  keymap,
  lineNumbers,
  rectangularSelection,
  ViewPlugin,
  type ViewUpdate,
  WidgetType,
} from "@codemirror/view";
import { tags as t } from "@lezer/highlight";
import { useEffect, useImperativeHandle, useRef, useState, type Ref } from "react";
import { toast } from "sonner";
import { Kbd } from "@/components/ui/kbd";
import { fitHeight, onWidth } from "@/hooks/use-box";
import { languageFor as grammarFor } from "@/lib/highlight";
import { askAgent, useAgent } from "@/lib/agent";
import { message } from "@/lib/backend";
import { draftKey, dropDraft, readDraft, saveDraft } from "@/lib/drafts";
import { colourAhead } from "@/lib/colourAhead";
import { nameColours } from "@/lib/nameColours";
import { onOutline } from "@/lib/outline";
import { refreshUncommitted } from "@/lib/uncommitted";
import { repoPath, useStore } from "@/lib/store";
import { useCodeView } from "@/lib/codeView";
import { blameView, type LineNote } from "./blame";
import { CodeNav, editorSurface, type Surface } from "./CodeNav";
import { cross, findAndReplace, findLine } from "./editorFind";
import { Origin, type Asking } from "./Origin";

/** The line a third of the way down what is in sight: the one being read. */
function lineSeen(v: EditorView): number {
  const box = v.scrollDOM;
  const height = box.scrollTop + box.clientHeight / 3 - v.documentPadding.top;
  return v.state.doc.lineAt(v.lineBlockAtHeight(Math.max(0, height)).from).number;
}

/** The line the person is at: the cursor's while it is in sight, else the
 *  one they have scrolled to. */
function lineNow(v: EditorView): number {
  const { head } = v.state.selection.main;
  const box = v.scrollDOM;
  const top = v.lineBlockAt(head).top + v.documentPadding.top;
  const inSight = top >= box.scrollTop - 1 && top < box.scrollTop + box.clientHeight;
  return inSight || !box.clientHeight ? v.state.doc.lineAt(head).number : lineSeen(v);
}

/** Lines chosen in the editor. */
export type EditorPick = { start: number; end: number; quote: string };

/** A comment typed under a line in comment mode. */
export type LineComment = { line: number; quote: string; text: string };

/* ---------- comment mode ----------
 * As in an agent editor: the file is read-only, a click on a line opens a
 * comment under it, and the comments go out together. The boxes are plain
 * DOM inside the editor; their text is mirrored out through `hooks`. */

type CommentHooks = {
  words: (line: number) => string;
  typed: (line: number, text: string) => void;
  remove: (line: number) => void;
  send: () => void;
};
const addComment = StateEffect.define<number>();
const dropComment = StateEffect.define<number>();
const clearComments = StateEffect.define<null>();

/** What follows a comment box's width, by the box: another widget for the same
 *  line may hold it by the time it is taken out. */
const followed = new WeakMap<HTMLElement, () => void>();

class CommentBox extends WidgetType {
  constructor(
    readonly line: number,
    readonly hooks: CommentHooks,
  ) {
    super();
  }
  eq(other: CommentBox) {
    return other.line === this.line;
  }
  toDOM(view: EditorView) {
    const box = document.createElement("div");
    box.className = "fe-comment";
    box.contentEditable = "false";
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "fe-comment-x";
    remove.title = "Remove this comment";
    remove.setAttribute("aria-label", `Remove the comment on line ${this.line}`);
    remove.append(cross());
    remove.onclick = () => this.hooks.remove(this.line);
    const area = document.createElement("textarea");
    area.rows = 1;
    area.placeholder = "Say what to change here";
    area.setAttribute("aria-label", `Comment on line ${this.line}`);
    // As tall as its words, and the lines under it make room.
    const fit = () => {
      fitHeight(area);
      view.requestMeasure();
    };
    area.oninput = () => {
      this.hooks.typed(this.line, area.value);
      fit();
    };
    // Scrolled far out of sight the box is taken out of the page, and it is
    // made again on the way back: with the words that were typed in it.
    area.value = this.hooks.words(this.line);
    if (area.value) requestAnimationFrame(fit);
    area.onkeydown = (e) => {
      if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
        e.preventDefault();
        this.hooks.send();
      } else if (e.key === "Escape" && !area.value.trim()) {
        e.preventDefault();
        this.hooks.remove(this.line);
      }
      e.stopPropagation();
    };
    box.append(area, remove);
    followed.set(box, onWidth(area, fit));
    return box;
  }
  destroy(box: HTMLElement) {
    followed.get(box)?.();
  }
  ignoreEvent() {
    return true;
  }
}

function commentField(hooks: CommentHooks) {
  return StateField.define<number[]>({
    create: () => [],
    update(lines, tr) {
      for (const e of tr.effects) {
        if (e.is(addComment) && !lines.includes(e.value)) lines = [...lines, e.value].sort((a, b) => a - b);
        if (e.is(dropComment)) lines = lines.filter((n) => n !== e.value);
        if (e.is(clearComments)) lines = [];
      }
      return lines;
    },
    provide: (field) =>
      EditorView.decorations.compute([field], (state) =>
        Decoration.set(
          state
            .field(field)
            .filter((n) => n <= state.doc.lines)
            .map((n) =>
              Decoration.widget({ widget: new CommentBox(n, hooks), block: true, side: 1 }).range(state.doc.line(n).to),
            ),
        ),
      ),
  });
}

/** The room a comment has: from the end of the line numbers to the edge of
 *  the pane, wherever the code is scrolled to. A box with a width of its own
 *  was wider than a narrow pane, and the code went out of sight on the left
 *  as soon as someone wrote in it. */
const commentRoom = ViewPlugin.fromClass(
  class {
    constructor(view: EditorView) {
      this.measure(view);
    }
    update(u: ViewUpdate) {
      if (u.geometryChanged) this.measure(u.view);
    }
    measure(view: EditorView) {
      view.requestMeasure({
        key: "codenib.comment-room",
        read: (v) => [v.contentDOM.offsetLeft, v.scrollDOM.clientWidth - v.contentDOM.offsetLeft],
        write: ([from, room], v) => {
          v.dom.style.setProperty("--fe-from", `${from}px`);
          v.dom.style.setProperty("--fe-room", `${room}px`);
        },
      });
    }
  },
);

/** In comment mode the file is read-only and a click on a line comments on it. */
const commentClicks = [
  commentRoom,
  EditorState.readOnly.of(true),
  EditorView.domEventHandlers({
    mousedown(e, v) {
      // The line clicked, from its element: coordinates drift once comment
      // boxes sit above it.
      const row = (e.target as HTMLElement | null)?.closest?.(".cm-line");
      const pos = row ? v.posAtDOM(row, 0) : v.posAtCoords({ x: e.clientX, y: e.clientY });
      if (pos == null) return false;
      const line = v.state.doc.lineAt(pos).number;
      v.dispatch({ effects: addComment.of(line) });
      // Into its box, a new one or the one the line had.
      window.setTimeout(
        () =>
          v.dom
            .querySelector<HTMLTextAreaElement>(`textarea[aria-label="Comment on line ${line}"]`)
            ?.focus({ preventScroll: true }),
        0,
      );
      e.preventDefault();
      return true;
    },
  }),
];

/** The same colours as code everywhere else in the window (themes/code.css),
 *  so a file looks alike in the editor, a Wiki page and a diff. */
const colours = HighlightStyle.define([
  {
    tag: [t.keyword, t.controlKeyword, t.operatorKeyword, t.moduleKeyword, t.definitionKeyword, t.modifier, t.self],
    color: "var(--hl-kw)",
  },
  { tag: [t.function(t.variableName), t.function(t.propertyName), t.macroName], color: "var(--hl-fn)" },
  { tag: [t.typeName, t.className, t.namespace, t.tagName, t.meta], color: "var(--hl-type)" },
  { tag: [t.string, t.special(t.string), t.regexp, t.character], color: "var(--hl-str)" },
  { tag: [t.number, t.bool, t.null, t.atom, t.escape, t.constant(t.variableName)], color: "var(--hl-num)" },
  { tag: [t.standard(t.variableName)], color: "var(--hl-builtin)" },
  { tag: [t.comment, t.lineComment, t.blockComment, t.docComment], color: "var(--hl-com)", fontStyle: "italic" },
  { tag: [t.attributeName, t.propertyName, t.labelName], color: "var(--hl-attr)" },
  { tag: [t.operator, t.punctuation, t.bracket, t.separator, t.derefOperator], color: "var(--hl-punct)" },
  { tag: [t.heading], fontWeight: "600", color: "var(--hl-fn)" },
  { tag: [t.link, t.url], color: "var(--hl-attr)", textDecoration: "underline" },
  { tag: [t.emphasis], fontStyle: "italic" },
  { tag: [t.strong], fontWeight: "600" },
]);

/** The small branch before a line's author. */
const BRANCH = `url("data:image/svg+xml,${encodeURIComponent(
  '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="black" stroke-width="2" stroke-linecap="round"><path d="M6 3v12M18 9a9 9 0 0 1-9 9"/><circle cx="18" cy="6" r="3"/><circle cx="6" cy="18" r="3"/></svg>',
)}")`;

/** The window's own surface, type and lines, light or dark. */
const look = EditorView.theme({
  "&": { height: "100%", fontSize: "var(--code-size)", backgroundColor: "var(--code-bg)", color: "var(--hl-text)" },
  ".cm-scroller": { fontFamily: "var(--code-font)", lineHeight: "var(--code-line)" },
  ".cm-content": { padding: "10px 0", caretColor: "var(--ink)" },
  // A quiet gutter, as an editor's: faint numbers, no rule beside them.
  ".cm-gutters": { backgroundColor: "var(--code-bg)", color: "var(--gutter-ink)", border: "none" },
  // Room for four digits, so the code starts at the same place in every file.
  ".cm-lineNumbers .cm-gutterElement": { padding: "0 6px 0 12px", minWidth: "calc(4ch + 18px)" },
  ".cm-activeLine": { backgroundColor: "var(--code-line-here)" },
  ".cm-activeLineGutter": { backgroundColor: "transparent", color: "var(--gutter-ink-here)" },
  // Fold arrows show only while the pointer is over the gutter.
  ".cm-foldGutter .cm-gutterElement": { padding: "0 6px 0 2px", color: "var(--gutter-ink)", opacity: "0", transition: "opacity 120ms ease" },
  ".cm-gutters:hover .cm-foldGutter .cm-gutterElement": { opacity: "1" },
  ".cm-cursor, .cm-dropCursor": { borderLeftColor: "var(--ink)", borderLeftWidth: "2px" },
  "&.cm-focused .cm-selectionBackground, .cm-selectionBackground, ::selection": {
    backgroundColor: "var(--select) !important",
  },
  ".cm-selectionMatch": { backgroundColor: "var(--mark-bg)" },
  ".cm-matchingBracket": { backgroundColor: "color-mix(in oklab, var(--nib) 20%, transparent)", outline: "none" },
  ".cm-panels": { backgroundColor: "var(--sheet)", color: "var(--ink)", borderColor: "var(--line-soft)" },
  // The find line (editorFind.ts) draws its own hairline.
  ".cm-panels-top": { borderBottom: "0" },
  // A field is 28px and a key 24px with corners of 4px, as everywhere in the
  // app: these are what the box that asks for a line number is made of.
  ".cm-textfield": {
    height: "28px",
    padding: "0 8px",
    border: "1px solid var(--line)",
    borderRadius: "6px",
    backgroundColor: "var(--code-bg)",
    color: "var(--ink)",
  },
  ".cm-button": {
    height: "24px",
    padding: "0 8px",
    border: "1px solid var(--box-color)",
    borderRadius: "4px",
    backgroundImage: "none",
    backgroundColor: "transparent",
    color: "var(--ink)",
  },
  ".cm-button:hover": { backgroundColor: "var(--hover)" },
  // What find has found is marked as on a page: a ground its colours read on
  // and a line under it. The one it is on is in full, with dark words that
  // read on it whatever colour the code gave them.
  ".cm-searchMatch": { backgroundColor: "var(--mark-bg)", boxShadow: "inset 0 -1px var(--mark-line)" },
  ".cm-searchMatch-selected": { backgroundColor: "var(--mark)", boxShadow: "none" },
  ".cm-searchMatch-selected, .cm-searchMatch-selected *": { color: "var(--desk) !important" },
  // Its room is inside it: on an empty line the cursor stands where it begins.
  ".cm-blame": {
    paddingLeft: "5em",
    color: "color-mix(in oklab, var(--hl-str) 55%, var(--muted-ink))",
    opacity: "0.8",
    whiteSpace: "pre",
    cursor: "default",
  },
  ".cm-blame::before": {
    content: "''",
    display: "inline-block",
    width: "13px",
    height: "13px",
    marginRight: "7px",
    verticalAlign: "-2px",
    backgroundColor: "currentColor",
    mask: `${BRANCH} center / contain no-repeat`,
    "-webkit-mask": `${BRANCH} center / contain no-repeat`,
  },
  ".cm-tooltip": { backgroundColor: "var(--sheet)", border: "1px solid var(--line)", borderRadius: "6px" },
});

/** Typewriter mode: the line being typed on stays in the middle of the
 *  editor. Clicks move the cursor without scrolling. */
const typewriter = EditorState.transactionExtender.of((tr) =>
  tr.selection && !tr.isUserEvent("select.pointer") && (tr.docChanged || tr.isUserEvent("select"))
    ? { effects: EditorView.scrollIntoView(tr.newSelection.main.head, { y: "center" }) }
    : null,
);
const TYPEWRITER = "codenib.typewriter";

/** The language for a file name, loaded only when such a file is edited. */
async function languageFor(file: string): Promise<LanguageSupport | null> {
  const ext = file.split(".").pop()?.toLowerCase() ?? "";
  // C, C++ and kernels (CUDA, Metal, OpenCL): the same files as in a diff.
  if (["c", "cpp", "cuda", "metal", "opencl"].includes(grammarFor(file))) return (await import("@codemirror/lang-cpp")).cpp();
  switch (ext) {
    case "py":
    case "pyi":
      return (await import("@codemirror/lang-python")).python();
    case "js":
    case "mjs":
    case "cjs":
    case "jsx":
      return (await import("@codemirror/lang-javascript")).javascript({ jsx: true });
    case "ts":
    case "mts":
    case "tsx":
      return (await import("@codemirror/lang-javascript")).javascript({ jsx: ext === "tsx", typescript: true });
    case "json":
      return (await import("@codemirror/lang-json")).json();
    case "rs":
      return (await import("@codemirror/lang-rust")).rust();
    case "go":
      return (await import("@codemirror/lang-go")).go();
    case "md":
    case "markdown":
      return (await import("@codemirror/lang-markdown")).markdown();
    case "yml":
    case "yaml":
      return (await import("@codemirror/lang-yaml")).yaml();
    case "css":
      return (await import("@codemirror/lang-css")).css();
    default:
      // TOML, INI, shell and Makefiles: small modes of our own.
      return (await import("./editorModes")).streamLanguageFor(file);
  }
}

/** The one edit that turns a text into another: all between what they share
 *  at each end. */
function editBetween(was: string, now: string): { from: number; to: number; insert: string } | null {
  if (was === now) return null;
  let a = 0;
  const most = Math.min(was.length, now.length);
  while (a < most && was[a] === now[a]) a++;
  let b = 0;
  while (b < most - a && was[was.length - 1 - b] === now[now.length - 1 - b]) b++;
  return { from: a, to: was.length - b, insert: now.slice(a, now.length - b) };
}

function editsBetween(was: string, now: string): ChangeSet {
  const edit = editBetween(was, now);
  return edit ? ChangeSet.of(edit, was.length) : ChangeSet.empty(was.length);
}

/** Text that came from the disk, not from the person. */
const fromDisk = Annotation.define<boolean>();

/** Keys of the window's own that the editor must not take as well. */
const WINDOW_KEYS = new Set(["Mod-[", "Mod-]", "Mod-i", "Mod-Alt-ArrowUp", "Mod-Alt-ArrowDown"]);
const editing = defaultKeymap.filter((k) => !WINDOW_KEYS.has(k.key ?? "") && !WINDOW_KEYS.has(k.mac ?? ""));

/** Where each file was left: its scroll and cursor, for coming back to it. */
const places = new Map<string, { scroll: StateEffect<unknown>; anchor: number; head: number; length: number }>();

/** What the bar above the editor may ask of it. */
export interface EditorHandle {
  save: () => void;
  goTo: (line: number) => void;
  toggleComments: () => void;
  focus: () => void;
  /** Opens the search of this file. */
  find: () => void;
  /** The same, with a line to replace what is found. */
  replace: () => void;
  text: () => string;
}

/** A file, as it opens: an editor that fills its pane. Syntax colour, several
 *  cursors (⌘D for the next match, ⌥-drag for a column), find (⌘F) and
 *  replace (⌥⌘F), brackets matched, who last changed the line you are on at its end.
 *  ⌘S saves to the checkout. What is not saved waits in a draft. */
export function FileEditor({
  ref,
  repo,
  file,
  at = "",
  disk,
  readOnly = false,
  checkout,
  line,
  onSaved,
  onChanged,
  onCursor,
  onPick,
  onComments,
  blame,
  onBlame,
  onOrigin,
}: {
  ref?: Ref<EditorHandle>;
  repo: string;
  file: string;
  /** The worktree it is in; "" for the Wiki's own checkout. */
  at?: string;
  /** Its text on disk, as last read. */
  disk: string;
  /** A branch's file, or one too large to edit. */
  readOnly?: boolean;
  /** The place it is in, for opening another file there. */
  checkout?: string;
  /** Open at this line. */
  line?: number;
  onSaved: (text: string) => void;
  onChanged?: (changed: boolean) => void;
  /** The line the person is at: the cursor's, or once that is scrolled out of
   *  sight, the top one they see. */
  onCursor?: (line: number) => void;
  /** Lines selected, to go along with a message to the agent. */
  onPick?: (pick: EditorPick | null) => void;
  /** Comments typed in comment mode: one request, or a note each. */
  onComments?: (comments: LineComment[], want: "send" | "note") => Promise<void>;
  /** Who last changed a line of `disk` (1-based), once known. */
  blame?: (line: number) => LineNote | null;
  /** A line of the blame column was clicked. */
  onBlame?: (note: LineNote, line: number) => void;
  /** The thread that wrote some lines, or without one the file's history. */
  onOrigin?: (task: string | undefined, lines: string[]) => void;
}) {
  const { data, call } = useStore();
  const key = draftKey(repo, file, at);
  const [stale, setStale] = useState(false);
  const [chosen, setChosen] = useState<{ left: number; top: number } | null>(null);
  const [asking, setAsking] = useState<Asking | null>(null);
  const agentOpen = useAgent().open;
  const host = useRef<HTMLDivElement>(null);
  const [centred, setCentred] = useState(() => localStorage.getItem(TYPEWRITER) === "on");
  const parts = useRef({
    centring: new Compartment(),
    comments: new Compartment(),
    note: new Compartment(),
    numbers: new Compartment(),
    wrap: new Compartment(),
  });
  const shows = useCodeView();
  const [commenting, setCommenting] = useState(false);
  const [commentLines, setCommentLines] = useState<number[]>([]);
  const commentText = useRef(new Map<number, string>());
  const [sending, setSending] = useState(false);
  const view = useRef<EditorView | null>(null);
  const [surface, setSurface] = useState<Surface | null>(null);
  /** The text as saved: what the editor's is compared with. */
  const base = useRef(disk);
  const [saves, setSaves] = useState(0);
  const saving = useRef(false);
  const changed = useRef(false);

  const text = () => view.current?.state.doc.toString() ?? base.current;

  const tellChanged = (now: boolean) => {
    if (now === changed.current) return;
    changed.current = now;
    onChanged?.(now);
  };

  const keepDraft = () => {
    const now = text();
    if (now === base.current) dropDraft(key);
    else saveDraft(key, { base: base.current, text: now });
  };

  const save = async () => {
    if (readOnly || saving.current) return;
    const now = text();
    if (now === base.current) return;
    const path = repoPath(data[repo], "/files/write");
    if (!path) return;
    saving.current = true;
    try {
      await call(repo, "POST", path, { path: file, expect: base.current, text: now, at });
      base.current = now;
      setStale(false);
      setSaves((n) => n + 1);
      tellChanged(text() !== now);
      keepDraft();
      refreshUncommitted(repo, at);
      onSaved(now);
    } catch (e) {
      toast.error(message(e));
    } finally {
      saving.current = false;
    }
  };

  const goTo = (v: EditorView, n: number) => {
    const to = v.state.doc.line(Math.min(Math.max(n, 1), v.state.doc.lines)).from;
    v.dispatch({ selection: EditorSelection.cursor(to), effects: EditorView.scrollIntoView(to, { y: "center" }) });
  };

  const setMode = (on: boolean) => {
    setCommenting(on);
    setChosen(null);
    view.current?.dispatch({ effects: parts.current.comments.reconfigure(on ? commentClicks : []) });
    if (on) return;
    commentText.current.clear();
    view.current?.dispatch({ effects: clearComments.of(null) });
    view.current?.focus();
  };

  const sendComments = async (want: "send" | "note") => {
    const v = view.current;
    if (!v || !onComments || sending) return;
    const list = commentLines
      .map((n) => ({
        line: n,
        quote: v.state.doc.line(Math.min(n, v.state.doc.lines)).text,
        text: (commentText.current.get(n) ?? "").trim(),
      }))
      .filter((c) => c.text);
    if (!list.length) return void toast("Type a comment under a line first");
    setSending(true);
    try {
      await onComments(list, want);
      setMode(false);
    } catch (e) {
      toast.error(message(e));
    } finally {
      setSending(false);
    }
  };

  /** Lines selected go along with a message to the agent. */
  const choose = (v: EditorView) => {
    const sel = v.state.selection.main;
    if (sel.empty || v.state.selection.ranges.length > 1) {
      onPick?.(null);
      return setChosen(null);
    }
    const a = v.state.doc.lineAt(sel.from).number;
    // A selection that ends at a line's start (a triple-click) ends on the line before.
    const atStart = v.state.doc.lineAt(sel.to).from === sel.to;
    const b = v.state.doc.lineAt(atStart ? sel.to - 1 : sel.to).number;
    onPick?.({ start: a, end: b, quote: v.state.sliceDoc(sel.from, sel.to) });
    // What find has put the selection on is not lines the person chose: the
    // keys would lie over the code that is being looked through.
    if (v.dom.querySelector(".fe-finds")?.contains(document.activeElement)) return setChosen(null);
    const head = v.coordsAtPos(sel.head);
    const box = host.current?.getBoundingClientRect();
    if (!head || !box) return setChosen(null);
    setChosen({
      left: Math.max(head.left - box.left, 56),
      top: head.bottom - box.top + 6,
    });
  };

  /** Why the lines selected are there, or without any the cursor's. */
  const askWhy = () => {
    const v = view.current;
    if (!v) return;
    const { from, to } = v.state.selection.main;
    const last = to > from && v.state.doc.lineAt(to).from === to ? to - 1 : to;
    const first = v.state.doc.lineAt(from);
    const top = v.coordsAtPos(first.from + (first.text.length - first.text.trimStart().length));
    const foot = v.coordsAtPos(last);
    const box = v.scrollDOM.getBoundingClientRect();
    // What is known is known of the file as saved.
    const saved = Text.of(base.current.split("\n"));
    const back = editsBetween(base.current, v.state.doc.toString()).invertedDesc;
    const start = saved.lineAt(back.mapPos(v.state.doc.lineAt(from).from, 1)).number;
    const end = Math.max(start, saved.lineAt(back.mapPos(last, -1)).number);
    setAsking({
      start,
      end,
      lines: Array.from({ length: end - start + 1 }, (_, i) => saved.line(start + i).text),
      box: {
        left: Math.max(top?.left ?? 0, v.contentDOM.getBoundingClientRect().left),
        top: Math.max(top?.top ?? box.top, box.top),
        bottom: Math.min(foot?.bottom ?? box.bottom, box.bottom),
      },
    });
  };

  // The latest handlers, for keys and listeners bound once with the editor.
  const act = useRef({ askWhy, save, setMode, sendComments, choose, keepDraft, tellChanged, commenting, onCursor, onBlame });
  act.current = { askWhy, save, setMode, sendComments, choose, keepDraft, tellChanged, commenting, onCursor, onBlame };

  useImperativeHandle(ref, () => ({
    save: () => void act.current.save(),
    goTo: (n) => {
      if (!view.current) return;
      goTo(view.current, n);
      view.current.focus();
    },
    toggleComments: () => act.current.setMode(!act.current.commenting),
    focus: () => view.current?.focus(),
    find: () => view.current && void openSearchPanel(view.current),
    replace: () => view.current && void findAndReplace(view.current),
    text,
  }));

  // The editor, made once per file.
  useEffect(() => {
    if (!host.current) return;
    const { centring, comments, note, numbers, wrap } = parts.current;
    const draft = readOnly ? null : readDraft(key);
    const start = draft?.text ?? disk;
    if (draft && draft.base !== disk) setStale(true);
    base.current = draft?.base ?? disk;
    const language = new Compartment();
    const field = commentField({
      words: (n) => commentText.current.get(n) ?? "",
      typed: (n, words) => commentText.current.set(n, words),
      remove: (n) => {
        commentText.current.delete(n);
        view.current?.dispatch({ effects: dropComment.of(n) });
        view.current?.focus();
      },
      send: () => void act.current.sendComments("send"),
    });
    let drafting = 0;
    // What has changed since the text was saved, for finding a place in the
    // text on screen in the one the index knows.
    let edits: { text: string; saved: Text; since: ChangeSet } | null = null;
    const was = line ? undefined : places.get(key);
    const fits = was && was.length === start.length ? was : undefined;
    const v = new EditorView({
      parent: host.current,
      scrollTo: fits?.scroll as StateEffect<never> | undefined,
      state: EditorState.create({
        doc: start,
        selection: fits ? EditorSelection.single(fits.anchor, fits.head) : undefined,
        extensions: [
          numbers.of(shows.numbers ? lineNumbers() : []),
          wrap.of(shows.wrap ? EditorView.lineWrapping : []),
          foldGutter({ openText: "⌄", closedText: "›" }),
          highlightActiveLineGutter(),
          highlightSpecialChars(),
          history(),
          drawSelection(),
          dropCursor(),
          EditorState.allowMultipleSelections.of(true),
          EditorState.readOnly.of(readOnly),
          // ⌘-click goes to a definition, so ⌥-click adds a cursor.
          EditorView.clickAddsSelectionRange.of((e) => e.altKey),
          indentOnInput(),
          indentUnit.of("    "),
          EditorState.tabSize.of(4),
          language.of([]),
          syntaxHighlighting(colours),
          nameColours(file),
          colourAhead,
          bracketMatching(),
          closeBrackets(),
          autocompletion({ activateOnTyping: false }),
          rectangularSelection(),
          crosshairCursor(),
          highlightActiveLine(),
          highlightSelectionMatches({ wholeWords: true, minSelectionLength: 2 }),
          search({ top: true, literal: true, createPanel: findLine }),
          centring.of(centred ? typewriter : []),
          comments.of([]),
          field,
          note.of([]),
          keymap.of([
            { key: "Meta-y", preventDefault: true, run: () => (act.current.askWhy(), true) },
            { key: "Mod-s", preventDefault: true, run: () => (void act.current.save(), true) },
            {
              key: "Escape",
              run: (v) => {
                const sel = v.state.selection;
                if (act.current.commenting) return (act.current.setMode(false), true);
                if (sel.ranges.length < 2 && sel.main.empty) return false;
                v.dispatch({ selection: EditorSelection.single(sel.main.head) });
                return true;
              },
            },
            ...closeBracketsKeymap,
            { key: "Mod-Alt-f", run: findAndReplace, scope: "editor search-panel", preventDefault: true },
            ...searchKeymap,
            ...historyKeymap,
            indentWithTab,
            ...editing,
          ]),
          look,
          EditorView.updateListener.of((u) => {
            if (u.startState.field(field) !== u.state.field(field)) setCommentLines(u.state.field(field));
            if (u.docChanged) {
              if (edits) edits.since = edits.since.compose(u.changes);
              act.current.tellChanged(u.state.doc.length !== base.current.length || u.state.doc.toString() !== base.current);
              if (!u.transactions.some((t) => t.annotation(fromDisk))) {
                window.clearTimeout(drafting);
                drafting = window.setTimeout(() => act.current.keepDraft(), 600);
              }
            }
            if (u.selectionSet || u.docChanged) {
              act.current.choose(u.view);
              act.current.onCursor?.(lineNow(u.view));
            }
          }),
        ],
      }),
    });
    view.current = v;
    setSurface(
      editorSurface(v, () => {
        if (edits?.text !== base.current) {
          const saved = Text.of(base.current.split("\n"));
          edits = { text: base.current, saved, since: editsBetween(base.current, v.state.doc.toString()) };
        }
        return edits;
      }),
    );
    changed.current = false;
    tellChanged(start !== base.current);
    if (line) goTo(v, line);
    onCursor?.(lineNow(v));
    let frame = 0;
    const scrolled = () => {
      if (!frame) frame = requestAnimationFrame(() => ((frame = 0), act.current.onCursor?.(lineNow(v))));
    };
    v.scrollDOM.addEventListener("scroll", scrolled, { passive: true });
    // Not while a dialog is up, or the person is writing to the agent.
    if (!document.activeElement?.closest("[role=dialog], .agent-panel")) v.focus();
    let live = true;
    void languageFor(file).then((lang) => {
      if (live && lang) v.dispatch({ effects: language.reconfigure(lang) });
    });
    return () => {
      live = false;
      window.clearTimeout(drafting);
      if (!readOnly) act.current.keepDraft();
      const { anchor, head } = v.state.selection.main;
      places.delete(key);
      places.set(key, { scroll: v.scrollSnapshot(), anchor, head, length: v.state.doc.length });
      if (places.size > 60) places.delete(places.keys().next().value!);
      cancelAnimationFrame(frame);
      v.destroy();
      view.current = null;
      setSurface(null);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, readOnly]);

  // Asked for another line of the file already open.
  const opened = useRef(line);
  useEffect(() => {
    if (line && line !== opened.current && view.current) goTo(view.current, line);
    opened.current = line;
  }, [line]);

  // The file changed on disk (an agent's edit, a pull): follow it, unless
  // there are edits here to lose.
  useEffect(() => {
    const v = view.current;
    if (!v || disk === base.current) return;
    const now = v.state.doc.toString();
    if (now !== base.current && now !== disk) return setStale(true);
    base.current = disk;
    const edit = editBetween(now, disk);
    if (edit) v.dispatch({ changes: edit, annotations: [fromDisk.of(true), Transaction.addToHistory.of(false)] });
    tellChanged(false);
    dropDraft(key);
    setStale(false);
    setSaves((n) => n + 1);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [disk]);

  // Who last changed the line the cursor is on, at its end. Lines count from
  // the text on disk.
  useEffect(() => {
    const v = view.current;
    if (!v) return;
    const origin = Text.of(base.current.split("\n"));
    const since = editsBetween(base.current, v.state.doc.toString());
    v.dispatch({
      effects: parts.current.note.reconfigure(blame ? blameView(origin, since, blame, shows, (n, l) => act.current.onBlame?.(n, l)) : []),
    });
  }, [blame, saves, key, readOnly, shows]);
  useEffect(() => {
    view.current?.dispatch({
      effects: [
        parts.current.numbers.reconfigure(shows.numbers ? lineNumbers() : []),
        parts.current.wrap.reconfigure(shows.wrap ? EditorView.lineWrapping : []),
      ],
    });
  }, [shows]);

  // View ▸ Typewriter Scrolling and ⌘K switch it.
  useEffect(() => {
    const flip = () => {
      setCentred((x) => {
        toast(x ? "Typewriter scrolling off" : "Typewriter scrolling on: the line you type on stays in the middle", {
          id: "typewriter",
          duration: 1800,
        });
        return !x;
      });
      view.current?.focus();
    };
    window.addEventListener("codenib:typewriter", flip);
    return () => window.removeEventListener("codenib:typewriter", flip);
  }, []);
  useEffect(() => {
    view.current?.dispatch({ effects: parts.current.centring.reconfigure(centred ? typewriter : []) });
    try {
      localStorage.setItem(TYPEWRITER, centred ? "on" : "off");
    } catch {
      // Forgotten next time only.
    }
  }, [centred]);

  // ⌘F and the Find menu from anywhere in the window search this file.
  useEffect(() => {
    const find = (e: Event) => {
      const v = view.current;
      if (!v) return;
      const id = (e as CustomEvent<string>).detail;
      v.focus();
      if (id === "find-next") findNext(v);
      else if (id === "find-previous") findPrevious(v);
      else openSearchPanel(v);
    };
    window.addEventListener("codenib:editor-find", find);
    return () => window.removeEventListener("codenib:editor-find", find);
  }, []);

  // The outline palette, of the text as it is now: the cursor goes to the
  // symbol highlighted, and back to where it was if none is chosen.
  useEffect(() => {
    let was: { anchor: number; head: number; scroll: StateEffect<unknown> } | null = null;
    return onOutline(
      (ask) => {
        const v = view.current;
        if (!v) return;
        ask.text = v.state.doc.toString();
        ask.line = lineNow(v);
      },
      (p) => {
        const v = view.current;
        if (!v) return;
        if (p.to === "show") {
          const { anchor, head } = v.state.selection.main;
          was ??= { anchor, head, scroll: v.scrollSnapshot() };
          return goTo(v, p.line);
        }
        if (p.to === "scroll") {
          const { anchor, head } = v.state.selection.main;
          was ??= { anchor, head, scroll: v.scrollSnapshot() };
          v.scrollDOM.scrollTop += p.by;
          p.line = lineSeen(v);
          return;
        }
        if (p.to === "back") {
          if (was) v.dispatch({ selection: EditorSelection.single(was.anchor, was.head), effects: was.scroll });
        } else {
          goTo(v, p.line);
          p.taken = true;
        }
        was = null;
        // After the palette has put focus back where it was.
        window.setTimeout(() => v.focus(), 50);
      },
    );
  }, []);

  const loadDisk = () => {
    const v = view.current;
    if (!v) return;
    base.current = disk;
    v.dispatch({ changes: { from: 0, to: v.state.doc.length, insert: disk }, annotations: fromDisk.of(true) });
    dropDraft(key);
    setStale(false);
    setSaves((n) => n + 1);
  };
  const keepMine = () => {
    base.current = disk;
    setStale(false);
    setSaves((n) => n + 1);
    keepDraft();
  };

  return (
    <section className="file-editor" data-commenting={commenting ? "yes" : undefined} aria-label={`The file ${file}`}>
      {stale && (
        <div className="fe-strip" role="status">
          <span>The file changed on disk, and you have edits not saved.</span>
          <button type="button" onClick={loadDisk}>
            Load it
          </button>
          <button type="button" onClick={keepMine}>
            Keep mine
          </button>
        </div>
      )}
      {commenting && (
        <div className="fe-strip" role="status">
          <span>
            {commentLines.length === 0
              ? "Click a line to comment on it"
              : `${commentLines.length} ${commentLines.length === 1 ? "comment" : "comments"}`}
          </span>
          {commentLines.length > 0 && (
            <>
              <button type="button" disabled={sending} onClick={() => void sendComments("send")}>
                Send <Kbd>⌘↩</Kbd>
              </button>
              <button type="button" disabled={sending} onClick={() => void sendComments("note")}>
                Save as notes
              </button>
            </>
          )}
          <button type="button" onClick={() => setMode(false)}>
            Done
          </button>
        </div>
      )}
      <div className="fe-body" ref={host}>
        {chosen && !asking && !commenting && (
          <div className="fe-ask-at" style={{ top: `min(${chosen.top}px, 100% - 38px)` }}>
            <span style={{ flexBasis: chosen.left }} />
            <div className="fe-ask" onMouseDown={(e) => e.preventDefault()}>
              <button type="button" title="Why these lines are here: what they were written for, what uses them, which docs describe them" onClick={askWhy}>
                Why <Kbd>⌘Y</Kbd>
              </button>
              {!agentOpen && (
                <button type="button" aria-label="Ask about the selected lines" onClick={() => askAgent()}>
                  Ask <Kbd>⌘L</Kbd>
                </button>
              )}
            </div>
          </div>
        )}
      </div>
      {asking && (
        <Origin
          repo={repo}
          file={file}
          at={at}
          checkout={checkout}
          asking={asking}
          onOpen={(task, lines) => onOrigin?.(task, lines)}
          onClose={(back) => {
            setAsking(null);
            if (back) view.current?.focus();
          }}
        />
      )}
      {surface && (
        <CodeNav repo={repo} file={file} at={at} checkout={checkout} line={line} surface={surface} text={disk} />
      )}
    </section>
  );
}
