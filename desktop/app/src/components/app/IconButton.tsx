import type { ReactNode } from "react";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

/** A small tool: an icon, named when the pointer rests on it. */
export function IconButton({
  label,
  keys,
  on,
  className,
  disabled,
  onClick,
  children,
}: {
  label: string;
  /** Its shortcut, as "⌘J". */
  keys?: string;
  /** Pressed or not, for one that switches something. */
  on?: boolean;
  className?: string;
  disabled?: boolean;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button
          type="button"
          className={cn("icon-tool", on && "is-on", className)}
          aria-label={label}
          aria-pressed={on}
          disabled={disabled}
          onClick={onClick}
        >
          {children}
        </button>
      </TooltipTrigger>
      <TooltipContent side="bottom" sideOffset={4}>
        {label}
        {keys && <span className="icon-tool-keys">{keys}</span>}
      </TooltipContent>
    </Tooltip>
  );
}
