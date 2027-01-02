import {
  closeSearchPanel,
  findNext,
  findPrevious,
  getSearchQuery,
  openSearchPanel,
  replaceAll,
  replaceNext,
  SearchQuery,
  setSearchQuery,
} from "@codemirror/search";
import { EditorSelection } from "@codemirror/state";
import { EditorView, runScopeHandlers, type Command, type Panel } from "@codemirror/view";

/* Find in a file (⌘F): the line a page is searched on (FindBar.tsx), at the
   top of the editor. What is looked for, which of how many this is, the one
   before and the one after, and away. The first one shows as the words are
   typed; Enter and ⇧Enter or ⌘G and ⇧⌘G step, Esc closes.

   Replacing is asked for (⌥⌘F, or the file's menu) and is a second line
   under the first: what to put there, this one, all of them. CodeMirror's
   own panel stood here: both fields, five keys and three boxes to tick, on
   two rows, whatever was wanted. It looked for a pattern or a whole word
   too; this looks for the words as they are typed, in any case. */

const MAX = 2000;
/** A file longer than this is looked through once the typing pauses: a pass
 *  takes some 40 ms for each megabyte, and one ran at every letter. */
const LARGE = 256 * 1024;
const SVG = "http://www.w3.org/2000/svg";

/** WebKit sends the Enter that ends a composed word after the composing. */
const composing = (e: KeyboardEvent) => e.isComposing || e.keyCode === 229;

type Shape = [tag: string, attrs: Record<string, string>];
const SEARCH: Shape[] = [
  ["path", { d: "m21 21-4.34-4.34" }],
  ["circle", { cx: "11", cy: "11", r: "8" }],
];
const UP: Shape[] = [["path", { d: "m18 15-6-6-6 6" }]];
const DOWN: Shape[] = [["path", { d: "m6 9 6 6 6-6" }]];
const AWAY: Shape[] = [
  ["path", { d: "M18 6 6 18" }],
  ["path", { d: "m6 6 12 12" }],
];
const REPLACE: Shape[] = [
  ["path", { d: "M14 4a2 2 0 0 1 2-2" }],
  ["path", { d: "M16 10a2 2 0 0 1-2-2" }],
  ["path", { d: "M20 2a2 2 0 0 1 2 2" }],
  ["path", { d: "M22 8a2 2 0 0 1-2 2" }],
  ["path", { d: "m3 7 3 3 3-3" }],
  ["path", { d: "M6 10V5a3 3 0 0 1 3-3h1" }],
  ["rect", { x: "2", y: "14", width: "8", height: "8", rx: "2" }],
];

/** A Lucide icon as React draws one, so that the app's rules for icons reach it. */
function icon(name: string, shapes: Shape[]): SVGSVGElement {
  const set = (el: Element, attrs: Record<string, string>) => Object.entries(attrs).forEach(([k, v]) => el.setAttribute(k, v));
  const svg = document.createElementNS(SVG, "svg");
  set(svg, {
    width: "24",
    height: "24",
    viewBox: "0 0 24 24",
    fill: "none",
    stroke: "currentColor",
    "stroke-width": "2",
    "stroke-linecap": "round",
    "stroke-linejoin": "round",
    class: `lucide lucide-${name}`,
    "aria-hidden": "true",
  });
  for (const [tag, attrs] of shapes) set(svg.appendChild(document.createElementNS(SVG, tag)), attrs);
  return svg;
}

/** The ✕ that takes a part of the editor away. */
export const cross = () => icon("x", AWAY);

function key(label: string, title: string, face: SVGSVGElement | string, press: () => void): HTMLButtonElement {
  const b = document.createElement("button");
  b.type = "button";
  b.title = title;
  if (typeof face === "string") b.className = "find-word";
  if (label !== face) b.setAttribute("aria-label", label);
  b.append(face);
  // The caret stays in the field: a press on a key does not take it.
  b.onmousedown = (e) => e.preventDefault();
  b.onclick = press;
  return b;
}

function words(placeholder: string, label: string): HTMLInputElement {
  const field = document.createElement("input");
  field.placeholder = placeholder;
  field.spellcheck = false;
  field.autocomplete = "off";
  field.setAttribute("autocapitalize", "off");
  field.setAttribute("autocorrect", "off");
  field.setAttribute("aria-label", label);
  return field;
}

/** Shows the second line of an editor's find. */
const second = new WeakMap<EditorView, () => void>();

/** ⌥⌘F: find, with a line under it to replace what is found. A file that
 *  cannot be written is only looked through. */
export const findAndReplace: Command = (view) => {
  // Asked from the find line itself, what is looked for stays as it is:
  // opening it again would take the words from the selection.
  const here = document.activeElement?.closest(".fe-finds");
  if (!here || !view.dom.contains(here)) openSearchPanel(view);
  if (!view.state.readOnly) second.get(view)?.();
  return true;
};

/** The panel CodeMirror's search opens: `search({ createPanel: findLine })`. */
export function findLine(view: EditorView): Panel {
  const dom = document.createElement("div");
  dom.className = "fe-finds";
  const line = document.createElement("div");
  line.className = "find-bar fe-find";
  line.setAttribute("role", "search");

  const field = words("Find", "Find in the file's text");
  // CodeMirror puts the caret here when ⌘F is pressed again.
  field.setAttribute("main-field", "true");
  // What is looked for, and whether a change of the editor's is this line's own.
  let asking = getSearchQuery(view.state).search;
  let ours = false;
  field.value = asking;

  const count = document.createElement("span");
  count.className = "find-count";
  count.setAttribute("aria-live", "polite");

  // CodeMirror selects the words after each step, so that the next letter
  // would take their place: the caret stays where it was.
  const keeping = (run: () => boolean) => {
    const caret = [field.selectionStart, field.selectionEnd] as const;
    const ran = run();
    if (ran && document.activeElement === field) field.setSelectionRange(caret[0], caret[1]);
    return ran;
  };
  const step = (to: Command) => keeping(() => to(view));

  const before = key("Previous match", "Previous (⇧⌘G)", icon("chevron-up", UP), () => step(findPrevious));
  const after = key("Next match", "Next (⌘G)", icon("chevron-down", DOWN), () => step(findNext));
  const away = key("Close find", "Close (Esc)", icon("x", AWAY), () => closeSearchPanel(view));

  // The second line, there once replacing is asked for.
  const other = document.createElement("div");
  other.className = "find-bar fe-replace";
  const put = words("Replace with", "Replace with");
  put.value = getSearchQuery(view.state).replace;
  const one = key("Replace", "Replace this one and go to the next (↩)", "Replace", () => replaceNext(view));
  const all = key("Replace all", "Replace all of them (⌘↩)", "All", () => replaceAll(view));
  other.append(icon("replace", REPLACE), put, one, all);
  second.set(view, () => dom.append(other));
  // A backslash is looked for as a backslash, and in any case, as on a page.
  const asked = () => new SearchQuery({ search: asking, literal: true, replace: put.value });
  const say = () => {
    ours = true;
    view.dispatch({ effects: setSearchQuery.of(asked()) });
    ours = false;
  };
  put.oninput = say;

  // Where the looking began: the first one at or after it shows as the words
  // are typed, and taking a letter back goes back to the one before.
  let origin = view.state.selection.main.from;

  // One pass over the file says how many there are and which of them the
  // selection is on. After a letter it also shows the one the typing asks for.
  const look = (go: boolean) => {
    const query = getSearchQuery(view.state);
    const { from, to } = view.state.selection.main;
    type Found = { from: number; to: number; at: number };
    let n = 0;
    let at = -1;
    let first: Found | null = null;
    let wanted: Found | null = null;
    if (query.search && query.valid) {
      const found = query.getCursor(view.state);
      for (let m = found.next(); !m.done && n < MAX; m = found.next()) {
        if (m.value.from === from && m.value.to === to) at = n;
        first ??= { from: m.value.from, to: m.value.to, at: n };
        if (!wanted && m.value.from >= origin) wanted = { from: m.value.from, to: m.value.to, at: n };
        n++;
      }
      // Past the ones that are counted, the next one is not far.
      if (go && !wanted && n >= MAX) {
        const far = query.getCursor(view.state, origin).next();
        if (!far.done) wanted = { from: far.value.from, to: far.value.to, at: -1 };
      }
      const show = go ? (wanted ?? first) : null;
      if (show) {
        at = show.at;
        ours = true;
        view.dispatch({
          selection: EditorSelection.single(show.from, show.to),
          effects: EditorView.scrollIntoView(show.from, { y: "center" }),
          userEvent: "select.search",
        });
        ours = false;
      }
    }
    const many = `${n}${n >= MAX ? "+" : ""}`;
    count.textContent = !query.search ? "" : !n ? "No results" : at < 0 ? `${many} found` : `${at + 1} of ${many}`;
    before.disabled = after.disabled = one.disabled = all.disabled = !n;
  };

  let timer = 0;
  let going = false;
  const soon = (go: boolean) => {
    // A look that waits may move the selection, which cannot be done while
    // the editor takes a change in. So it goes on waiting, whatever asks in
    // between: a long file that a change from outside has just left short
    // was looked through inside that change, and the editor then took the
    // find line away for good.
    const waits = going;
    going ||= go;
    window.clearTimeout(timer);
    const pass = () => {
      const go = going;
      going = false;
      look(go);
    };
    if (view.state.doc.length <= LARGE && !waits) pass();
    else timer = window.setTimeout(pass, 150);
  };

  const ask = () => {
    asking = field.value;
    say();
    soon(true);
  };
  // A word still being composed is not looked for letter by letter.
  field.oninput = (e) => (e as InputEvent).isComposing || ask();
  field.addEventListener("compositionend", ask);

  dom.onkeydown = (e) => {
    // Enter that ends a word being composed is not a step.
    if (e.key === "Enter" && !composing(e) && (e.target === field || e.target === put)) {
      e.preventDefault();
      if (e.target === field) step(e.shiftKey ? findPrevious : findNext);
      else (e.metaKey || e.ctrlKey ? replaceAll : replaceNext)(view);
      return;
    }
    // Tab goes from what is looked for to what is put there, and back.
    const to = e.key !== "Tab" || !other.isConnected ? null : e.target === field && !e.shiftKey ? put : e.target === put && e.shiftKey ? field : null;
    if (to) {
      e.preventDefault();
      to.focus();
      to.select();
      return;
    }
    // ⌘F again, from either field, selects the words to type others.
    if ((e.metaKey || e.ctrlKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === "f") {
      e.preventDefault();
      field.focus();
      field.select();
      return;
    }
    // ⌘G, F3, Esc and ⌥⌘F as the editor's keys have them.
    if (keeping(() => runScopeHandlers(view, e, "search-panel"))) e.preventDefault();
  };

  line.append(icon("search", SEARCH), field, count, before, after, away);
  dom.append(line);
  soon(false);

  return {
    dom,
    top: true,
    mount() {
      field.focus();
      field.select();
    },
    update(u) {
      // Stepped, or the caret put elsewhere in the code: looking goes on from there.
      if (u.docChanged) origin = u.changes.mapPos(origin);
      if (ours) return;
      if (u.selectionSet) {
        origin = u.state.selection.main.from;
        // The caret was put somewhere: a letter typed just before does not take it.
        going = false;
      }
      const query = getSearchQuery(u.state);
      // Asked from the code: ⌘F on words selected there.
      if (query.search !== asking) field.value = asking = query.search;
      if (query.replace !== put.value) put.value = query.replace;
      if (u.docChanged || u.selectionSet || getSearchQuery(u.startState) !== query) soon(false);
    },
    destroy() {
      window.clearTimeout(timer);
      second.delete(view);
    },
  };
}
