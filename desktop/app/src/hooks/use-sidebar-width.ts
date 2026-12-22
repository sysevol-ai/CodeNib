import { useCallback, useEffect, useState } from "react";

export const SIDEBAR_DEFAULT = 272;
export const SIDEBAR_MIN = 200;
const SIDEBAR_MAX = 560;
/** Room the main pane keeps however wide the sidebar is dragged. */
const MAIN_ROOM = 420;
const KEY = "codenib.sidebar-width";

/** The widest the sidebar may be in a window this wide. */
export function sidebarMax(windowWidth: number): number {
  return Math.max(SIDEBAR_MIN, Math.min(SIDEBAR_MAX, windowWidth - MAIN_ROOM));
}

export function clampWidth(width: number, windowWidth: number): number {
  return Math.round(Math.min(sidebarMax(windowWidth), Math.max(SIDEBAR_MIN, width)));
}

function saved(): number {
  try {
    const n = Number(localStorage.getItem(KEY));
    return Number.isFinite(n) && n > 0 ? n : SIDEBAR_DEFAULT;
  } catch {
    return SIDEBAR_DEFAULT;
  }
}

function save(width: number | null) {
  try {
    if (width === null) localStorage.removeItem(KEY);
    else localStorage.setItem(KEY, String(width));
  } catch {
    // Private mode or a full store: the width just isn't remembered.
  }
}

/** The sidebar's width, as this person last left it. `width` is what to
 *  draw: the chosen width, narrowed while the window is too small for it. */
export function useWindowWidth() {
  const [windowWidth, setWindowWidth] = useState(() => window.innerWidth);
  useEffect(() => {
    const onResize = () => setWindowWidth(window.innerWidth);
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);
  return windowWidth;
}

export function useSidebarWidth() {
  const [chosen, setChosen] = useState(saved);
  const windowWidth = useWindowWidth();
  const width = clampWidth(chosen, windowWidth);
  /** Set the width; `keep` stores it (false while a drag is still moving). */
  const setWidth = useCallback((next: number, keep = true) => {
    const w = clampWidth(next, window.innerWidth);
    setChosen(w);
    if (keep) save(w);
  }, []);
  const reset = useCallback(() => {
    setChosen(SIDEBAR_DEFAULT);
    save(null);
  }, []);
  return { width, min: SIDEBAR_MIN, max: sidebarMax(windowWidth), setWidth, reset };
}
