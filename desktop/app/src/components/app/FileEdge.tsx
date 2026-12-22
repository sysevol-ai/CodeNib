import { useRef } from "react";

// A file opened from a conversation lies over the right of the window. The
// conversation under it keeps its column, its size and its place; only how
// much of the window the file takes is the person's to drag.

const WIDTH = "codenib.file-width";
const MIN = 380;

function apply(width: number | null) {
  const root = document.documentElement.style;
  if (width) root.setProperty("--file-w", `${width}px`);
  else root.removeProperty("--file-w");
}
apply(Number(localStorage.getItem(WIDTH)) || null);

/** The edge that sets it; a double click goes back to the usual width. */
export function FileEdge() {
  const from = useRef<{ x: number; width: number } | null>(null);
  const width = useRef<number | null>(null);
  return (
    <div
      className="file-edge"
      role="separator"
      aria-orientation="vertical"
      aria-label="File width"
      onPointerDown={(e) => {
        e.preventDefault();
        e.currentTarget.setPointerCapture(e.pointerId);
        from.current = { x: e.clientX, width: e.currentTarget.parentElement!.getBoundingClientRect().width };
        document.documentElement.classList.add("is-resizing");
      }}
      onPointerMove={(e) => {
        if (!from.current) return;
        const next = from.current.width + from.current.x - e.clientX;
        width.current = Math.round(Math.max(MIN, Math.min(window.innerWidth * 0.75, next)));
        apply(width.current);
      }}
      onPointerUp={() => {
        from.current = null;
        document.documentElement.classList.remove("is-resizing");
        if (width.current) localStorage.setItem(WIDTH, String(width.current));
      }}
      onDoubleClick={() => {
        apply(null);
        localStorage.removeItem(WIDTH);
      }}
    />
  );
}
