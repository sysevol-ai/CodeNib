import { BookOpen, ChevronRight, Network, Sparkles } from "lucide-react";
import type { ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

/** Where the view is. With *onPick*, each part is a button, as an editor's
 *  path bar is: the caller says what choosing one opens. */
export function Crumbs({ parts, onPick }: { parts: string[]; onPick?: (index: number) => void }) {
  return (
    <nav className="crumbs" aria-label="Where you are">
      {parts.map((p, i) => (
        <span key={`${i}-${p}`} className="crumb">
          {i > 0 && <ChevronRight className="crumb-sep" aria-hidden="true" />}
          {onPick ? (
            <button
              type="button"
              className={cn("crumb-pick", i === parts.length - 1 && "crumb-here")}
              onClick={() => onPick(i)}
            >
              {p}
            </button>
          ) : (
            <span className={i === parts.length - 1 ? "crumb-here" : undefined}>{p}</span>
          )}
        </span>
      ))}
    </nav>
  );
}

export type Mode = "page" | "map" | "files";

export const MODES: { key: Mode; label: string; icon: ReactNode; tip: string }[] = [
  { key: "map", label: "Architecture", icon: <Network />, tip: "The parts of this code and how they work together" },
  { key: "page", label: "Wiki", icon: <BookOpen />, tip: "Read the page" },
];

/** The page's ways of looking at the same code, as one switcher. */
export function ModeSwitch({ mode, modes, go }: { mode: Mode; modes: Mode[]; go: (m: Mode) => void }) {
  return (
    <div className="modes" role="tablist" aria-label="View this page as">
      {MODES.filter((m) => modes.includes(m.key)).map((m) => (
        <Tooltip key={m.key}>
          <TooltipTrigger asChild>
            <button
              type="button"
              role="tab"
              aria-selected={mode === m.key}
              className={cn("mode", mode === m.key && "is-on")}
              onClick={() => go(m.key)}
            >
              {m.icon}
              {m.label}
            </button>
          </TooltipTrigger>
          <TooltipContent side="bottom">{m.tip}</TooltipContent>
        </Tooltip>
      ))}
    </div>
  );
}

export function Toolbar({
  parts,
  children,
  onAsk,
  onCrumb,
}: {
  parts: string[];
  children?: ReactNode;
  onAsk?: () => void;
  onCrumb?: (index: number) => void;
}) {
  return (
    <header className="toolbar" data-tauri-drag-region>
      <Crumbs parts={parts} onPick={onCrumb} />
      <div className="toolbar-tools">
        {children}
        {onAsk && (
          <Button variant="outline" size="sm" onClick={onAsk}>
            <Sparkles />
            Ask
          </Button>
        )}
      </div>
    </header>
  );
}
