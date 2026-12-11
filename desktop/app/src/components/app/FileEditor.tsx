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
import { highlightSelectionMatches, search, searchKeymap } from "@codemirror/search";
import { Annotation, ChangeSet, Compartment, EditorSelection, EditorState, StateEffect, StateField, Text } from "@codemirror/state";
import {
  crosshairCursor,
  Decoration,
  type DecorationSet,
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
import { MessageSquarePlus, MessageSquareText, NotebookPen, PencilLine, Save, Send, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Kbd } from "@/components/ui/kbd";
import { message } from "@/lib/backend";
import { withPlace } from "@/lib/places";
import { refreshUncommitted } from "@/lib/uncommitted";
import { repoPath, useStore } from "@/lib/store";

/** Unsaved text from an earlier close, and the file it was typed over. */
export type Draft = { base: string; text: string };

/** Lines chosen in the editor, to ask the agent about or have it change. */
export type EditorPick = { start: number; end: number; quote: string; want: "ask" | "change" };

/** A comment typed under a line in comment mode. */
export type LineComment = { line: number; quote: string; text: string };

/* ---------- comment mode ----------
 * As in an agent editor: the file is read-only, a click on a line opens a
 * comment under it, and the comments go out together. The boxes are plain
 * DOM inside the editor; their text is mirrored out through `hooks`. */

type CommentHooks = {
  typed: (line: number, text: string) => void;
  remove: (line: number) => void;
  send: () => void;
};
const addComment = StateEffect.define<number>();
const dropComment = StateEffect.define<number>();
const clearComments = StateEffect.define<null>();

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
  toDOM() {
    const box = document.createElement("div");
    box.className = "fe-comment";
    box.contentEditable = "false";
    const head = document.createElement("div");
    head.className = "fe-comment-head";
    head.textContent = `Line ${this.line}`;
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "fe-comment-x";
    remove.title = "Remove this comment";
    remove.setAttribute("aria-label", `Remove the comment on line ${this.line}`);
    remove.textContent = "×";
    remove.onclick = () => this.hooks.remove(this.line);
    head.append(remove);
    const area = document.createElement("textarea");
    area.rows = 2;
    area.placeholder = "Comment on this line… ⌘↩ sends them all";
    area.setAttribute("aria-label", `Comment on line ${this.line}`);
    area.oninput = () => this.hooks.typed(this.line, area.value);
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
    box.append(head, area);
    window.setTimeout(() => area.focus({ preventScroll: true }), 0);
    return box;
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

/** In comment mode the file is read-only and a click on a line comments on it. */
const commentClicks = [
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
      // A line already commented on: back to its box.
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

/** The read view's colours, so a file keeps its look when it is edited. */
const colours = HighlightStyle.define([
  { tag: [t.keyword, t.controlKeyword, t.operatorKeyword, t.moduleKeyword, t.definitionKeyword], color: "var(--hl-kw)" },
  { tag: [t.function(t.variableName), t.function(t.propertyName), t.macroName], color: "var(--hl-fn)" },
  { tag: [t.typeName, t.className, t.namespace, t.tagName], color: "var(--hl-type)" },
  { tag: [t.string, t.special(t.string), t.regexp, t.character], color: "var(--hl-str)" },
  { tag: [t.number, t.bool, t.null, t.atom], color: "var(--hl-num)" },
  { tag: [t.comment, t.lineComment, t.blockComment, t.docComment], color: "var(--hl-com)", fontStyle: "italic" },
  { tag: [t.attributeName, t.propertyName, t.labelName], color: "var(--hl-attr)" },
  { tag: [t.heading], fontWeight: "600", color: "var(--hl-fn)" },
  { tag: [t.link, t.url], color: "var(--hl-attr)", textDecoration: "underline" },
  { tag: [t.emphasis], fontStyle: "italic" },
  { tag: [t.strong], fontWeight: "600" },
]);

/** The window's own surface, type and lines, light or dark. */
const look = EditorView.theme({
  "&": { height: "100%", fontSize: "13px", backgroundColor: "var(--code-bg)", color: "var(--ink-2)" },
  ".cm-scroller": { fontFamily: "var(--font-mono)", lineHeight: "20px" },
  ".cm-content": { padding: "10px 0", caretColor: "var(--ink)" },
  ".cm-gutters": { backgroundColor: "var(--code-bg)", color: "var(--muted-ink)", border: "none" },
  ".cm-lineNumbers .cm-gutterElement": { padding: "0 12px 0 16px", minWidth: "44px" },
  ".cm-activeLine": { backgroundColor: "color-mix(in oklab, var(--ink) 5%, transparent)" },
  ".cm-activeLineGutter": { backgroundColor: "transparent", color: "var(--ink)" },
  ".cm-cursor, .cm-dropCursor": { borderLeftColor: "var(--ink)", borderLeftWidth: "2px" },
  "&.cm-focused .cm-selectionBackground, .cm-selectionBackground, ::selection": {
    backgroundColor: "color-mix(in oklab, var(--nib) 28%, transparent) !important",
  },
  ".cm-selectionMatch": { backgroundColor: "color-mix(in oklab, var(--mark) 22%, transparent)" },
  ".cm-matchingBracket": { backgroundColor: "color-mix(in oklab, var(--nib) 20%, transparent)", outline: "none" },
  ".cm-foldGutter .cm-gutterElement": { padding: "0 4px", color: "var(--muted-ink)" },
  ".cm-panels": { backgroundColor: "var(--sheet)", color: "var(--ink)", borderColor: "var(--line-soft)" },
  ".cm-panels-top": { borderBottom: "1px solid var(--line-soft)" },
  ".cm-search": {
    display: "flex",
    flexWrap: "wrap",
    alignItems: "center",
    gap: "6px",
    padding: "6px 10px",
    fontSize: "13px",
  },
  ".cm-search input, .cm-search button": { font: "inherit", margin: 0 },
  ".cm-search br": { display: "none" },
  ".cm-search .cm-textfield[name=search]": { flex: "1 1 220px" },
  ".cm-search .cm-textfield[name=replace]": { flex: "1 1 180px" },
  ".cm-search .cm-button": { textTransform: "capitalize" },
  ".cm-textfield": {
    height: "26px",
    padding: "0 8px",
    border: "1px solid var(--line)",
    borderRadius: "6px",
    backgroundColor: "var(--code-bg)",
    color: "var(--ink)",
  },
  ".cm-button": {
    height: "26px",
    padding: "0 10px",
    border: "1px solid var(--line)",
    borderRadius: "6px",
    backgroundImage: "none",
    backgroundColor: "transparent",
    color: "var(--ink-2)",
  },
  ".cm-search label": {
    display: "inline-flex",
    alignItems: "center",
    gap: "4px",
    fontSize: "12.5px",
    color: "var(--muted-ink)",
  },
  ".cm-search [name=close]": { marginLeft: "auto", color: "var(--muted-ink)", background: "none", border: "none" },
  ".cm-searchMatch": { backgroundColor: "color-mix(in oklab, var(--mark) 30%, transparent)" },
  ".cm-searchMatch-selected": { backgroundColor: "color-mix(in oklab, var(--mark) 62%, transparent)" },
  ".cm-blame": {
    marginLeft: "2.5em",
    color: "var(--muted-ink)",
    opacity: "0.75",
    fontFamily: "var(--font-sans)",
    fontSize: "12.5px",
    whiteSpace: "pre",
    pointerEvents: "none",
  },
  ".cm-blame.is-mine": { color: "var(--nib)", opacity: "0.9" },
  ".cm-tooltip": { backgroundColor: "var(--sheet)", border: "1px solid var(--line)", borderRadius: "6px" },
});

/** Says the blame arrived, so the current line's note is drawn again. */
const blameArrived = Annotation.define<boolean>();

/** Who last changed the current line, faint at its end, as an editor shows
 *  inline blame. */
class BlameNote extends WidgetType {
  constructor(
    readonly text: string,
    readonly mine: boolean,
  ) {
    super();
  }
  eq(other: BlameNote) {
    return other.text === this.text && other.mine === this.mine;
  }
  toDOM() {
    const note = document.createElement("span");
    note.className = this.mine ? "cm-blame is-mine" : "cm-blame";
    note.textContent = this.text;
    return note;
  }
  ignoreEvent() {
    return true;
  }
}

/** The current line's blame. `since` holds the edits made since the file was
 *  read, so a line keeps its blame when lines above it change, and a line
 *  you changed says so. Without `since` (edits restored from a draft) there
 *  is no telling which lines are yours: no note. */
function inlineBlame(
  origin: Text,
  start: ChangeSet | null,
  blameOf: (line: number) => string | null,
  shown: () => boolean,
) {
  let since = start;
  let back: ChangeSet | null = null;
  return ViewPlugin.fromClass(
    class {
      decorations: DecorationSet;
      constructor(v: EditorView) {
        this.decorations = this.draw(v);
      }
      update(u: ViewUpdate) {
        if (u.docChanged && since) {
          since = since.compose(u.changes);
          back = null;
        }
        if (u.docChanged || u.selectionSet || u.transactions.some((t) => t.annotation(blameArrived)))
          this.decorations = this.draw(u.view);
      }
      draw(v: EditorView): DecorationSet {
        const sel = v.state.selection;
        if (!shown() || !since || sel.ranges.length > 1 || !sel.main.empty) return Decoration.none;
        const line = v.state.doc.lineAt(sel.main.head);
        back ??= since.invert(origin);
        let text: string | null;
        let mine = false;
        // `back` maps this text to the file as read: its changed ranges are
        // in this text. Text typed on the line, or removed from inside it,
        // makes it yours; an insertion that only ends where it starts does not.
        let changed = false;
        back.iterChangedRanges((from, to) => {
          if (from === to ? from > line.from && from <= line.to : from < line.to && to > line.from) changed = true;
          else if (line.from === line.to && from <= line.from && to > line.from) changed = true;
        });
        if (changed) {
          text = "You · not saved";
          mine = true;
        } else {
          text = blameOf(origin.lineAt(back.mapPos(line.from)).number);
        }
        if (!text) return Decoration.none;
        return Decoration.set([Decoration.widget({ widget: new BlameNote(text, mine), side: 1 }).range(line.to)]);
      }
    },
    { decorations: (p) => p.decorations },
  );
}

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
    case "c":
    case "h":
    case "cc":
    case "cpp":
    case "cxx":
    case "hpp":
      return (await import("@codemirror/lang-cpp")).cpp();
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

/** The whole file, editable in place, as a code editor: syntax colour while
 *  typing, several cursors (⌥-click, ⌘D for the next match, ⌥-drag for a
 *  column), find and replace (⌘F), brackets closed and matched, indentation
 *  kept. ⌘S saves to the checkout; Esc closes (unsaved edits come back with
 *  Undo). Lines selected can still go to the agent: "Ask about lines". */
export function FileEditor({
  repo,
  file,
  draft,
  onClose,
  onPick,
  onComments,
  blame,
  lineNote = true,
  at = "",
}: {
  repo: string;
  file: string;
  /** The worktree it is in; "" for the Wiki's own checkout. */
  at?: string;
  /** Edits closed without saving, brought back by Undo. */
  draft?: Draft | null;
  /** The saved text, or null; closing with edits unsaved passes them as `left`. */
  onClose: (saved: string | null, left?: Draft) => void;
  /** Lines chosen to ask the agent about or have it change. */
  onPick?: (pick: EditorPick) => void;
  /** Who last changed a line of the file as read (1-based), once known. */
  blame?: (line: number) => string | null;
  /** Whether the current line carries its note (who changed it, or "You"). */
  lineNote?: boolean;
  /** Comments typed in comment mode: one change request, or a note each. */
  onComments?: (comments: LineComment[], want: "change" | "note") => Promise<void>;
}) {
  const { data, call } = useStore();
  const d = data[repo];
  const [opened, setOpened] = useState<string | null>(null);
  const [changed, setChanged] = useState(false);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [chosen, setChosen] = useState<{ pick: EditorPick; left: number; top: number } | null>(null);
  const host = useRef<HTMLDivElement>(null);
  const [centred, setCentred] = useState(() => localStorage.getItem(TYPEWRITER) === "on");
  const centring = useRef(new Compartment());
  const commentMode = useRef(new Compartment());
  const [commenting, setCommenting] = useState(false);
  const [commentLines, setCommentLines] = useState<number[]>([]);
  const commentText = useRef(new Map<number, string>());
  const [sending, setSending] = useState(false);
  const view = useRef<EditorView | null>(null);
  // The latest handlers, for keys and listeners bound once with the editor.
  const act = useRef({
    save: () => {},
    close: () => {},
    offer: (_v: EditorView) => {},
    blame: undefined as ((line: number) => string | null) | undefined,
    lineNote: true,
    commenting: false,
    stopCommenting: () => {},
    sendComments: () => {},
  });

  useEffect(() => {
    const path = repoPath(d, withPlace(`/files/raw?path=${encodeURIComponent(file)}`, at));
    if (!path) return;
    let live = true;
    call<{ content: string }>(repo, "GET", path)
      .then((r) => {
        if (!live) return;
        if (draft && draft.base !== r.content) toast("The file changed on disk since; your unsaved edits no longer apply");
        setOpened(r.content);
      })
      .catch((e) => live && setError(message(e)));
    return () => {
      live = false;
    };
    // Opened once per file.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [repo, file, at]);

  // The editor, made once the file is read.
  useEffect(() => {
    if (opened === null || !host.current) return;
    const start = draft && draft.base === opened ? draft.text : opened;
    const language = new Compartment();
    const origin = Text.of(opened.split("\n"));
    const comments = commentField({
      typed: (line, text) => commentText.current.set(line, text),
      remove: (line) => {
        commentText.current.delete(line);
        view.current?.dispatch({ effects: dropComment.of(line) });
        view.current?.focus();
      },
      send: () => act.current.sendComments(),
    });
    const keys = keymap.of([
      { key: "Mod-s", preventDefault: true, run: () => (act.current.save(), true) },
      {
        key: "Escape",
        run: (v) => {
          // Several cursors or a selection go back to one cursor first.
          const sel = v.state.selection;
          if (sel.ranges.length > 1 || !sel.main.empty) {
            v.dispatch({ selection: EditorSelection.single(sel.main.head) });
            return true;
          }
          if (act.current.commenting) {
            act.current.stopCommenting();
            return true;
          }
          act.current.close();
          return true;
        },
      },
      ...closeBracketsKeymap,
      ...searchKeymap,
      ...historyKeymap,
      indentWithTab,
      ...defaultKeymap,
    ]);
    const v = new EditorView({
      parent: host.current,
      state: EditorState.create({
        doc: start,
        extensions: [
          lineNumbers(),
          foldGutter({ openText: "⌄", closedText: "›" }),
          highlightActiveLineGutter(),
          highlightSpecialChars(),
          history(),
          drawSelection(),
          dropCursor(),
          EditorState.allowMultipleSelections.of(true),
          indentOnInput(),
          indentUnit.of("    "),
          EditorState.tabSize.of(4),
          language.of([]),
          syntaxHighlighting(colours),
          bracketMatching(),
          closeBrackets(),
          autocompletion({ activateOnTyping: false }),
          rectangularSelection(),
          crosshairCursor(),
          highlightActiveLine(),
          highlightSelectionMatches({ wholeWords: true, minSelectionLength: 2 }),
          search({ top: true }),
          centring.current.of(centred ? typewriter : []),
          commentMode.current.of([]),
          comments,
          inlineBlame(
            origin,
            start === opened ? ChangeSet.empty(origin.length) : null,
            (n) => act.current.blame?.(n) ?? null,
            () => act.current.lineNote,
          ),
          keys,
          look,
          EditorView.updateListener.of((u) => {
            if (u.startState.field(comments) !== u.state.field(comments)) setCommentLines(u.state.field(comments));
            if (u.docChanged) setChanged(u.state.doc.toString() !== opened);
            if (u.selectionSet || u.docChanged) act.current.offer(u.view);
          }),
        ],
      }),
    });
    view.current = v;
    setChanged(start !== opened);
    v.focus();
    let live = true;
    void languageFor(file).then((lang) => {
      if (live && lang) v.dispatch({ effects: language.reconfigure(lang) });
    });
    return () => {
      live = false;
      v.destroy();
      view.current = null;
    };
    // Made once per opened file.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [opened, file]);

  /** A non-empty selection offers "Ask about lines a–b" beside it. */
  const offer = (v: EditorView) => {
    const sel = v.state.selection.main;
    if (!onPick || sel.empty || v.state.selection.ranges.length > 1) return setChosen(null);
    const a = v.state.doc.lineAt(sel.from).number;
    // A selection that ends at a line's start (a triple-click) ends on the line before.
    const endsAtStart = sel.to > sel.from && v.state.doc.lineAt(sel.to).from === sel.to;
    const b = v.state.doc.lineAt(endsAtStart ? sel.to - 1 : sel.to).number;
    const at = v.coordsAtPos(sel.head);
    const box = host.current?.getBoundingClientRect();
    if (!at || !box) return setChosen(null);
    setChosen({
      pick: { start: a, end: b, quote: v.state.sliceDoc(sel.from, sel.to), want: "ask" },
      left: Math.min(Math.max(at.left - box.left, 56), box.width - 330),
      top: at.bottom - box.top + 6,
    });
  };

  const text = () => view.current?.state.doc.toString() ?? "";

  const save = async () => {
    if (opened === null || saving) return;
    const now = text();
    if (now === opened) return onClose(null);
    const path = repoPath(d, "/files/write");
    if (!path) return;
    setSaving(true);
    try {
      await call(repo, "POST", path, { path: file, expect: opened, text: now, at });
      toast.success(`Saved ${file.split("/").pop()}`);
      refreshUncommitted(repo, at);
      onClose(now);
    } catch (e) {
      toast.error(message(e));
    } finally {
      setSaving(false);
    }
  };

  // Closing never asks: unsaved edits can be brought back with Undo.
  const close = () => {
    const now = text();
    onClose(null, opened !== null && now !== opened ? { base: opened, text: now } : undefined);
  };
  const setMode = (on: boolean) => {
    setCommenting(on);
    setChosen(null);
    view.current?.dispatch({ effects: commentMode.current.reconfigure(on ? commentClicks : []) });
    if (!on) {
      commentText.current.clear();
      view.current?.dispatch({ effects: clearComments.of(null) });
      view.current?.focus();
    }
  };
  const sendComments = async (want: "change" | "note") => {
    const v = view.current;
    if (!v || !onComments || sending) return;
    const list = commentLines
      .map((line) => ({
        line,
        quote: v.state.doc.line(Math.min(line, v.state.doc.lines)).text,
        text: (commentText.current.get(line) ?? "").trim(),
      }))
      .filter((c) => c.text);
    if (!list.length) return toast("Type a comment under a line first");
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
  act.current = {
    save: () => void save(),
    close,
    offer,
    blame,
    lineNote,
    commenting,
    stopCommenting: () => setMode(false),
    sendComments: () => void sendComments("change"),
  };
  // View ▸ Typewriter Scrolling and ⌘K switch it, as Delta lists its cursor
  // position in View rather than on the editor's bar.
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
    view.current?.dispatch({ effects: centring.current.reconfigure(centred ? typewriter : []) });
    try {
      localStorage.setItem(TYPEWRITER, centred ? "on" : "off");
    } catch {
      // Forgotten next time only.
    }
  }, [centred]);
  // The blame arrives after the editor, and the note is shown or hidden from
  // the blame button: draw the current line's note again then.
  useEffect(() => {
    view.current?.dispatch({ annotations: blameArrived.of(true) });
  }, [blame, lineNote]);

  if (error) return <p className="file-error">{error}</p>;
  if (opened === null) return <p className="file-note-where">Opening the file to edit…</p>;
  return (
    <section className="file-editor" data-commenting={commenting ? "yes" : undefined} aria-label={`Editing ${file}`}>
      <header className="fe-head">
        {commenting ? (
          <>
            <span className="fe-state">
              {commentLines.length === 0
                ? "Click a line to comment on it"
                : `${commentLines.length} ${commentLines.length === 1 ? "comment" : "comments"}`}
            </span>
            <span className="fe-hint">Read-only · Esc to stop</span>
          </>
        ) : (
          <>
            <span className="fe-state">{changed ? "Edited, not saved" : "No changes yet"}</span>
            <span className="fe-hint">⌥-click or ⌘D for more cursors · ⌘F find</span>
          </>
        )}
        {onComments && (
          <Button
            size="sm"
            variant="ghost"
            className="fe-toggle"
            aria-pressed={commenting}
            title="Comment on lines, then send the comments to the agent together"
            onClick={() => setMode(!commenting)}
          >
            <MessageSquarePlus /> Comment
          </Button>
        )}
        <span className="fe-actions">
          {commenting && commentLines.length > 0 && (
            <>
              <Button
                size="sm"
                variant="outline"
                disabled={sending}
                title="Keep each comment as a note on its line"
                onClick={() => void sendComments("note")}
              >
                <NotebookPen /> Save as notes
              </Button>
              <Button size="sm" disabled={sending} onClick={() => void sendComments("change")}>
                <Send /> Send as a change <Kbd className="kbd-on-primary">⌘↩</Kbd>
              </Button>
            </>
          )}
          <Button size="sm" variant="ghost" onClick={close}>
            <X /> Close <Kbd>Esc</Kbd>
          </Button>
          {!commenting && (
            <Button size="sm" onClick={() => void save()} disabled={saving || !changed}>
              <Save /> {saving ? "Saving…" : "Save"} <Kbd>⌘S</Kbd>
            </Button>
          )}
        </span>
      </header>
      <div className="fe-body" ref={host}>
        {chosen && onPick && (
          // Selected lines go to the agent, as a question or as a change,
          // like comments typed on code in an agent editor.
          <span className="fe-ask" style={{ left: chosen.left, top: chosen.top }} role="group" aria-label="Selected lines">
            {(["ask", "change"] as const).map((want) => (
              <button
                key={want}
                type="button"
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => {
                  onPick({ ...chosen.pick, want });
                  setChosen(null);
                }}
              >
                {want === "ask" ? <MessageSquareText /> : <PencilLine />}
                {want === "ask"
                  ? chosen.pick.start === chosen.pick.end
                    ? `Ask about line ${chosen.pick.start}`
                    : `Ask about lines ${chosen.pick.start}–${chosen.pick.end}`
                  : "Have the agent change it"}
              </button>
            ))}
          </span>
        )}
      </div>
    </section>
  );
}
