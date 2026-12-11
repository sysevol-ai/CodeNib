import { ChevronRight, Sparkles } from "lucide-react";
import type { ReactNode } from "react";
import { Button } from "@/components/ui/button";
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

export type Mode = "page" | "files";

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
