import { CornerDownRight, CornerUpLeft } from "lucide-react";
import { useContext, useRef, useState } from "react";
import { useCut } from "@/hooks/use-box";
import type { TaskEvent } from "@/lib/model";
import { threadAt } from "@/lib/machines";
import { useStore } from "@/lib/store";
import type { FindFile } from "@/lib/fileRefs";
import { Markdown } from "./markdown";
import { TalkPlace } from "./Pictures";

/** A message between two threads: whose it is, and its words. It is set apart
 *  from what the person and this agent say. */
export function StepLetter({ e, findFile }: { e: TaskEvent; findFile?: FindFile }) {
  const { go, data, repos } = useStore();
  const repo = useContext(TalkPlace)?.repo;
  const [whole, setWhole] = useState(false);
  const text = (e.text ?? "").trim();
  const long = text.length > 420 || text.split("\n").length > 7;
  const words = useRef<HTMLDivElement>(null);
  const cut = useCut(words, text, whole);
  const known = !repo || !e.thread
    ? null
    : e.thread.includes("--")
      ? threadAt(repos, data, repo, e.thread)
      : data[repo]?.notes?.tasks.some((t) => t.id === e.thread)
        ? { repo, task: e.thread }
        : null;
  const sent = e.kind === "sent";
  return (
    <li className="tp-letter" data-way={sent ? "sent" : "heard"} data-held={e.output ? "yes" : undefined}>
      <p className="tp-letter-who">
        {sent ? <CornerDownRight aria-hidden="true" /> : <CornerUpLeft aria-hidden="true" />}
        {sent ? "To" : "From"}{" "}
        {known ? (
          <button type="button" className="sb-link" title="Open that thread" onClick={() => go({ kind: "task", ...known })}>
            {e.name}
          </button>
        ) : (
          <span>{e.name || "another thread"}</span>
        )}
      </p>
      <div ref={words} className="tp-letter-text note-md" data-clamped={long && !whole ? "yes" : undefined} data-cut={cut && !whole ? "yes" : undefined}>
        <Markdown text={text} findFile={findFile} />
      </div>
      {cut && (
        <button type="button" className="sb-link tp-letter-more" onClick={() => setWhole((w) => !w)}>
          {whole ? "Show less" : "Show all of it"}
        </button>
      )}
      {e.output && <p className="tp-letter-held">{e.output[0].toUpperCase() + e.output.slice(1)}.</p>}
    </li>
  );
}
