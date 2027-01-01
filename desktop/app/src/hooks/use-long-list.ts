import { useCallback, useLayoutEffect, useRef, type RefObject } from "react";
import { scrollOn } from "@/hooks/use-box";

/** From this many steps on, only those near the window are laid out. The
 *  window check lowers it, to see an ordinary conversation drawn that way. */
export const LONG = Number(localStorage.getItem("codenib.long")) || 150;
/** How long measuring may hold the page up, in ms, and how long it then rests. */
const A_MOMENT = 30;
const REST = 30;

/** Screens above and below that count as near: browsers lay steps out from
 *  about one and a half away, and those must have been measured before. */
const NEAR = 2;

/** Keeps a long conversation as quick as a short one: steps out of sight are
 *  left out of the layout (`data-long`, set as the list is drawn; see
 *  finish.css). Each then needs its height said for it, or the page would jump
 *  as it is scrolled, and WebKit does not make up for that by itself. Those
 *  the person comes near are measured at once; the others while nothing else
 *  goes on, from the end they start at; and all again when the width changes.
 *  What is read stays where it is meanwhile.
 *
 *  Gives back what measures the steps near the window, for a jump to land on
 *  its spot. */
export function useLongList(list: RefObject<HTMLElement | null>, busy: () => boolean, on: unknown): () => void {
  const near = useRef(() => {});
  useLayoutEffect(() => {
    const el = list.current;
    if (!el) return;
    let left: HTMLElement[] = [];
    let known = new WeakSet<Element>();
    let long = false;
    let timer = 0;
    /** Steps measured at a time: as many as took a moment before. */
    let many = 10;
    let width = el.clientWidth;
    /** The part of a pixel that the last measuring could not scroll by. */
    let owed = 0;
    /** The first step that ends below `y`; they stand one under another. */
    const at = (y: number) => {
      let [from, to] = [0, el.children.length];
      while (from < to) {
        const mid = (from + to) >> 1;
        if (el.children[mid].getBoundingClientRect().bottom > y) to = mid;
        else from = mid + 1;
      }
      return from;
    };
    const measure = (some: HTMLElement[]) => {
      const edge = el.getBoundingClientRect().top;
      const first = at(edge);
      // One cut off by the top edge grows upwards.
      const cut = (el.children[first]?.getBoundingClientRect().top ?? edge) < edge;
      const read = el.children[first + (cut ? 1 : 0)] ?? el.children[first];
      const top = read?.getBoundingClientRect().top ?? 0;
      for (const step of some) step.style.contentVisibility = "visible";
      const heights = some.map((step) => {
        const own = getComputedStyle(step);
        const around = [own.paddingTop, own.paddingBottom, own.borderTopWidth, own.borderBottomWidth];
        return step.getBoundingClientRect().height - around.reduce((sum, x) => sum + (parseFloat(x) || 0), 0);
      });
      some.forEach((step, i) => {
        step.style.containIntrinsicSize = `auto ${heights[i]}px`;
        step.style.contentVisibility = "";
        known.add(step);
      });
      const moved = (read?.getBoundingClientRect().top ?? 0) - top + owed;
      owed = Math.abs(moved) >= 0.5 ? scrollOn(el, moved) : moved;
      // More than that is the end of the list, which cannot go further.
      if (Math.abs(owed) >= 1) owed = 0;
    };
    near.current = () => {
      if (!long) return;
      // Measuring some brings others near.
      for (let round = 0; round < 4; round++) {
        const view = el.getBoundingClientRect();
        const some: HTMLElement[] = [];
        for (let i = at(view.top - NEAR * view.height); i < el.children.length; i++) {
          const step = el.children[i] as HTMLElement;
          if (step.getBoundingClientRect().top > view.bottom + NEAR * view.height) break;
          if (!known.has(step)) some.push(step);
        }
        if (!some.length) return;
        measure(some);
      }
    };
    const others = () => {
      timer = 0;
      if (busy() || document.documentElement.classList.contains("is-resizing")) return later(200);
      const began = performance.now();
      const some: HTMLElement[] = [];
      while (left.length && some.length < many) {
        const step = left.pop()!;
        if (step.parentElement === el && !known.has(step)) some.push(step);
      }
      if (!some.length) return;
      measure(some);
      const took = performance.now() - began;
      many = Math.max(4, Math.min(80, Math.round(many * Math.min(2, A_MOMENT / Math.max(took, 1)))));
      later(REST);
    };
    const later = (ms: number) => {
      if (!timer && left.length) timer = window.setTimeout(others, ms);
    };
    const add = (steps: Iterable<Node>) => {
      if (!el.dataset.long) return;
      if (!long) steps = el.children; // it has just become long
      long = true;
      for (const step of steps) if (step instanceof HTMLElement) left.push(step);
      near.current();
      later(200);
    };
    add(el.children);
    const steps = new MutationObserver((changes) => add(changes.flatMap((c) => [...c.addedNodes])));
    steps.observe(el, { childList: true });
    const sizes = new ResizeObserver(() => {
      if (el.clientWidth === width) return;
      width = el.clientWidth;
      if (!long) return;
      known = new WeakSet();
      left = [...el.children] as HTMLElement[];
      window.clearTimeout(timer);
      timer = 0;
      later(300);
    });
    sizes.observe(el);
    const scrolled = () => near.current();
    el.addEventListener("scroll", scrolled, { passive: true });
    return () => {
      window.clearTimeout(timer);
      steps.disconnect();
      sizes.disconnect();
      el.removeEventListener("scroll", scrolled);
      near.current = () => {};
    };
  }, [list, busy, on]);
  return useCallback(() => near.current(), []);
}
