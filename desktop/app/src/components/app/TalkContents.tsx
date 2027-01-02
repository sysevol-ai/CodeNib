import { ChevronDown, ChevronRight, ChevronsDownUp, ChevronsUpDown } from "lucide-react";
import { createContext, useContext, useEffect, useMemo, useRef } from "react";
import { goesOn } from "@/hooks/use-box";
import { splitAbout } from "@/lib/agent";
import type { Annotation, TaskEvent } from "@/lib/model";
import { addedName, wordsOnly } from "@/lib/pictures";
import { foldTurns, goToTurn, useTalkPlan } from "@/lib/talkPlan";
import { cn } from "@/lib/utils";
import { IconButton } from "./IconButton";

/** Folds what followed a message, for the mark before its words. */
export const Folding = createContext<{ folded: ReadonlySet<number>; can: (turn: number) => boolean; fold: (turn: number, mark: Element) => void } | null>(null);

export function FoldMark({ turn }: { turn: number }) {
  const folding = useContext(Folding);
  if (!folding?.can(turn)) return null;
  const folded = folding.folded.has(turn);
  const what = folded ? "Show what followed" : "Fold what followed";
  return (
    <button type="button" className="tp-fold" data-folded={folded ? "yes" : undefined} aria-expanded={!folded} aria-label={what} title={what} onClick={(e) => folding.fold(turn, e.currentTarget)}>
      {folded ? <ChevronRight /> : <ChevronDown />}
    </button>
  );
}

export const firstLine = (text: string) => {
  const { about, words } = splitAbout(text.trim());
  const lines = wordsOnly(words).split("\n").filter((l) => l.trim());
  return lines.find((l) => !l.startsWith(">")) ?? lines[0]?.replace(/^>\s*/, "") ?? (about || addedName(text));
};

/** The person's messages, as the contents of a long conversation: a click
 *  goes to one, and all that followed them can be folded away. */
export function TalkContents({ task, first, events }: { task: string; first?: Annotation; events: TaskEvent[] }) {
  const { at, folded } = useTalkPlan(task);
  const turns = useMemo(
    () => [
      { turn: 0, text: firstLine(first?.text ?? ""), whole: first?.text ?? "" },
      ...events.filter((e) => e.kind === "you").map((e) => ({ turn: e.seq, text: firstLine(e.text ?? ""), whole: e.text ?? "" })),
    ],
    [first?.text, events],
  );
  const here = useRef<HTMLLIElement>(null);
  useEffect(() => {
    // Only this list scrolls, never the pane around it. The one before it or
    // after it shows too: where the list goes on, its last row fades.
    const row = here.current;
    const list = row?.parentElement;
    if (!row || !list) return;
    const [before, after] = [row.offsetTop - row.offsetHeight, row.offsetTop + 2 * row.offsetHeight];
    if (before < list.scrollTop) list.scrollTop = before;
    else if (after > list.scrollTop + list.clientHeight) list.scrollTop = after - list.clientHeight;
  }, [at]);
  if (turns.length < 2) return null;
  const all = folded.size > 0;
  return (
    <section className="tv-files tv-contents">
      <h3>
        In this thread
        <IconButton label={all ? "Show every step" : "Fold to messages and answers"} onClick={() => foldTurns(task, all ? [] : turns.map((t) => t.turn))}>
          {all ? <ChevronsUpDown /> : <ChevronsDownUp />}
        </IconButton>
      </h3>
      <ul ref={goesOn}>
        {turns.map((t) => (
          <li key={t.turn} ref={t.turn === at ? here : undefined}>
            <button type="button" className={cn("tv-file", t.turn === at && "is-on")} aria-current={t.turn === at || undefined} title={wordsOnly(t.whole).slice(0, 400)} onClick={() => goToTurn(task, t.turn)}>
              <span className="tv-turn-words">{t.text}</span>
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}
