import { useLayoutEffect, useRef, useState, type FocusEvent, type ReactNode } from "react";
import { cn } from "@/lib/utils";

/** Words that take no more than *room* pixels until the person opens them, so
 *  that what stands below is seen as well. A line or two more is just shown. */
export function Clip({ room, className, children }: { room: number; className?: string; children: ReactNode }) {
  const box = useRef<HTMLDivElement>(null);
  const words = useRef<HTMLDivElement>(null);
  const [long, setLong] = useState(false);
  const [whole, setWhole] = useState(false);
  useLayoutEffect(() => {
    const el = words.current;
    if (!el) return;
    const look = () => setLong(el.offsetHeight > room + 40);
    const sizes = new ResizeObserver(look);
    sizes.observe(el);
    look();
    return () => sizes.disconnect();
  }, [room]);
  const cut = long && !whole;
  const turn = () => {
    setWhole(!whole);
    // Closed from its end, it would leave the person somewhere further down.
    if (whole) requestAnimationFrame(() => box.current?.scrollIntoView({ block: "nearest" }));
  };
  // A link in the part that is not shown, reached with the keyboard.
  const onFocus = (e: FocusEvent) => cut && e.target.matches(":focus-visible") && setWhole(true);
  return (
    <div ref={box} className="clip" data-open={(long && whole) || undefined}>
      <div className="clip-room" data-cut={cut || undefined} style={cut ? { maxHeight: room } : undefined} onFocus={onFocus}>
        <div ref={words} className={cn("clip-words", className)}>
          {children}
        </div>
      </div>
      {long && (
        <button type="button" className="sb-link" aria-expanded={whole} onClick={turn}>
          {whole ? "Show less" : "Show all"}
        </button>
      )}
    </div>
  );
}
