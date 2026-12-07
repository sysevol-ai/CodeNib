import { useRef } from "react";

const STEP = 16;
const BIG_STEP = 64;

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
  const drag = useRef<{ x: number; width: number; last: number } | null>(null);

  const end = (e: React.PointerEvent<HTMLDivElement>) => {
    const d = drag.current;
    if (!d) return;
    drag.current = null;
    document.documentElement.classList.remove("is-resizing");
    if (e.currentTarget.hasPointerCapture(e.pointerId)) e.currentTarget.releasePointerCapture(e.pointerId);
    setWidth(d.last);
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
      onPointerDown={(e) => {
        if (e.button !== 0) return;
        e.preventDefault();
        e.currentTarget.setPointerCapture(e.pointerId);
        drag.current = { x: e.clientX, width, last: width };
        document.documentElement.classList.add("is-resizing");
      }}
      onPointerMove={(e) => {
        const d = drag.current;
        if (!d) return;
        d.last = d.width + e.clientX - d.x;
        setWidth(d.last, false);
      }}
      onPointerUp={end}
      onPointerCancel={end}
      onLostPointerCapture={end}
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
