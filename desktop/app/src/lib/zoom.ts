// Text size for the whole window (⌘= larger, ⌘- smaller, ⌘0 actual size),
// kept between launches. In the app it is the webview's own zoom; in a
// plain browser preview, CSS zoom stands in.
import { invoke } from "./backend";

const KEY = "codenib.zoom";
const STEPS = [0.75, 0.85, 0.92, 1, 1.1, 1.2, 1.35, 1.5, 1.75];

function saved(): number {
  const level = Number(localStorage.getItem(KEY) || 1);
  return STEPS.includes(level) ? level : 1;
}

function apply(level: number) {
  try {
    localStorage.setItem(KEY, String(level));
  } catch {
    // Only the next launch's size depends on it.
  }
  invoke("set_zoom", { level }).catch(() => {
    (document.documentElement.style as CSSStyleDeclaration & { zoom: string }).zoom = level === 1 ? "" : String(level);
  });
}

/** Restore the size chosen last time. */
export function restoreZoom() {
  const level = saved();
  if (level !== 1) apply(level);
}

/** One step larger (+1) or smaller (-1), or actual size (0); the new level. */
export function stepZoom(direction: -1 | 0 | 1): number {
  const at = STEPS.indexOf(saved());
  const level = direction === 0 ? 1 : STEPS[Math.min(STEPS.length - 1, Math.max(0, at + direction))];
  apply(level);
  return level;
}
