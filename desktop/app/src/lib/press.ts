/** A press on a button is a click on that button, also where the page moved it
 *  away from under a still pointer before it was let go: a conversation moves
 *  while its agent writes, and a list when a row comes. The browser then
 *  clicks nothing, or only what holds both. */
export function keepPresses() {
  let held: { on: Element; x: number; y: number; top: number; left: number } | null = null;
  const forget = () => {
    held = null;
  };
  window.addEventListener(
    "pointerdown",
    (e) => {
      // With Control held a Mac opens the menu of what is under the pointer.
      const on = e.button === 0 && e.isPrimary && !e.ctrlKey && e.target instanceof Element ? e.target.closest("button, a[href], summary, [role=button]") : null;
      const at = on?.getBoundingClientRect();
      held = on && at ? { on, x: e.clientX, y: e.clientY, top: at.top, left: at.left } : null;
    },
    true,
  );
  window.addEventListener("pointercancel", forget, true);
  window.addEventListener(
    "pointerup",
    (e) => {
      const was = held;
      forget();
      if (!was || !was.on.isConnected || was.on.matches(":disabled, [inert] *")) return;
      // Let go on it: the browser clicks it. Moved by the hand: not a click.
      if (e.target instanceof Node && was.on.contains(e.target)) return;
      if (Math.hypot(e.clientX - was.x, e.clientY - was.y) > 4) return;
      // Something else came over it, such as the menu it opens.
      const at = was.on.getBoundingClientRect();
      if (Math.abs(at.top - was.top) < 1 && Math.abs(at.left - was.left) < 1) return;
      const { clientX, clientY, metaKey, ctrlKey, shiftKey, altKey } = e;
      // After the browser's own click, if it makes one.
      setTimeout(() => was.on.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, composed: true, view: window, detail: 1, clientX, clientY, metaKey, ctrlKey, shiftKey, altKey })));
    },
    true,
  );
}
