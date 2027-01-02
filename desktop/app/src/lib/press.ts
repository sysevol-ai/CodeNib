/** The keyboard's ring is for who uses the keyboard. What closes hands the
 *  focus back by script, and the browser then rings the key as if it had been
 *  reached with Tab: a file's "⋯" kept a ring after each use with the pointer.
 *  A part that takes the focus while the pointer is what is used says so, until
 *  the next key; the field being typed in shows it in its own way. */
export function ringForKeys() {
  const mark = "data-pointed";
  let pointed = false;
  const forget = (e: Event) => e.target instanceof Element && e.target.removeAttribute(mark);
  window.addEventListener("pointerdown", () => (pointed = true), true);
  window.addEventListener(
    "keydown",
    (e) => {
      if (["Shift", "Control", "Alt", "Meta"].includes(e.key)) return;
      pointed = false;
      // A shortcut such as ⌘C goes nowhere from here.
      if (!e.metaKey && !e.ctrlKey && !e.altKey) document.activeElement?.removeAttribute(mark);
    },
    true,
  );
  window.addEventListener(
    "focusin",
    (e) => {
      const on = e.target;
      if (pointed && on instanceof HTMLElement && !on.isContentEditable && !on.matches("input, textarea, select")) on.setAttribute(mark, "");
    },
    true,
  );
  window.addEventListener("focusout", forget, true);
}

/** A menu that closes gives the focus back to its key, unless what its row
 *  began has it: from a submenu, the field of the dialog it opened lost it
 *  again, and a new tag's name was typed into nothing. */
export function backToKey(e: Event) {
  const has = document.activeElement;
  if (has && has !== document.body) e.preventDefault();
}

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
