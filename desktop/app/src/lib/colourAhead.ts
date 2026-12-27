import { ensureSyntaxTree, language, syntaxTree, syntaxTreeAvailable } from "@codemirror/language";
import type { Extension } from "@codemirror/state";
import { type EditorView, ViewPlugin, type ViewUpdate } from "@codemirror/view";

// The editor reads a file's grammar only some two thousand lines past what is
// in view, and rests in between, so a quick scroll came to lines with no
// colour yet. This reads on to the end as soon as a file opens, a few
// milliseconds at a time, and shows what is in view as soon as it is read.

const SLICE = 8;
/** After typing, wait for a pause: most of the file is known already. */
const REST = 200;
const LARGEST = 6_000_000;

export const colourAhead: Extension = ViewPlugin.fromClass(
  class {
    private timer = 0;
    constructor(private view: EditorView) {
      this.plan(0);
    }
    update(u: ViewUpdate) {
      if (u.docChanged) this.plan(REST);
      else if (!this.timer) this.plan(0);
    }
    destroy() {
      window.clearTimeout(this.timer);
    }
    private plan(wait: number) {
      const { state } = this.view;
      window.clearTimeout(this.timer);
      this.timer = 0;
      if (!state.facet(language) || state.doc.length > LARGEST) return;
      if (syntaxTree(state).length >= state.doc.length) return;
      this.timer = window.setTimeout(() => this.read(), wait);
    }
    private read() {
      this.timer = 0;
      const { state, viewport } = this.view;
      const end = state.doc.length;
      const done = !!ensureSyntaxTree(state, end, SLICE);
      const shown = syntaxTree(state).length;
      // A redraw costs a frame's work: only for what is in view, and the end.
      if (done || (shown < viewport.to && syntaxTreeAvailable(state, viewport.to))) this.view.dispatch({});
      if (!done && !this.timer) this.plan(0);
    }
  },
);
