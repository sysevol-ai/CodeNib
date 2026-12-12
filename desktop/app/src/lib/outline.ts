// The outline palette and the file on screen talk by window events: the
// palette says which symbol is highlighted, and whichever of the file view
// and its editor shows the file moves to it.

/** One type, function or constant of a file, as /files/outline lists it. */
export interface OutlineItem {
  /** What stands before the name in the source: "async def". */
  head: string;
  name: string;
  kind: "type" | "function" | "value";
  depth: number;
  line: number;
  end_line: number;
}

/** Asked as the palette opens; the view showing the file fills it in. */
export interface OutlineAsk {
  /** The text on screen, when all of it is there: what the outline is of. */
  text?: string;
  /** The line the person is at. */
  line?: number;
}

export type Peek =
  /** Show these lines, and come back later. */
  | { to: "show"; line: number; end: number }
  /** Scroll the file, and say which line is then in sight. */
  | { to: "scroll"; by: number; line?: number }
  /** Go back to where the person was. */
  | { to: "back" }
  /** Stay here: the symbol was chosen. `taken` once a view has gone there. */
  | { to: "stay"; line: number; taken?: boolean };

const ASK = "codenib:outline-ask";
const PEEK = "codenib:outline-peek";

export function askOutline(): OutlineAsk {
  const detail: OutlineAsk = {};
  window.dispatchEvent(new CustomEvent(ASK, { detail }));
  return detail;
}

/** Tell the view showing the file; whether it has done all there is to do. */
export function peekAt(detail: Peek): boolean {
  window.dispatchEvent(new CustomEvent(PEEK, { detail }));
  return detail.to === "stay" && !!detail.taken;
}

/** Answer the palette, until the function returned is called. */
export function onOutline(ask: (detail: OutlineAsk) => void, peek: (detail: Peek) => void): () => void {
  const asked = (e: Event) => ask((e as CustomEvent<OutlineAsk>).detail);
  const peeked = (e: Event) => peek((e as CustomEvent<Peek>).detail);
  window.addEventListener(ASK, asked);
  window.addEventListener(PEEK, peeked);
  return () => {
    window.removeEventListener(ASK, asked);
    window.removeEventListener(PEEK, peeked);
  };
}

/** The innermost symbol a line is in, else the last one before it. */
export function symbolAt(items: OutlineItem[], line: number): number {
  let best = -1;
  items.forEach((item, i) => {
    if (item.line > line) return;
    const inside = item.end_line >= line;
    if (best < 0 || inside || items[best].end_line < line) best = i;
  });
  return best < 0 ? 0 : best;
}
