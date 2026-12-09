import { Save, X } from "lucide-react";
import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Kbd } from "@/components/ui/kbd";
import { message } from "@/lib/backend";
import { highlightLines } from "@/lib/highlight";
import { repoPath, useStore } from "@/lib/store";

const INDENT = "    ";

/** The whole file, editable in place: the text sits over the same syntax
 *  colour as the read view, with line numbers, Tab and indentation kept on
 *  Return. ⌘S saves to the checkout, Esc closes. No agent, no worktree. */
/** Unsaved text from an earlier close, and the file it was typed over. */
export type Draft = { base: string; text: string };

export function FileEditor({
  repo,
  file,
  draft,
  onClose,
}: {
  repo: string;
  file: string;
  /** Edits closed without saving, brought back by Undo. */
  draft?: Draft | null;
  /** The saved text, or null; closing with edits unsaved passes them as `left`. */
  onClose: (saved: string | null, left?: Draft) => void;
}) {
  const { data, call } = useStore();
  const d = data[repo];
  const [opened, setOpened] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const box = useRef<HTMLTextAreaElement>(null);
  const colour = useRef<HTMLPreElement>(null);
  const numbers = useRef<HTMLDivElement>(null);
  // Find and replace (⌘F): matches are selected in the text one at a time.
  const [finding, setFinding] = useState(false);
  const [needle, setNeedle] = useState("");
  const [swap, setSwap] = useState("");
  const [caseful, setCaseful] = useState(false);
  const findBox = useRef<HTMLInputElement>(null);
  const hits = useMemo(() => {
    if (!needle) return [] as number[];
    const hay = caseful ? text : text.toLowerCase();
    const find = caseful ? needle : needle.toLowerCase();
    const at: number[] = [];
    for (let i = hay.indexOf(find); i !== -1 && at.length < 10000; i = hay.indexOf(find, i + find.length)) at.push(i);
    return at;
  }, [text, needle, caseful]);
  const [hit, setHit] = useState(-1);
  // Where the current match sits, in rows and character columns (tabs at 4).
  const mark = useMemo(() => {
    if (!finding || hit < 0 || hit >= hits.length) return null;
    const at = hits[hit];
    const before = text.slice(0, at);
    const row = before.split("\n").length - 1;
    const lineStart = before.lastIndexOf("\n") + 1;
    const col = before.slice(lineStart).replace(/\t/g, "    ").length;
    return { row, col, len: needle.length };
  }, [finding, hit, hits, text, needle]);

  useEffect(() => {
    const path = repoPath(d, `/files/raw?path=${encodeURIComponent(file)}`);
    if (!path) return;
    let live = true;
    call<{ content: string }>(repo, "GET", path)
      .then((r) => {
        if (!live) return;
        setOpened(r.content);
        if (draft && draft.base !== r.content) toast("The file changed on disk since; your unsaved edits no longer apply");
        setText(draft && draft.base === r.content ? draft.text : r.content);
        window.requestAnimationFrame(() => box.current?.focus());
      })
      .catch((e) => live && setError(message(e)));
    return () => {
      live = false;
    };
    // Opened once per file.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [repo, file]);

  const lines = useMemo(() => highlightLines(text, file), [text, file]);
  const changed = opened !== null && text !== opened;

  const save = async () => {
    if (opened === null || saving) return;
    if (!changed) return onClose(null);
    const path = repoPath(d, "/files/write");
    if (!path) return;
    setSaving(true);
    try {
      await call(repo, "POST", path, { path: file, expect: opened, text });
      toast.success(`Saved ${file.split("/").pop()}`);
      onClose(text);
    } catch (e) {
      toast.error(message(e));
    } finally {
      setSaving(false);
    }
  };

  // Closing never asks: unsaved edits can be brought back with Undo.
  const close = () => onClose(null, changed && opened !== null ? { base: opened, text } : undefined);

  // Keep the colour and the numbers under the text as it scrolls.
  const follow = () => {
    const el = box.current;
    if (!el) return;
    if (colour.current) {
      colour.current.scrollTop = el.scrollTop;
      colour.current.scrollLeft = el.scrollLeft;
    }
    if (numbers.current) numbers.current.scrollTop = el.scrollTop;
  };

  // Replace the selection, keeping undo where the browser supports it.
  const put = (el: HTMLTextAreaElement, insert: string, start: number, end: number, caret: number) => {
    el.setSelectionRange(start, end);
    if (!document.execCommand?.("insertText", false, insert)) {
      el.setRangeText(insert, start, end, "end");
      setText(el.value);
    }
    el.setSelectionRange(caret, caret);
  };

  // Select a match in the text and bring it into view.
  const show = (i: number) => {
    const el = box.current;
    if (!el || !hits.length) return setHit(-1);
    const n = ((i % hits.length) + hits.length) % hits.length;
    setHit(n);
    const at = hits[n];
    el.focus();
    el.setSelectionRange(at, at + needle.length);
    const row = text.slice(0, at).split("\n").length - 1;
    el.scrollTop = Math.max(0, row * 20 - el.clientHeight / 2);
    follow();
    window.requestAnimationFrame(() => findBox.current?.focus());
  };
  const next = (back = false) => {
    const el = box.current;
    if (!hits.length) return;
    if (hit < 0 && el) {
      // From the caret: the first match after it, or before it going back.
      const from = el.selectionStart;
      const after = hits.findIndex((h) => h >= from);
      return show(back ? (after <= 0 ? hits.length - 1 : after - 1) : after < 0 ? 0 : after);
    }
    show(hit + (back ? -1 : 1));
  };
  const openFind = () => {
    const el = box.current;
    const picked = el ? el.value.slice(el.selectionStart, el.selectionEnd) : "";
    if (picked && !picked.includes("\n")) setNeedle(picked);
    setFinding(true);
    setHit(-1);
    window.requestAnimationFrame(() => findBox.current?.select());
  };
  const replaceOne = () => {
    const el = box.current;
    if (!el || hit < 0 || !hits.length) return next();
    const at = hits[hit];
    el.focus();
    el.setSelectionRange(at, at + needle.length);
    if (!document.execCommand?.("insertText", false, swap)) {
      el.setRangeText(swap, at, at + needle.length, "end");
      setText(el.value);
    }
    setHit(-1);
    window.requestAnimationFrame(() => findBox.current?.focus());
  };
  const replaceAll = () => {
    if (!hits.length) return;
    let out = "";
    let last = 0;
    for (const at of hits) {
      out += text.slice(last, at) + swap;
      last = at + needle.length;
    }
    out += text.slice(last);
    const el = box.current;
    if (el) {
      el.focus();
      el.select();
      if (!document.execCommand?.("insertText", false, out)) setText(out);
    } else setText(out);
    toast(`Replaced ${hits.length} ${hits.length === 1 ? "match" : "matches"}`);
    setHit(-1);
  };
  const onFindKey = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter") {
      e.preventDefault();
      next(e.shiftKey);
    } else if (e.key === "Escape") {
      e.preventDefault();
      setFinding(false);
      box.current?.focus();
    } else if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s") {
      e.preventDefault();
      void save();
    } else if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "g") {
      e.preventDefault();
      next(e.shiftKey);
    }
  };

  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    const el = e.currentTarget;
    const { selectionStart: start, selectionEnd: end, value } = el;
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "f") {
      e.preventDefault();
      openFind();
    } else if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "g" && finding) {
      e.preventDefault();
      next(e.shiftKey);
    } else if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s") {
      e.preventDefault();
      void save();
    } else if (e.key === "Escape") {
      e.preventDefault();
      close();
    } else if (e.key === "Tab") {
      e.preventDefault();
      const from = value.lastIndexOf("\n", start - 1) + 1;
      if (start === end && !e.shiftKey) {
        put(el, INDENT, start, end, start + INDENT.length);
        return;
      }
      // A block: indent or outdent every line it touches.
      const to = end > start && value[end - 1] === "\n" ? end - 1 : end;
      const block = value.slice(from, to).split("\n");
      const moved = block.map((line) => (e.shiftKey ? line.replace(/^( {1,4}|\t)/, "") : INDENT + line));
      const insert = moved.join("\n");
      el.setSelectionRange(from, to);
      if (!document.execCommand?.("insertText", false, insert)) {
        el.setRangeText(insert, from, to, "select");
        setText(el.value);
      }
      el.setSelectionRange(from, from + insert.length);
    } else if (e.key === "Enter" && !e.metaKey && !e.ctrlKey) {
      // Keep the line's indentation, one step more after an opener.
      const from = value.lastIndexOf("\n", start - 1) + 1;
      const line = value.slice(from, start);
      let indent = line.match(/^[ \t]*/)?.[0] ?? "";
      if (/[:{[(]\s*$/.test(line)) indent += INDENT;
      e.preventDefault();
      const insert = `\n${indent}`;
      put(el, insert, start, end, start + insert.length);
    }
  };

  if (error) return <p className="file-error">{error}</p>;
  if (opened === null) return <p className="file-note-where">Opening the file to edit…</p>;
  return (
    <section className="file-editor" aria-label={`Editing ${file}`}>
      <header className="fe-head">
        <span className="fe-state">{changed ? "Edited, not saved" : "No changes yet"}</span>
        <span className="fe-actions">
          <Button size="sm" variant="ghost" onClick={close}>
            <X /> Close <Kbd>Esc</Kbd>
          </Button>
          <Button size="sm" onClick={() => void save()} disabled={saving || !changed}>
            <Save /> {saving ? "Saving…" : "Save"} <Kbd>⌘S</Kbd>
          </Button>
        </span>
      </header>
      {finding && (
        <div className="fe-find" role="search">
          <input
            ref={findBox}
            className="fe-find-input"
            placeholder="Find"
            value={needle}
            onChange={(e) => (setNeedle(e.target.value), setHit(-1))}
            onKeyDown={onFindKey}
            aria-label="Find"
          />
          <input
            className="fe-find-input"
            placeholder="Replace with"
            value={swap}
            onChange={(e) => setSwap(e.target.value)}
            onKeyDown={onFindKey}
            aria-label="Replace with"
          />
          <span className="fe-find-count" aria-live="polite">
            {needle ? (hits.length ? `${hit >= 0 ? hit + 1 : "–"} of ${hits.length}` : "No matches") : ""}
          </span>
          <label className="fe-find-case">
            <input type="checkbox" checked={caseful} onChange={(e) => (setCaseful(e.target.checked), setHit(-1))} />
            Aa
          </label>
          <Button size="sm" variant="ghost" onClick={() => next(true)} disabled={!hits.length}>
            Previous
          </Button>
          <Button size="sm" variant="ghost" onClick={() => next()} disabled={!hits.length}>
            Next
          </Button>
          <Button size="sm" variant="outline" onClick={replaceOne} disabled={!hits.length}>
            Replace
          </Button>
          <Button size="sm" variant="outline" onClick={replaceAll} disabled={!hits.length}>
            Replace all
          </Button>
          <button
            type="button"
            className="blame-clear"
            onClick={() => (setFinding(false), box.current?.focus())}
            aria-label="Close find"
          >
            <X />
          </button>
        </div>
      )}
      <div className="fe-body">
        <div className="fe-numbers" ref={numbers} aria-hidden="true">
          {lines.map((_, i) => (
            <span key={i}>{i + 1}</span>
          ))}
        </div>
        <div className="fe-stack">
          <pre className="fe-colour hljs" ref={colour} aria-hidden="true">
            {mark && (
              <span
                className="fe-mark"
                style={{ top: 10 + mark.row * 20, left: `${mark.col}ch`, width: `${mark.len}ch` }}
              />
            )}
            {lines.map((html, i) => (
              <span key={i} className="fe-line" dangerouslySetInnerHTML={{ __html: html || " " }} />
            ))}
          </pre>
          <textarea
            ref={box}
            className="fe-text"
            value={text}
            spellCheck={false}
            autoCapitalize="off"
            autoCorrect="off"
            wrap="off"
            onChange={(e) => setText(e.target.value)}
            onScroll={follow}
            onKeyDown={onKey}
          />
        </div>
      </div>
    </section>
  );
}
