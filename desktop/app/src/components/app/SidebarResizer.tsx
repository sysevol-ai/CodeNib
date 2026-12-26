import { useState } from "react";
import { sidebarAsked as isSidebarShown, setSidebarShown } from "@/lib/panes";

const STEP = 16;
const BIG_STEP = 64;
/** Pulled under this part of its least width, a pane is put away. */
export const CLOSES = 0.6;

/** The sidebar's right edge, as a handle: drag it, use the arrow keys on it,
 *  or double-click it to go back to the usual width. */
export function SidebarResizer({
  width,
  min,
  max,
  setWidth,
  reset,
}: {
  width: number;
  min: number;
  max: number;
  setWidth: (width: number, keep?: boolean) => void;
  reset: () => void;
}) {
  const [dragging, setDragging] = useState(false);

  /** Follows the pointer from the window, not from the edge: pulled well past
   *  its least width the sidebar goes away, edge and all, and pulled back out
   *  in the same move it returns. */
  const start = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    e.preventDefault();
    const from = { x: e.clientX, width };
    let last = width;
    document.documentElement.classList.add("is-resizing");
    setDragging(true);
    const move = (e: PointerEvent) => {
      const next = from.width + e.clientX - from.x;
      const open = next > min * CLOSES;
      setSidebarShown(open);
      if (!open) return;
      last = next;
      setWidth(next, false);
    };
    const end = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", end);
      window.removeEventListener("pointercancel", end);
      document.documentElement.classList.remove("is-resizing");
      setDragging(false);
      // Put away, it comes back as wide as it was.
      setWidth(isSidebarShown() ? last : from.width);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", end);
    window.addEventListener("pointercancel", end);
  };

  return (
    <div
      className="sidebar-resizer"
      role="separator"
      aria-orientation="vertical"
      aria-label="Sidebar width"
      aria-valuenow={width}
      aria-valuemin={min}
      aria-valuemax={max}
      tabIndex={0}
      title="Drag to resize · double-click to reset"
      data-dragging={dragging ? "yes" : undefined}
      onPointerDown={start}
      onDoubleClick={reset}
      onKeyDown={(e) => {
        const step = e.shiftKey ? BIG_STEP : STEP;
        const next =
          e.key === "ArrowLeft"
            ? width - step
            : e.key === "ArrowRight"
              ? width + step
              : e.key === "Home"
                ? min
                : e.key === "End"
                  ? max
                  : null;
        if (next !== null) {
          e.preventDefault();
          setWidth(next);
        } else if (e.key === "Enter") {
          e.preventDefault();
          reset();
        }
      }}
    />
  );
}
