import { ChevronDown } from "lucide-react";
import { useLayoutEffect, useState, type RefObject } from "react";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { cn } from "@/lib/utils";

export interface Turn {
  turn: number;
  text: string;
  /** What came of it: "Edited 2 files, ran 3 commands". */
  did: string;
}

/** Tells the head where the conversation has scrolled to. */
export type TellHead = { current: () => void };

/** As a book repeats its chapter over each page: while an answer runs past the
 *  top of the view, the question it answers stays there in one line. It leads
 *  back to it, and opens the list of all of them with what came of each. */
export function RunningHead({ list, tell, turns, onGo }: { list: RefObject<HTMLOListElement | null>; tell: TellHead; turns: Turn[]; onGo: (turn: number) => void }) {
  const [at, setAt] = useState<number | null>(null);
  const [place, setPlace] = useState({ top: 0, left: 0, width: 0 });
  useLayoutEffect(() => {
    tell.current = () => {
      const el = list.current;
      if (!el) return;
      const edge = el.getBoundingClientRect().top;
      let past: number | null = null;
      for (const step of el.querySelectorAll<HTMLElement>(":scope > [data-turn]")) {
        const { top, bottom } = step.getBoundingClientRect();
        // One that comes up under the head takes its place.
        if (top < edge + 36 && bottom > edge) past = null;
        else if (bottom <= edge) past = Number(step.dataset.turn);
        else break;
      }
      setAt(past);
      const { offsetTop: y, offsetLeft: left, clientWidth: width } = el;
      setPlace((was) => (was.top === y && was.left === left && was.width === width ? was : { top: y, left, width }));
    };
    tell.current();
    const watch = new ResizeObserver(() => tell.current());
    if (list.current) watch.observe(list.current);
    return () => watch.disconnect();
  }, [list, tell, turns]);
  const n = turns.findIndex((t) => t.turn === at);
  if (at === null || n < 0) return null;
  return (
    <div className="tp-head" style={place}>
      <button type="button" className="tp-head-words" title="Back to this message · ⇧⌘↑" onClick={() => onGo(at)}>
        {turns[n].text}
      </button>
      {turns.length > 1 && (
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <button type="button" className="tp-head-all" aria-label="All your messages in this thread">
              {n + 1} of {turns.length} <ChevronDown aria-hidden="true" />
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="tp-head-menu">
            {turns.map((t) => (
              <DropdownMenuItem key={t.turn} className={cn("tp-head-row", t.turn === at && "is-on")} onSelect={() => onGo(t.turn)}>
                <span>{t.text}</span>
                <small>{t.did}</small>
              </DropdownMenuItem>
            ))}
          </DropdownMenuContent>
        </DropdownMenu>
      )}
    </div>
  );
}
