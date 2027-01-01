import { type RefObject, useEffect, useLayoutEffect, useState } from "react";

/** As tall as its words, *most* pixels at the most. */
export function fitHeight(el: HTMLTextAreaElement, most = Infinity) {
  el.style.height = "auto";
  el.style.height = `${Math.min(el.scrollHeight, most)}px`;
}

/** Runs *then* when the box gets another width: its words take other lines. The
 *  height it then sets is not answered with another run, and comes a frame
 *  later, or the browser reports a loop. */
export function onWidth(el: HTMLElement, then: () => void): () => void {
  let [width, frame] = [el.clientWidth, 0];
  const sizes = new ResizeObserver(() => {
    if (el.clientWidth === width) return;
    width = el.clientWidth;
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(then);
  });
  sizes.observe(el);
  return () => {
    sizes.disconnect();
    cancelAnimationFrame(frame);
  };
}

/** Scrolls *el* by *by* pixels, to the nearest whole one, and says what is left
 *  of them. Left to the browser, WebKit cuts a part of a pixel off: a conversation
 *  that was put back at every width of a pane being dragged crept up by a pixel
 *  each time. */
export function scrollOn(el: HTMLElement, by: number): number {
  const to = el.scrollTop + by;
  el.scrollTop = Math.round(to);
  return to - el.scrollTop;
}

/** The keyboard to the box at the end of a conversation, and the conversation to
 *  its end, where the box stands whole. WebKit brings no more than the line one
 *  types in into sight, at the very foot of the window, and what then comes over
 *  the box, such as a quotation, pushes it out again. */
export function writeIn(box: HTMLTextAreaElement | null) {
  box?.focus({ preventScroll: true });
  requestAnimationFrame(() => {
    const list = box?.closest(".tp-events");
    if (list) list.scrollTop = list.scrollHeight;
    else box?.scrollIntoView({ block: "nearest" });
  });
}

/** A box that is written in stays in sight as the page gets another size, with the
 *  window or with a pane beside it: what stands over the box takes more lines, and
 *  it was gone under the foot of the page. One that the person had scrolled away
 *  from stays where it is. */
export function useInSight(page: RefObject<HTMLElement | null>) {
  useEffect(() => {
    const el = page.current;
    if (!el) return;
    let whole = false;
    // Told after the sizes in every frame: until then it holds for the size before.
    const sight = new IntersectionObserver((seen) => void (whole = seen[seen.length - 1]!.intersectionRatio > 0.98), { threshold: [0.98, 1] });
    const look = () => {
      sight.disconnect();
      whole = false;
      const box = document.activeElement;
      if (box?.matches("textarea, input")) sight.observe(box);
    };
    const sizes = new ResizeObserver(() => {
      if (whole) document.activeElement?.scrollIntoView({ block: "nearest" });
    });
    sizes.observe(el);
    el.addEventListener("focusin", look);
    el.addEventListener("focusout", look);
    return () => {
      sight.disconnect();
      sizes.disconnect();
      el.removeEventListener("focusin", look);
      el.removeEventListener("focusout", look);
    };
  }, [page]);
}

/** Keeps the box as tall as *words*, in a window that changes its size too. */
export function useHeight(box: RefObject<HTMLTextAreaElement | null>, words: string, most: number) {
  useLayoutEffect(() => {
    if (box.current) fitHeight(box.current, most);
  }, [box, words, most]);
  useLayoutEffect(() => {
    const el = box.current;
    return el ? onWidth(el, () => fitHeight(el, most)) : undefined;
  }, [box, most]);
}

/** The `ref` of a box of limited height inside a page: says in `data-more` where
 *  it goes on, and it fades there. Its bar shows only under the pointer: a script
 *  one is asked to allow, and a list of eight rows, looked as if they ended. */
export function goesOn(el: HTMLElement | null) {
  if (!el) return;
  const look = () => {
    const [above, below] = [el.scrollTop > 1, el.scrollTop + el.clientHeight < el.scrollHeight - 1];
    el.dataset.more = above && below ? "both" : above ? "above" : below ? "below" : "no";
  };
  look();
  const sizes = new ResizeObserver(look);
  const follow = () => {
    sizes.disconnect();
    for (const part of [el, ...el.children]) sizes.observe(part);
  };
  follow();
  const parts = new MutationObserver(follow);
  parts.observe(el, { childList: true });
  el.addEventListener("scroll", look, { passive: true });
  return () => {
    sizes.disconnect();
    parts.disconnect();
    el.removeEventListener("scroll", look);
  };
}

/** Whether a box shows less than it holds: a key then opens the rest. Told by
 *  the number of letters, the key stood under words that were all there, and
 *  none stood where a narrow column had cut them. While the box is open
 *  (*whole*) the last answer stands. */
export function useCut(box: RefObject<HTMLElement | null>, words: string, whole = false): boolean {
  const [cut, setCut] = useState(false);
  useLayoutEffect(() => {
    const el = box.current;
    if (!el || whole) return;
    const look = () => setCut(el.scrollHeight > el.clientHeight + 1);
    look();
    const sizes = new ResizeObserver(look);
    for (const part of [el, ...el.children]) sizes.observe(part);
    return () => sizes.disconnect();
  }, [box, words, whole]);
  return cut;
}

let pen: CanvasRenderingContext2D | null = null;

function widthOf(words: string, font: string): number {
  pen ??= document.createElement("canvas").getContext("2d");
  if (!pen) return 0;
  pen.font = font;
  return pen.measureText(words).width;
}

/** What an empty box of one line says: of *hints*, the longest first, the first
 *  it has room for. The browser would end a longer one where the box ends, in
 *  the middle of a word. */
export function useHint(box: RefObject<HTMLElement | null>, hints: string[]): string {
  const [at, setAt] = useState(0);
  const all = hints.join("\n");
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    const measure = () => {
      const { fontFamily, fontSize, paddingLeft, paddingRight } = getComputedStyle(el);
      const room = el.clientWidth - parseFloat(paddingLeft) - parseFloat(paddingRight);
      // Put away, as while the agent asks for a yes, it has no width.
      if (room <= 0) return;
      const words = all.split("\n");
      const fits = words.findIndex((w) => widthOf(w, `${fontSize} ${fontFamily}`) <= room);
      setAt(fits < 0 ? words.length - 1 : fits);
    };
    measure();
    const over = onWidth(el, measure);
    let live = true;
    void document.fonts.ready.then(() => live && measure());
    return () => {
      live = false;
      over();
    };
  }, [box, all]);
  return hints[Math.min(at, hints.length - 1)];
}
