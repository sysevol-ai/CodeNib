import { useRef } from "react";
import { toggleContext } from "@/lib/panes";
import { CLOSES } from "./SidebarResizer";

// What stands on the right of the window: a file opened from a conversation,
// and the docs and files. Both are as wide as the person drags them, and the
// width is kept. It is a CSS variable, so the conversation beside it breaks its
// lines anew as the edge moves, until it would be too narrow to read.
// An edge moves only the two panes it stands between: with a file open, the
// docs and files take their room from the file, and the conversation stays.

const PANES = {
  // A file keeps the conversation under it where it was; only how much of the
  // window it takes changes.
  file: { key: "codenib.file-width", name: "--file-w", label: "File width", min: 380, max: 0.75, usual: 0 },
  side: { key: "codenib.side-width", name: "--side-w", label: "Docs and files width", min: 200, max: 0.45, usual: 300 },
};
type Pane = keyof typeof PANES;
/** The least a conversation keeps. */
const TALK = 320;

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

/** How wide a file open in this frame is, without the docs and files in it. */
function fileNow(frame: HTMLElement | null): number {
  const pane = frame?.querySelector<HTMLElement>(".tv-file-pane, .window-main[data-over='yes']");
  if (!pane) return 0;
  return pane.getBoundingClientRect().width - (pane.matches(".window-main") ? sideNow() : 0);
}

const sideNow = () => document.querySelector(".tv-side")?.getBoundingClientRect().width ?? 0;

/** The left edge, to drag; a double click goes back to the usual width. */
export function PaneEdge({ pane }: { pane: Pane }) {
  const edge = useRef<HTMLDivElement>(null);
  const from = useRef<{ x: number; width: number; most: number; file: number } | null>(null);
  const width = useRef(0);
  // What the file beside it is left with, when the docs and files are dragged.
  const file = useRef(0);
  // What holds the panes. A drag sets the width there: on the whole document
  // it would restyle every element at every move.
  const frame = useRef<HTMLElement | null>(null);
  const done = () => {
    if (!from.current) return;
    from.current = null;
    document.documentElement.classList.remove("is-resizing");
    edge.current?.removeAttribute("data-dragging");
    if (!width.current) return;
    apply(pane, width.current);
    if (frame.current) apply(pane, 0, frame.current);
    localStorage.setItem(key, String(width.current));
    if (!file.current) return;
    apply("file", file.current);
    if (frame.current) apply("file", 0, frame.current);
    localStorage.setItem(PANES.file.key, String(file.current));
  };
  const { key, label, min, max, usual } = PANES[pane];
  return (
    <div
      ref={edge}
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
        frame.current = e.currentTarget.closest<HTMLElement>(".tv-body, .window-body");
        const beside = pane === "side" ? fileNow(frame.current) : 0;
        const spare = beside ? beside - PANES.file.min : talk ? talk - TALK : Infinity;
        const most = Math.min(window.innerWidth * max, now + Math.max(0, spare));
        from.current = { x: e.clientX, width: now, most, file: beside };
        width.current = 0;
        file.current = 0;
        document.documentElement.classList.add("is-resizing");
        e.currentTarget.dataset.dragging = "yes";
      }}
      onPointerMove={(e) => {
        if (!from.current) return;
        const next = from.current.width + from.current.x - e.clientX;
        // Pulled well past its least width, it is put away, as the sidebar is,
        // and comes back as wide as it was.
        if (pane === "side" && next < min * CLOSES) {
          if (frame.current) for (const each of ["side", "file"] as const) apply(each, 0, frame.current);
          width.current = 0;
          done();
          toggleContext();
          return;
        }
        width.current = Math.round(Math.max(min, Math.min(from.current.most, next)));
        apply(pane, width.current, frame.current ?? undefined);
        if (!from.current.file) return;
        file.current = Math.round(from.current.file + from.current.width - width.current);
        apply("file", file.current, frame.current ?? undefined);
      }}
      onPointerUp={done}
      onPointerCancel={done}
      onDoubleClick={(e) => {
        const beside = pane === "side" ? fileNow(e.currentTarget.closest<HTMLElement>(".tv-body, .window-body")) : 0;
        if (beside) {
          const left = Math.max(PANES.file.min, Math.round(beside + sideNow() - usual));
          apply("file", left);
          localStorage.setItem(PANES.file.key, String(left));
        }
        apply(pane, usual);
        localStorage.removeItem(key);
      }}
    />
  );
}
