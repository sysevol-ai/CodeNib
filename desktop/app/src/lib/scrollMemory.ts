// Where each view was scrolled to, so Back and Forward return to the same place
// in a page instead of its top. A view reached by a link starts at the top.

const VIEWPORT = ".main-scroll [data-slot=scroll-area-viewport]";
const positions = new Map<string, number>();
let current = "";
let restoreNext = false;

/** Back or Forward is about to show a view: put it back where it was. */
export function markHistoryNav() {
  restoreNext = true;
}

function onScroll(event: Event) {
  const el = event.target;
  if (el instanceof HTMLElement && current && el.matches(VIEWPORT)) positions.set(current, el.scrollTop);
}

let listening = false;

/** The view now shown; restores its position if Back or Forward brought it. */
export function showingView(key: string) {
  if (!listening) {
    document.addEventListener("scroll", onScroll, true);
    listening = true;
  }
  current = key;
  if (!restoreNext) return;
  restoreNext = false;
  const target = positions.get(key);
  if (!target) return;
  // The page may still be filling in: wait until it is tall enough, for a
  // moment, and give up as soon as the person scrolls themself.
  const started = performance.now();
  let moved = false;
  const stop = () => (moved = true);
  window.addEventListener("wheel", stop, { once: true, passive: true });
  window.addEventListener("keydown", stop, { once: true });
  const step = () => {
    if (moved || current !== key) return;
    const el = document.querySelector<HTMLElement>(VIEWPORT);
    const late = performance.now() - started > 1500;
    if (el && (el.scrollHeight - el.clientHeight >= target || late)) {
      el.scrollTop = target;
      window.removeEventListener("wheel", stop);
      window.removeEventListener("keydown", stop);
      return;
    }
    if (!late) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}
