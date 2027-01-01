import { useEffect, useRef, useState, type ReactNode } from "react";

// What is drawn for a search may hold more that waits: it is drawn, too.
let unfolded = -Infinity;
window.addEventListener("codenib:unfold", () => (unfolded = performance.now()), { capture: true });

/** The pane that scrolls `el` up and down. An observer's margin widens only
 *  its own root, and the window is not what scrolls here: measured against
 *  the window, a room below the pane's edge is cut off by the pane and counts
 *  as far away until it is in sight. A block of code that only scrolls
 *  sideways is not the pane. */
function scrollerOf(el: Element): Element | null {
  for (let up = el.parentElement; up; up = up.parentElement) {
    const flow = getComputedStyle(up).overflowY;
    if ((flow === "auto" || flow === "scroll") && up.scrollHeight > up.clientHeight) return up;
  }
  return null;
}

/** Draws its content once it is about to come into view, and holds the room
 *  until then: a change of a hundred files opens as fast as one of three.
 *  A search of the page (`codenib:unfold`) draws all of it. */
export function Near({ height, now, children }: { height: number; now?: boolean; children: () => ReactNode }) {
  const [drawn, setDrawn] = useState(() => !!now || performance.now() - unfolded < 5000);
  const room = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    if (drawn) return;
    const draw = () => setDrawn(true);
    const seen = new IntersectionObserver((all) => all.some((e) => e.isIntersecting) && draw(), {
      root: room.current && scrollerOf(room.current),
      rootMargin: "1500px 0px",
    });
    if (room.current) seen.observe(room.current);
    window.addEventListener("codenib:unfold", draw);
    return () => {
      seen.disconnect();
      window.removeEventListener("codenib:unfold", draw);
    };
  }, [drawn]);
  return drawn ? <>{children()}</> : <span ref={room} className="near-room" style={{ height }} />;
}
