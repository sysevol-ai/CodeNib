import { Maximize2, Minimize2, PanelLeft, PanelRight } from "lucide-react";
import type { Ref } from "react";
import { closeAgent, showAgent, useAgent } from "@/lib/agent";
import { toggleFocus, toggleSidebar, useSidebarShown } from "@/lib/panes";
import { useStore } from "@/lib/store";
import { cn } from "@/lib/utils";
import { IconButton } from "./IconButton";

/** Where the view is. With *onPick*, each part is a button, as an editor's
 *  path bar is: the caller says what choosing one opens. */
export function Crumbs({ parts, onPick }: { parts: string[]; onPick?: (index: number) => void }) {
  return (
    <nav className="crumbs" aria-label="Where you are">
      {parts.map((p, i) => (
        <span key={`${i}-${p}`} className="crumb">
          {i > 0 && (
            <span className="crumb-sep" aria-hidden="true">
              ›
            </span>
          )}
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
  onCrumb,
  path,
  onPath,
  tools,
  trail,
}: {
  parts: string[];
  onCrumb?: (index: number) => void;
  /** A file's path, shown whole in place of *parts*: the path and the symbol
   *  after it are one button, as an editor's are. */
  path?: string;
  onPath?: () => void;
  /** Where the view puts its own small tools, and what follows the path. */
  tools?: Ref<HTMLSpanElement>;
  trail?: Ref<HTMLSpanElement>;
}) {
  const { view } = useStore();
  const { open } = useAgent();
  const sidebar = useSidebarShown();
  // A task is itself a conversation with the agent.
  const agent = "repo" in view && view.kind !== "task";
  const focused = !sidebar && (!agent || !open);
  return (
    <header className="toolbar" data-tauri-drag-region>
      <IconButton
        label={sidebar ? "Hide the sidebar" : "Show the sidebar"}
        keys={"⌘\\"}
        className="pane-toggle"
        on={sidebar}
        onClick={toggleSidebar}
      >
        <PanelLeft />
      </IconButton>
      <div className="toolbar-path">
        {path ? (
          <button type="button" className="crumb-pick path-whole" title={path} onClick={onPath}>
            <span>{path}</span>
            <span ref={trail} className="crumb-trail" />
          </button>
        ) : (
          <Crumbs parts={parts} onPick={onCrumb} />
        )}
      </div>
      <div className="toolbar-tools">
        {tools && <span ref={tools} className="toolbar-own" />}
        <IconButton
          label={focused ? "Leave focus mode" : "Focus mode: hide both panes"}
          keys={"⇧⌘\\"}
          className="pane-toggle"
          on={focused}
          onClick={toggleFocus}
        >
          {focused ? <Minimize2 /> : <Maximize2 />}
        </IconButton>
        {agent && (
          <IconButton
            label={open ? "Hide the tasks" : "Show the tasks"}
            keys={"⌥⌘\\"}
            className="pane-toggle"
            on={open}
            onClick={() => (open ? closeAgent() : showAgent())}
          >
            <PanelRight />
          </IconButton>
        )}
      </div>
    </header>
  );
}
