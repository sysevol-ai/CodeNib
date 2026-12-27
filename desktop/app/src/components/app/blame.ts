import { type ChangeSet, type EditorState, type Extension, Prec, StateField, type Text } from "@codemirror/state";
import { Decoration, type DecorationSet, type EditorView, gutter, GutterMarker, ViewPlugin, type ViewUpdate, WidgetType } from "@codemirror/view";
import type { CodeView } from "@/lib/codeView";

/** Who last changed a line, and with which commit. */
export interface LineNote {
  /** At the end of the line the cursor is on. */
  text: string;
  title?: string;
  /** In the blame column. */
  who: string;
  when: string;
  /** Lines of one commit share it. */
  sha: string;
  /** The agent that wrote it, and the thread it did so in, when known. */
  agent?: string;
  task?: string;
}

const UNSAVED: LineNote = { text: "You, not saved", who: "You", when: "now", sha: "unsaved" };

class EndNote extends WidgetType {
  constructor(readonly note: LineNote) {
    super();
  }
  eq(other: EndNote) {
    return other.note.text === this.note.text && other.note.title === this.note.title;
  }
  toDOM() {
    const note = document.createElement("span");
    note.className = "cm-blame";
    note.textContent = this.note.text;
    if (this.note.title) note.title = this.note.title;
    return note;
  }
  ignoreEvent() {
    return true;
  }
}

class WhoMark extends GutterMarker {
  constructor(
    readonly note: LineNote,
    readonly named: boolean,
  ) {
    super();
  }
  eq(other: WhoMark) {
    return other.note === this.note && other.named === this.named;
  }
  elementClass = "cm-who-line";
  toDOM() {
    const row = document.createElement("span");
    row.className = "cm-who-row";
    row.title = this.note.title ?? this.note.text;
    if (this.note.task) row.dataset.task = this.note.task;
    if (!this.named) return row;
    const who = row.appendChild(document.createElement("span"));
    who.textContent = this.note.who;
    const when = row.appendChild(document.createElement("span"));
    when.textContent = this.note.when;
    return row;
  }
}

class AgentMark extends GutterMarker {
  constructor(readonly note: LineNote) {
    super();
    this.elementClass = note.task ? "cm-agent-line is-thread" : "cm-agent-line";
  }
  eq(other: AgentMark) {
    return other.elementClass === this.elementClass && other.note.title === this.note.title;
  }
  toDOM() {
    const bar = document.createElement("span");
    bar.title = this.note.title ?? this.note.text;
    return bar;
  }
}

/** Blame as the person likes it shown. *since* holds the edits made since the
 *  file was read, so a line keeps its blame when lines above it change, and
 *  one they changed is theirs. */
export function blameView(
  origin: Text,
  since: ChangeSet,
  blameOf: (line: number) => LineNote | null,
  show: Pick<CodeView, "agents" | "blame">,
  onOpen: (note: LineNote, line: number) => void,
): Extension {
  const edits = StateField.define<{ since: ChangeSet; back?: ChangeSet }>({
    create: () => ({ since }),
    update: (was, tr) => (tr.docChanged ? { since: was.since.compose(tr.changes) } : was),
  });
  const noteAt = (state: EditorState, from: number, to: number): { note: LineNote; line: number } | null => {
    const now = state.field(edits);
    // Maps this text to the file as read: its changed ranges are in this
    // text. Text typed on the line, or removed from inside it, makes it
    // yours; an insertion that only ends where it starts does not.
    const back = (now.back ??= now.since.invert(origin));
    let changed = false;
    back.iterChangedRanges((a, b) => {
      if (a === b ? a > from && a <= to : a < to && b > from) changed = true;
      else if (from === to && a <= from && b > from) changed = true;
    });
    if (changed) return { note: UNSAVED, line: 0 };
    const line = origin.lineAt(back.mapPos(from)).number;
    const note = blameOf(line);
    return note && { note, line };
  };
  const parts: Extension[] = [edits];
  if (show.blame)
    parts.push(
      Prec.highest(
        gutter({
          class: "cm-who",
          lineMarker: (v, block) => {
            const here = noteAt(v.state, block.from, block.to);
            if (!here) return null;
            const line = v.state.doc.lineAt(block.from);
            const above = line.number > 1 ? v.state.doc.line(line.number - 1) : null;
            return new WhoMark(here.note, !above || noteAt(v.state, above.from, above.to)?.note.sha !== here.note.sha);
          },
          lineMarkerChange: (u) => u.docChanged,
          domEventHandlers: {
            click: (v, block) => {
              const here = noteAt(v.state, block.from, block.to);
              if (here?.line) onOpen(here.note, here.line);
              return !!here;
            },
          },
        }),
      ),
    );
  else
    parts.push(
      ViewPlugin.fromClass(
        class {
          decorations: DecorationSet;
          constructor(v: EditorView) {
            this.decorations = this.draw(v);
          }
          update(u: ViewUpdate) {
            if (u.docChanged || u.selectionSet) this.decorations = this.draw(u.view);
          }
          draw(v: EditorView): DecorationSet {
            const sel = v.state.selection;
            if (sel.ranges.length > 1 || !sel.main.empty) return Decoration.none;
            const line = v.state.doc.lineAt(sel.main.head);
            const here = noteAt(v.state, line.from, line.to);
            return here ? Decoration.set([Decoration.widget({ widget: new EndNote(here.note), side: 1 }).range(line.to)]) : Decoration.none;
          }
        },
        { decorations: (p) => p.decorations },
      ),
    );
  if (show.agents)
    parts.push(
      gutter({
        class: "cm-agents",
        lineMarker: (v, block) => {
          const here = noteAt(v.state, block.from, block.to);
          return here?.note.agent ? new AgentMark(here.note) : null;
        },
        lineMarkerChange: (u) => u.docChanged,
      }),
    );
  return parts;
}

/** The gutter that marks agents' lines, before it is known which those are:
 *  the code does not move once it is. */
export const blameRoom = (show: { agents: boolean }): Extension => (show.agents ? gutter({ class: "cm-agents" }) : []);
