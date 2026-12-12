import { syntaxTree } from "@codemirror/language";
import { type EditorState, type Extension, Facet, Prec, RangeSetBuilder, StateEffect, StateField, type Text } from "@codemirror/state";
import { Decoration, type DecorationSet, EditorView, ViewPlugin, type ViewUpdate } from "@codemirror/view";

// Colour for names that the grammar alone calls plain variables: an imported
// class, a module, a constant. What CodeNib's index knows of a name comes
// first; where it knows nothing (another package's names, a language without
// an index), the way the name is written and imported says what it is.

type Look = "type" | "fn" | "mod" | "const" | "self";

const marks = Object.fromEntries(
  (["type", "fn", "mod", "const", "self"] as const).map((look) => [look, Decoration.mark({ class: `nm-${look}` })]),
) as Record<Look, Decoration>;

const CONSTANT = /^_*[A-Z][A-Z0-9_]+$/;
const TYPE = /^_*[A-Z]/;

/** How a name is written: LIMIT, Session, or neither. */
function written(word: string): Look | null {
  if (CONSTANT.test(word) && word.replace(/_/g, "").length > 1) return "const";
  return TYPE.test(word) ? "type" : null;
}

// ---------- what the index knows

/** A name in a file's saved text: its line, its columns, and what it is. */
export type KnownName = [line: number, start: number, end: number, kind: string];

const KINDS: Record<string, Look> = { class: "type", function: "fn", method: "fn", module: "mod", variable: "mod", attribute: "mod" };

const setKnown = StateEffect.define<DecorationSet>();
const known = StateField.define<DecorationSet>({
  create: () => Decoration.none,
  update(set, tr) {
    let next = set.map(tr.changes);
    for (const e of tr.effects) if (e.is(setKnown)) next = e.value;
    return next;
  },
  provide: (field) => EditorView.decorations.from(field),
});

/** Colour the names the index knows. `place` finds a position of the saved
 *  text in the text on screen. */
export function paintNames(view: EditorView, names: KnownName[], saved: Text, place: (pos: number) => number) {
  const doc = view.state.doc;
  const found: { from: number; to: number; look: Look }[] = [];
  for (const [line, start, end, kind] of names) {
    if (!(kind in KINDS) || line > saved.lines) continue;
    const at = saved.line(line).from;
    const word = saved.sliceString(at + start, at + end);
    const from = place(at + start);
    // A name edited since is left to the grammar.
    if (!/^[\w$]+$/.test(word) || doc.sliceString(from, from + word.length) !== word) continue;
    const look = kind === "variable" || kind === "attribute" ? (written(word) ?? "mod") : KINDS[kind];
    found.push({ from, to: from + word.length, look });
  }
  found.sort((a, b) => a.from - b.from);
  const builder = new RangeSetBuilder<Decoration>();
  let last = -1;
  for (const { from, to, look } of found) {
    if (from < last) continue;
    builder.add(from, to, marks[look]);
    last = to;
  }
  view.dispatch({ effects: setKnown.of(builder.finish()) });
}

// ---------- what the text itself says

const NAMES = new Set(["VariableName", "VariableDefinition", "PropertyName", "Identifier"]);
const IMPORTS = new Set(["ImportStatement", "ImportDeclaration"]);
const BODIES = new Set(["FunctionDefinition", "ClassDefinition", "FunctionDeclaration", "ClassDeclaration"]);
const PYTHON_TYPES = new Set("str int float bool bytes list dict set tuple frozenset complex object".split(" "));

const isPython = Facet.define<boolean, boolean>({ combine: (values) => values[0] ?? false });

type Node = ReturnType<typeof syntaxTree>["topNode"];

/** The names an import statement has, and what each is. */
function imported(node: Node, state: EditorState, called: (word: string) => boolean): { node: Node; word: string; look: Look }[] {
  const found: { node: Node; word: string; look: Look }[] = [];
  // Python's `from a.b import C`: what comes before `import` is a module, as
  // is everything after a plain one. Elsewhere they are names of either kind.
  const python = node.name === "ImportStatement";
  const from = python && node.firstChild?.name === "from";
  let naming = !python;
  const walk = (parent: Node) => {
    for (let child = parent.firstChild; child; child = child.nextSibling) {
      if (child.name === "import" && from) naming = true;
      else if (NAMES.has(child.name)) {
        const word = state.sliceDoc(child.from, child.to);
        const look = naming ? (written(word) ?? (called(word) ? "fn" : "mod")) : "mod";
        found.push({ node: child, word, look });
      } else if (child.firstChild) walk(child);
    }
  };
  walk(node);
  return found;
}

const guessed = ViewPlugin.fromClass(
  class {
    decorations: DecorationSet;
    /** Names the file imports. */
    private names = new Map<string, Look>();
    private calls = new Map<string, boolean>();
    constructor(view: EditorView) {
      this.collect(view.state);
      this.decorations = this.draw(view);
    }
    update(u: ViewUpdate) {
      const parsed = syntaxTree(u.startState) !== syntaxTree(u.state);
      if (parsed) this.collect(u.state);
      if (parsed || u.docChanged || u.viewportChanged) this.decorations = this.draw(u.view);
    }
    /** Whether the file calls a name, or decorates with it. */
    private called(state: EditorState, word: string): boolean {
      let is = this.calls.get(word);
      if (is === undefined) {
        is = new RegExp(`(^|[^\\w.])${word.replace(/\$/g, "\\$")}\\s*\\(|@${word.replace(/\$/g, "\\$")}\\b`, "m").test(state.doc.toString());
        this.calls.set(word, is);
      }
      return is;
    }
    private collect(state: EditorState) {
      this.names.clear();
      syntaxTree(state).iterate({
        enter: (ref) => {
          if (BODIES.has(ref.name)) return false;
          if (!IMPORTS.has(ref.name)) return;
          for (const { word, look } of imported(ref.node, state, (w) => this.called(state, w))) this.names.set(word, look);
          return false;
        },
      });
    }
    private look(node: Node, state: EditorState): Look | null {
      const word = state.sliceDoc(node.from, node.to);
      const parent = node.parent;
      const python = state.facet(isPython);
      if (python && (word === "self" || word === "cls") && node.name === "VariableName") return "self";
      const look = written(word);
      if (look) return look;
      if (node.name === "PropertyName") return null;
      if (parent?.name === "Decorator" && node.nextSibling?.name !== ".") return "fn";
      // A call has its colour from the grammar.
      if (/^CallExpression/.test(parent?.name ?? "") && parent!.from === node.from) return null;
      if (python && PYTHON_TYPES.has(word)) return "type";
      // A keyword argument, a parameter or a field only shares the import's name.
      const next = node.nextSibling?.name;
      if (parent?.name === "ParamList" || next === "TypeDef" || next === "AssignOp") return null;
      return this.names.get(word) ?? null;
    }
    private draw(view: EditorView): DecorationSet {
      const { state } = view;
      const builder = new RangeSetBuilder<Decoration>();
      let last = -1;
      const add = (from: number, to: number, look: Look) => {
        if (from < last) return;
        builder.add(from, to, marks[look]);
        last = to;
      };
      for (const range of view.visibleRanges)
        syntaxTree(state).iterate({
          from: range.from,
          to: range.to,
          enter: (ref) => {
            if (IMPORTS.has(ref.name)) {
              for (const it of imported(ref.node, state, (w) => this.called(state, w))) add(it.node.from, it.node.to, it.look);
              return false;
            }
            if (!NAMES.has(ref.name)) return;
            const look = this.look(ref.node, state);
            if (look) add(ref.from, ref.to, look);
          },
        });
      return builder.finish();
    }
  },
  { decorations: (plugin) => plugin.decorations },
);

/** Colours for names in a file. The index's are the inner ones, so they show
 *  where both have one. */
export function nameColours(file: string): Extension {
  return [isPython.of(/\.pyi?$/i.test(file)), guessed, Prec.low(known)];
}
