import { useEffect, useRef, useState, type PointerEvent } from "react";

/** How far the pointer goes before a press is a drag and no longer a click. */
const SLOP = 5;
/** How near the list's ends a held row scrolls it. */
const EDGE = 28;

/** The click that follows when a held row is let go would open what was only
 *  moved. */
function noClick() {
  const swallow = (click: MouseEvent) => {
    click.preventDefault();
    click.stopPropagation();
  };
  window.addEventListener("click", swallow, { capture: true, once: true });
  window.setTimeout(() => window.removeEventListener("click", swallow, true));
}

/** `ids` with the one at `from` put before the one now at `to`. */
function moved(ids: string[], from: number, to: number): string[] {
  const rest = ids.filter((_, i) => i !== from);
  rest.splice(to > from ? to - 1 : to, 0, ids[from]);
  return rest;
}

/** Rows a person drags up and down into an order of their own. Each is an
 *  element with `data-row` set to its id, and its first button is what one
 *  takes hold of: what stands below that belongs to it and goes along.
 *
 *  `before` is where the held one would go, as the index of the row it would
 *  stand before; the number of rows is the end, and null changes nothing. */
export function useReorder(ids: string[], onMove: (ids: string[]) => void) {
  const [held, setHeld] = useState("");
  const [before, setBefore] = useState<number | null>(null);
  const latest = useRef({ ids, onMove });
  latest.current = { ids, onMove };
  const stop = useRef<(() => void) | null>(null);
  useEffect(() => () => stop.current?.(), []);

  const press = (id: string) => (e: PointerEvent<HTMLElement>) => {
    // With Control held a Mac opens the menu of what is under the pointer.
    if (e.button !== 0 || e.ctrlKey || latest.current.ids.length < 2) return;
    stop.current?.();
    const row = e.currentTarget;
    const list = row.closest("ul");
    const { pointerId, clientX: x, clientY: y } = e;
    let dragging = false;
    let left = false;
    let to: number | null = null;
    let last = y;

    const move = (at: globalThis.PointerEvent) => {
      if (at.pointerId !== pointerId || !list || left) return;
      // Let go where the window was not told of it, as under a menu.
      if (!at.buttons) return end();
      if (!dragging) {
        if (Math.hypot(at.clientX - x, at.clientY - y) < SLOP) return;
        dragging = true;
        row.setPointerCapture(pointerId);
        setHeld(id);
      }
      last = at.clientY;
      look();
    };
    /** Where it would go now. The list scrolling under a still pointer asks
     *  again, and near an end that keeps it scrolling. */
    const look = () => {
      if (!list || !dragging || left) return;
      const scrolls = list.closest<HTMLElement>("[data-sidebar=content]");
      if (scrolls) {
        const box = scrolls.getBoundingClientRect();
        if (last < box.top + EDGE) scrolls.scrollTop -= 8;
        if (last > box.bottom - EDGE) scrolls.scrollTop += 8;
      }
      const heads = [...list.querySelectorAll(":scope > [data-row]")].map((r) => (r.querySelector("button") ?? r).getBoundingClientRect());
      const below = heads.findIndex((r) => r.top + r.height / 2 > last);
      const from = latest.current.ids.indexOf(id);
      to = below < 0 ? heads.length : below;
      // Beside itself it stays where it is.
      if (to === from || to === from + 1) to = null;
      setBefore(to);
    };
    const end = () => {
      for (const [what, does] of Object.entries(on)) window.removeEventListener(what, does as EventListener, true);
      stop.current = null;
      setHeld("");
      setBefore(null);
    };
    const on = {
      pointermove: move,
      scroll: look,
      pointerup: (at: globalThis.PointerEvent) => {
        if (at.pointerId !== pointerId) return;
        end();
        if (!dragging) return;
        noClick();
        if (left) return;
        const { ids: now, onMove: says } = latest.current;
        const from = now.indexOf(id);
        if (to !== null && from >= 0) says(moved(now, from, to));
      },
      pointercancel: end,
      // The window's own; the press itself takes the focus from elsewhere.
      blur: (gone: FocusEvent) => gone.target === window && end(),
      keydown: (key: KeyboardEvent) => {
        if (!dragging || key.key !== "Escape") return;
        key.preventDefault();
        key.stopPropagation();
        // Still pressed: letting go is no click either.
        left = true;
        setHeld("");
        setBefore(null);
      },
    };
    for (const [what, does] of Object.entries(on)) window.addEventListener(what, does as EventListener, true);
    stop.current = end;
  };

  /** One place up (-1) or down (1), from the keyboard. */
  const step = (id: string, by: -1 | 1) => {
    const from = ids.indexOf(id);
    if (from + by < 0 || from + by >= ids.length) return;
    onMove(moved(ids, from, by < 0 ? from - 1 : from + 2));
  };

  return { held, before, press, step };
}
