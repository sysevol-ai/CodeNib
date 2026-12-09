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
export function FileEditor({ repo, file, onClose }: { repo: string; file: string; onClose: (saved: string | null) => void }) {
  const { data, call } = useStore();
  const d = data[repo];
  const [opened, setOpened] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const box = useRef<HTMLTextAreaElement>(null);
  const colour = useRef<HTMLPreElement>(null);
  const numbers = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const path = repoPath(d, `/files/raw?path=${encodeURIComponent(file)}`);
    if (!path) return;
    let live = true;
    call<{ content: string }>(repo, "GET", path)
      .then((r) => {
        if (!live) return;
        setOpened(r.content);
        setText(r.content);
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

  const close = () => {
    if (changed && !window.confirm("Discard your changes to this file?")) return;
    onClose(null);
  };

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

  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    const el = e.currentTarget;
    const { selectionStart: start, selectionEnd: end, value } = el;
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s") {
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
      <div className="fe-body">
        <div className="fe-numbers" ref={numbers} aria-hidden="true">
          {lines.map((_, i) => (
            <span key={i}>{i + 1}</span>
          ))}
        </div>
        <div className="fe-stack">
          <pre className="fe-colour hljs" ref={colour} aria-hidden="true">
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
