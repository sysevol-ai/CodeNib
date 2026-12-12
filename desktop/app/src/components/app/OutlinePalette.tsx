import { useEffect, useMemo, useRef, useState } from "react";
import { CommandDialog, CommandInput, CommandItem, CommandList } from "@/components/ui/command";
import { rankBy } from "@/lib/fileMatch";
import { askOutline, peekAt, symbolAt, type OutlineItem, type Peek } from "@/lib/outline";
import { useShown } from "@/lib/places";
import { repoPath, useStore } from "@/lib/store";
import { cn } from "@/lib/utils";
import { Marked } from "./Marked";

/** Rows drawn at once; a longer outline goes on as its name is typed. */
const MOST = 400;

/** The path bar, ⌘J or "@": the types and functions of the file on screen,
 *  as an editor's outline. Moving through them, with the keys or the mouse,
 *  shows each in the file behind, and scrolling that moves through them;
 *  ↩ or a click stays there, Esc goes back. */
export function OutlinePalette() {
  const { palette, setPalette, view, data, call, go } = useStore();
  const open = palette.open && palette.mode === "outline";
  const repo = view.kind === "files" ? view.repo : "";
  const file = view.kind === "files" ? (view.file ?? "") : "";
  const checkout = "checkout" in view ? view.checkout : undefined;
  const { at } = useShown(repo, checkout);
  const path = repo ? repoPath(data[repo], "/files/outline") : null;

  const [items, setItems] = useState<OutlineItem[] | null>(null);
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState(0);
  // The file moves only once the person does: opening it changes nothing.
  const moved = useRef(false);
  // What moved it last: the keys bring the row into sight, the mouse is on
  // it already, and the file is where its own scrolling took it.
  const by = useRef<"keys" | "mouse" | "file">("keys");
  const list = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    setItems(null);
    setQuery("");
    setSelected(0);
    moved.current = false;
    by.current = "keys";
    // Nothing to list here: find a file instead.
    const files = () => setPalette({ open: true, mode: "files", query: palette.query });
    if (!path || !file) return files();
    const here = askOutline();
    let live = true;
    call<{ available: boolean; items: OutlineItem[] }>(repo, "POST", path, { path: file, at, text: here.text })
      .then((r) => {
        if (!live) return;
        if (!r.available) return files();
        setItems(r.items);
        setSelected(here.line ? symbolAt(r.items, here.line) : 0);
      })
      // A host whose CodeNib is older has no outline to give.
      .catch(() => live && files());
    return () => {
      live = false;
    };
    // Read once each time it opens.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, repo, file, at, path]);

  const q = query.trim();
  // Found ones stay in the file's order, indented as they were; the best
  // match is the one highlighted.
  const { rows, best } = useMemo(() => {
    const all = (items ?? []).map((item, i) => ({ item, i }));
    if (!q) return { rows: all, best: undefined };
    const found = rankBy(all, (r) => r.item.name, q, all.length);
    return { rows: [...found].sort((a, b) => a.i - b.i), best: found[0]?.i };
  }, [items, q]);
  // Enough rows to reach the highlighted one, however far down it is.
  const reach = rows.findIndex((r) => r.i === selected);
  const shown = rows.slice(0, Math.max(MOST, reach + 50));

  useEffect(() => {
    if (best !== undefined) setSelected(best);
  }, [best]);
  useEffect(() => {
    if (!open || !items?.length) return;
    if (by.current !== "mouse")
      list.current?.querySelector(`[data-row="${selected}"]`)?.scrollIntoView({ block: moved.current ? "nearest" : "center" });
    const item = items[selected];
    if (moved.current && item && by.current !== "file") peekAt({ to: "show", line: item.line, end: item.end_line });
  }, [open, items, selected, q]);

  // The mouse: the row under it, once it has really moved, or a wheel has
  // brought another under it. Rows the keys scroll past it are not chosen.
  const mouse = useRef<{ x: number; y: number; wheeled: number } | null>(null);
  const toMouse = () => {
    const m = mouse.current;
    const row = m && document.elementFromPoint(m.x, m.y)?.closest<HTMLElement>(".outline-row");
    if (!row) return;
    moved.current = true;
    by.current = "mouse";
    setSelected(Number(row.dataset.row));
  };
  useEffect(() => {
    if (!open) return;
    mouse.current = null;
    const onMove = (e: PointerEvent) => {
      const was = mouse.current;
      mouse.current = { x: e.clientX, y: e.clientY, wheeled: was?.wheeled ?? 0 };
      // The first is where it already was as the list opened over it.
      if (was && (was.x !== e.clientX || was.y !== e.clientY)) toMouse();
    };
    const onWheel = (e: WheelEvent) => {
      if (e.target instanceof Element && e.target.closest(".outline-palette")) {
        if (mouse.current) mouse.current.wheeled = performance.now();
        return;
      }
      if (!items?.length) return;
      const detail: Peek = { to: "scroll", by: e.deltaMode ? e.deltaY * 20 : e.deltaY };
      peekAt(detail);
      if (!detail.line) return;
      moved.current = true;
      by.current = "file";
      setSelected(symbolAt(items, detail.line));
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("wheel", onWheel, { capture: true, passive: true });
    return () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("wheel", onWheel, { capture: true });
    };
  }, [open, items]);

  const close = () => {
    if (moved.current) peekAt({ to: "back" });
    setPalette({ open: false });
  };
  const choose = (item: OutlineItem) => {
    const done = peekAt({ to: "stay", line: item.line });
    setPalette({ open: false });
    if (!done) go({ kind: "files", repo, page: "", file, line: item.line, checkout });
  };

  return (
    <CommandDialog
      open={open && !!file}
      onOpenChange={(o) => !o && close()}
      title={`Symbols in ${file.split("/").pop()}`}
      description="Jump to a type or function of this file"
      className="palette outline-palette"
      overlayClassName="outline-overlay"
      showCloseButton={false}
      shouldFilter={false}
      disablePointerSelection
      selected={`symbol ${selected}`}
      onSelectedChange={(value) => {
        const i = Number(value.split(" ")[1]);
        if (Number.isInteger(i) && moved.current && by.current === "keys") setSelected(i);
      }}
    >
      <CommandInput
        placeholder={`Search symbols in ${file.split("/").pop()}`}
        value={query}
        onValueChange={(v) => {
          moved.current = true;
          by.current = "keys";
          setQuery(v);
        }}
        onKeyDown={(e) => {
          if (["ArrowDown", "ArrowUp", "Home", "End"].includes(e.key) || e.ctrlKey) {
            moved.current = true;
            by.current = "keys";
          }
        }}
      />
      <CommandList
        ref={list}
        className="outline-list"
        onScroll={() => mouse.current && performance.now() - mouse.current.wheeled < 250 && toMouse()}
      >
        {items === null && <p className="palette-wait">Reading the symbols…</p>}
        {items?.length === 0 && <p className="palette-wait">This file has no types or functions.</p>}
        {!!items?.length && rows.length === 0 && <p className="palette-wait">No symbol matches.</p>}
        {shown.map(({ item, i }) => (
          <CommandItem key={i} value={`symbol ${i}`} data-row={i} className="outline-row" onSelect={() => choose(item)}>
            <span className="outline-label" style={{ marginLeft: `${item.depth * 2}ch` }}>
              {item.head && (
                <span className="outline-head">
                  {item.head}
                  {!/[.&*:]$/.test(item.head) && " "}
                </span>
              )}
              <span className={cn("outline-name", `is-${item.kind}`)}>
                <Marked text={item.name} query={q} />
              </span>
            </span>
            <span className="outline-line">{item.line}</span>
          </CommandItem>
        ))}
        {rows.length > shown.length && (
          <p className="palette-wait">{rows.length - shown.length} more: type a name to find one.</p>
        )}
      </CommandList>
    </CommandDialog>
  );
}
