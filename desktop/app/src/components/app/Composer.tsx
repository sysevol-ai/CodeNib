import { ArrowUp, Square, X } from "lucide-react";
import { useLayoutEffect, useRef, useState, type ReactNode, type RefObject } from "react";
import type { WriterId } from "@/lib/backend";
import type { Waiting } from "@/lib/followUp";
import { cn } from "@/lib/utils";
import { askIn } from "./AskBox";
import { useComposerMenu } from "./ComposerMenu";
import type { Settings } from "./ModelPick";
import { PATH_TYPE } from "./RepoFiles";
import { Added, usePastedPictures } from "./Pictures";
import { splitPictures, wordsOnly } from "@/lib/pictures";

const TALLEST = 220;

/** The box a conversation is carried on in, the same in a task's own screen
 *  and beside a file: ↩ sends and ⇧↩ starts a line, @ names a file (or drop
 *  one from the sidebar), / runs one of the agent's commands. While the agent
 *  works, what is sent waits its turn; ⌥⌘↩ stops the agent to hear it now. */
export function Composer({
  repo,
  thread,
  agent,
  text,
  setText,
  box,
  placeholder,
  disabled,
  canSend = true,
  sendLabel = "Send",
  running,
  hears,
  asks = false,
  onSend,
  onSendNow,
  onFork,
  onStop,
  onEscape,
  waiting,
  onTakeBack,
  chips,
  options,
  foot,
  width,
  settings,
  className,
}: {
  repo: string;
  /** Whose box it is, where one box goes from thread to thread. */
  thread?: string;
  agent: WriterId;
  text: string;
  setText: (text: string | ((was: string) => string)) => void;
  box: RefObject<HTMLTextAreaElement | null>;
  placeholder: string;
  /** Not to type in yet, as while the repository opens. */
  disabled?: boolean;
  /** Something is being sent right now. */
  canSend?: boolean;
  sendLabel?: string;
  running: boolean;
  /** What is sent now reaches the working agent at its next step. */
  hears?: boolean;
  /** The agent waits for a yes or a no. Its request then stands in this box's
   *  place, unless something is being written here. */
  asks?: boolean;
  onSend: () => void;
  /** Stops the agent to hear what is in the box, or what already waits. */
  onSendNow?: () => void;
  /** Sends what is in the box to a new task that goes on from this one (⌘↩). */
  onFork?: () => void;
  /** Stops the agent: the button shows while it works and the box is empty. */
  onStop?: () => void;
  onEscape?: () => void;
  waiting?: Waiting;
  onTakeBack: () => void;
  /** What goes along with the message. */
  chips?: ReactNode;
  /** Settings unfolded between the words and the last row. */
  options?: ReactNode;
  foot?: ReactNode;
  /** What `/model`, `/effort` and `/mode` change. */
  settings?: Settings;
  /** The box's width when that can change, to fit its height again. */
  width?: number;
  className?: string;
}) {
  const pics = usePastedPictures({ repo, thread, text, setText });
  const { words, setWords } = pics;
  const menu = useComposerMenu({ repo, agent, text: words, setText: setWords, box, settings });
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, TALLEST)}px`;
  }, [box, words, width]);
  // What is sent is what the box holds then, with the pictures that came.
  const latest = useRef({ text, canSend, onSend, onFork });
  latest.current = { text, canSend, onSend, onFork };
  const [writing, setWriting] = useState(false);
  const asked = useRef(false);
  useLayoutEffect(() => {
    const el = box.current;
    const at = document.activeElement;
    if (asks) setWriting(!!latest.current.text.trim() && at === el);
    // Back in its place, it takes the keys again if they are free.
    else if (asked.current && (!at || at === document.body) && !window.getSelection()?.toString()) el?.focus({ preventScroll: true });
    asked.current = asks;
  }, [asks, box]);
  const send = (fork = false) =>
    pics.whenHere(() => {
      const now = latest.current;
      if (!now.text.trim() || !now.canSend) return;
      if (fork && now.onFork) now.onFork();
      else now.onSend();
      setWriting(false);
      askIn(box.current)?.focus({ preventScroll: true });
    });
  const dropPath = (path: string) => {
    const el = box.current;
    const at = el?.selectionStart ?? words.length;
    const before = words.slice(0, at);
    const mention = `${before && !/\s$/.test(before) ? " " : ""}@${path} `;
    setWords(before + mention + words.slice(at));
    window.requestAnimationFrame(() => {
      el?.focus();
      el?.setSelectionRange(at + mention.length, at + mention.length);
    });
  };
  const waits = waiting ? splitPictures(waiting.text).paths : [];
  return (
    <form
      className={cn("ag-box", className)}
      data-away={asks && !writing ? "yes" : undefined}
      onFocus={() => asks && setWriting(true)}
      onDragOver={(e) => {
        if (!e.dataTransfer.types.includes(PATH_TYPE)) return pics.onDragOver(e);
        e.preventDefault();
        e.dataTransfer.dropEffect = "copy";
      }}
      onDrop={(e) => {
        const path = e.dataTransfer.getData(PATH_TYPE);
        if (!path) return pics.onDrop(e);
        e.preventDefault();
        dropPath(path);
      }}
      onSubmit={(e) => {
        e.preventDefault();
        send();
      }}
    >
      {waiting && (
        <div className="ag-waiting" data-failed={waiting.failed ? "yes" : undefined}>
          <span title={wordsOnly(waiting.text)}>
            {waiting.failed ? "Not sent" : waiting.now ? "Sending" : waiting.sent ? "Read at the next step" : "Next"}: {wordsOnly(waiting.text)}
          </span>
          {waits.length > 0 && (
            <span className="pics">
              {waits.map((p) => (
                <Added key={p} repo={repo} path={p} />
              ))}
            </span>
          )}
          {running && onSendNow && !waiting.now && !waiting.failed && (
            <button type="button" className="ag-now" title="Stop the agent and send this now (⌥⌘↩)" onClick={onSendNow}>
              Send now
            </button>
          )}
          <button type="button" aria-label="Take it back to edit" title="Take it back to edit" onClick={onTakeBack}>
            <X />
          </button>
        </div>
      )}
      {menu.menu}
      {chips}
      {pics.row}
      <textarea
        ref={box}
        rows={1}
        value={words}
        onPaste={pics.onPaste}
        disabled={disabled}
        aria-label="Message to the agent"
        placeholder={placeholder}
        onChange={(e) => {
          setWords(e.target.value);
          if (asks) setWriting(true);
          menu.track(e);
        }}
        onSelect={menu.track}
        onKeyDown={(e) => {
          // Enter also ends a word typed with an input method.
          if (e.nativeEvent.isComposing || e.keyCode === 229) return;
          if (menu.onKey(e)) return;
          if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault();
            if ((e.metaKey || e.ctrlKey) && e.altKey && running && onSendNow) {
              if (text.trim() || waiting) onSendNow();
            } else send((e.metaKey || e.ctrlKey) && !e.altKey && !!onFork);
          } else if (e.key === "Escape" && onEscape) {
            e.preventDefault();
            onEscape();
          }
        }}
      />
      {options}
      <div className="ag-row">
        {foot && <span className="ag-foot">{foot}</span>}
        {pics.button}
        {running && onStop && !text.trim() && !pics.busy ? (
          <button type="button" className="ag-send" aria-label="Stop" title="Stop (Esc)" onClick={onStop}>
            <Square />
          </button>
        ) : (
          <button
            type="submit"
            className={cn("ag-send", text.trim() && "is-on")}
            aria-label={sendLabel}
            title={running ? `${hears ? "Send, to read at its next step" : "Send when it is done"} (↩)${onSendNow ? ", or stop it and send now (⌥⌘↩)" : ""}` : `${sendLabel} (↩)${onFork ? ", or to a new fork (⌘↩)" : ""}`}
            disabled={(!text.trim() && !pics.busy) || !canSend || disabled}
          >
            <ArrowUp />
          </button>
        )}
      </div>
    </form>
  );
}
