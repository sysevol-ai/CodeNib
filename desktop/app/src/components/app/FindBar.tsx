import { useCallback, useEffect, useRef, useState } from "react";
import { ChevronDown, ChevronUp, Search, X } from "lucide-react";

/* Find in the open view (⌘F): one line of the page, under its bar and its
   tabs. The matches are marked where they are with the CSS highlight API, so
   the page itself is not changed under React. ⌘G and ⇧⌘G or Enter and ⇧Enter
   step through them, ⌘E finds the selected words, Esc closes. The code editor
   has the same line of its own (editorFind.ts): few of its lines are on the
   page. */

const ALL = "codenib-find";
const NOW = "codenib-find-now";
const MAX = 2000;

function inEditor(node: EventTarget | null) {
  return node instanceof Element && !!node.closest(".cm-editor");
}

/** Every place the words occur in the text under *root*, any case. */
function rangesOf(root: Element, words: string): Range[] {
  const needle = words.toLowerCase();
  const found: Range[] = [];
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
    acceptNode(node) {
      const parent = node.parentElement;
      if (!parent || parent.closest(".find-bar, [aria-hidden='true'], script, style")) return NodeFilter.FILTER_REJECT;
      return NodeFilter.FILTER_ACCEPT;
    },
  });
  for (let node = walker.nextNode(); node && found.length < MAX; node = walker.nextNode()) {
    const text = (node.nodeValue ?? "").toLowerCase();
    for (let at = text.indexOf(needle); at >= 0 && found.length < MAX; at = text.indexOf(needle, at + needle.length)) {
      const range = document.createRange();
      range.setStart(node, at);
      range.setEnd(node, at + needle.length);
      found.push(range);
    }
  }
  return found;
}

function clearMarks() {
  CSS.highlights?.delete(ALL);
  CSS.highlights?.delete(NOW);
}

export function FindBar({ root }: { root: () => Element | null }) {
  const [open, setOpen] = useState(false);
  const [words, setWords] = useState("");
  const [count, setCount] = useState(0);
  const [at, setAt] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const ranges = useRef<Range[]>([]);
  const atRef = useRef(0);

  const show = useCallback((index: number, scroll: boolean) => {
    const list = ranges.current;
    if (!list.length) {
      CSS.highlights?.delete(NOW);
      return;
    }
    const i = ((index % list.length) + list.length) % list.length;
    atRef.current = i;
    setAt(i);
    CSS.highlights?.set(NOW, new Highlight(list[i]));
    if (scroll) list[i].startContainer.parentElement?.scrollIntoView({ block: "center" });
  }, []);

  // Look again as the words or the page change, keeping the place.
  const look = useCallback(
    (scroll: boolean) => {
      const where = root();
      if (!open || !where || !words) {
        ranges.current = [];
        setCount(0);
        clearMarks();
        return;
      }
      ranges.current = rangesOf(where, words);
      setCount(ranges.current.length);
      CSS.highlights?.set(ALL, new Highlight(...ranges.current));
      show(Math.min(atRef.current, Math.max(0, ranges.current.length - 1)), scroll);
    },
    [open, words, root, show],
  );

  useEffect(() => {
    atRef.current = 0;
    look(true);
  }, [words, open, look]);

  useEffect(() => {
    const where = root();
    if (!open || !where || !words) return;
    let timer = 0;
    const observer = new MutationObserver((records) => {
      // The bar's own count changing is not the page changing.
      if (records.every((r) => (r.target instanceof Element ? r.target : r.target.parentElement)?.closest(".find-bar"))) return;
      window.clearTimeout(timer);
      timer = window.setTimeout(() => look(false), 150);
    });
    observer.observe(where, { subtree: true, childList: true, characterData: true });
    return () => {
      observer.disconnect();
      window.clearTimeout(timer);
    };
  }, [open, words, root, look]);

  useEffect(() => () => clearMarks(), []);

  const begin = useCallback((seed?: string) => {
    // The editor has a search of its own: few of its lines are on the page.
    if (document.querySelector(".window-main .file-editor")) {
      window.dispatchEvent(new CustomEvent("codenib:editor-find", { detail: "find" }));
      return;
    }
    // Folded steps are looked in too.
    window.dispatchEvent(new Event("codenib:unfold"));
    setOpen(true);
    if (seed) setWords(seed);
    window.setTimeout(() => {
      input.current?.focus();
      input.current?.select();
    }, 0);
  }, []);

  const step = useCallback(
    (by: 1 | -1) => {
      if (document.querySelector(".window-main .file-editor")) {
        window.dispatchEvent(new CustomEvent("codenib:editor-find", { detail: by > 0 ? "find-next" : "find-previous" }));
        return;
      }
      if (!open) return begin();
      show(atRef.current + by, true);
    },
    [open, begin, show],
  );

  const close = useCallback(() => {
    setOpen(false);
    clearMarks();
  }, []);

  // A file's source is searched on the editor's own line: this one goes when
  // the page under it becomes one, and two lines never stand over the code.
  useEffect(() => {
    const where = root();
    if (!open || !where) return;
    const shown = new MutationObserver(() => where.querySelector(".file-editor") && close());
    shown.observe(where, { subtree: true, childList: true });
    return () => shown.disconnect();
  }, [open, root, close]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!(e.metaKey || e.ctrlKey) || e.altKey || inEditor(e.target)) return;
      const key = e.key.toLowerCase();
      if (key === "f" && !e.shiftKey) {
        e.preventDefault();
        begin();
      } else if (key === "g") {
        e.preventDefault();
        step(e.shiftKey ? -1 : 1);
      } else if (key === "e" && !e.shiftKey) {
        const picked = window.getSelection()?.toString().trim();
        if (!picked) return;
        e.preventDefault();
        begin(picked.split("\n")[0].slice(0, 200));
      }
    };
    const onMenu = (e: Event) => {
      const id = (e as CustomEvent<string>).detail;
      if (id === "find") begin();
      else if (id === "find-next") step(1);
      else if (id === "find-previous") step(-1);
      else if (id === "find-selection") {
        const picked = window.getSelection()?.toString().trim();
        if (picked) begin(picked.split("\n")[0].slice(0, 200));
      }
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("codenib:find", onMenu);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("codenib:find", onMenu);
    };
  }, [begin, step]);

  if (!open) return null;
  return (
    <div className="find-bar" role="search">
      <Search />
      <input
        ref={input}
        value={words}
        placeholder="Find"
        aria-label="Find in this view"
        spellCheck={false}
        onChange={(e) => setWords(e.target.value)}
        onKeyDown={(e) => {
          // Enter that ends a word being composed is not a step; WebKit sends
          // that one after the composing.
          if (e.key === "Enter" && !e.nativeEvent.isComposing && e.keyCode !== 229) {
            e.preventDefault();
            show(atRef.current + (e.shiftKey ? -1 : 1), true);
          } else if (e.key === "Escape") {
            e.preventDefault();
            close();
          }
        }}
      />
      <span className="find-count" aria-live="polite">
        {words ? (count ? `${at + 1} of ${count}${count >= MAX ? "+" : ""}` : "No results") : ""}
      </span>
      <button type="button" title="Previous (⇧⌘G)" aria-label="Previous match" disabled={!count} onClick={() => step(-1)}>
        <ChevronUp />
      </button>
      <button type="button" title="Next (⌘G)" aria-label="Next match" disabled={!count} onClick={() => step(1)}>
        <ChevronDown />
      </button>
      <button type="button" title="Close (Esc)" aria-label="Close find" onClick={close}>
        <X />
      </button>
    </div>
  );
}
