import { useRef } from "react";

// What stands on the right of the window: a file opened from a conversation,
// and the docs and files. Both are as wide as the person drags them, and the
// width is kept. It is a CSS variable, so the conversation beside it breaks its
// lines anew as the edge moves, until it would be too narrow to read.

const PANES = {
  // A file keeps the conversation under it where it was; only how much of the
  // window it takes changes.
  file: { key: "codenib.file-width", name: "--file-w", label: "File width", min: 380, max: 0.75, usual: 0 },
  side: { key: "codenib.side-width", name: "--side-w", label: "Docs and files width", min: 200, max: 0.45, usual: 300 },
};
type Pane = keyof typeof PANES;
/** The least a conversation keeps. */
const TALK = 340;

const kept = (pane: Pane) => Number(localStorage.getItem(PANES[pane].key)) || PANES[pane].usual;

function apply(pane: Pane, width: number, on: HTMLElement = document.documentElement) {
  if (width) on.style.setProperty(PANES[pane].name, `${width}px`);
  else on.style.removeProperty(PANES[pane].name);
}
apply("file", kept("file"));
apply("side", kept("side"));

/** The width the docs and files have, or would open with. */
export const sideWidth = () => kept("side");
/** And a file over a conversation: chosen, or what the styles give it. */
export const fileWidth = () => kept("file") || Math.max(480, Math.min(760, window.innerWidth * 0.3));

const sideNow = () => document.querySelector(".tv-side")?.getBoundingClientRect().width ?? 0;

/** The left edge, to drag; a double click goes back to the usual width. */
export function PaneEdge({ pane }: { pane: Pane }) {
  const from = useRef<{ x: number; width: number; most: number } | null>(null);
  const width = useRef(0);
  // What holds the panes. A drag sets the width there: on the whole document
  // it would restyle every element at every move.
  const frame = useRef<HTMLElement | null>(null);
  const done = () => {
    if (!from.current) return;
    from.current = null;
    document.documentElement.classList.remove("is-resizing");
    if (!width.current) return;
    apply(pane, width.current);
    if (frame.current) apply(pane, 0, frame.current);
    localStorage.setItem(key, String(width.current));
  };
  const { key, label, min, max, usual } = PANES[pane];
  return (
    <div
      className={pane === "file" ? "file-edge" : "side-edge"}
      role="separator"
      aria-orientation="vertical"
      aria-label={label}
      onPointerDown={(e) => {
        e.preventDefault();
        e.currentTarget.setPointerCapture(e.pointerId);
        const whole = e.currentTarget.parentElement!;
        // The docs and files stand inside the file's part of the window.
        const now =
          pane === "side"
            ? sideNow()
            : whole.getBoundingClientRect().width - (whole.matches(".window-main") ? sideNow() : 0);
        const talk = document.querySelector(".tv-log, .agent-panel[data-wide] .ag-log")?.getBoundingClientRect().width;
        const most = Math.min(window.innerWidth * max, talk ? now + Math.max(0, talk - TALK) : Infinity);
        from.current = { x: e.clientX, width: now, most };
        width.current = 0;
        frame.current = e.currentTarget.closest<HTMLElement>(".tv-body, .window-body");
        document.documentElement.classList.add("is-resizing");
      }}
      onPointerMove={(e) => {
        if (!from.current) return;
        const next = from.current.width + from.current.x - e.clientX;
        width.current = Math.round(Math.max(min, Math.min(from.current.most, next)));
        apply(pane, width.current, frame.current ?? undefined);
      }}
      onPointerUp={done}
      onPointerCancel={done}
      onDoubleClick={() => {
        apply(pane, usual);
        localStorage.removeItem(key);
      }}
    />
  );
}
