import { ChevronDown, Globe, History, Maximize2, MessageSquare, Minimize2, PanelLeft, PanelRight, X } from "lucide-react";
import type { Ref } from "react";
import { showAgent, useAgent } from "@/lib/agent";
import { toggleContext, toggleFocus, toggleSidebar, useContextShown, useSidebarShown } from "@/lib/panes";
import { changedPaths } from "@/lib/model";
import { repoPath, useStore } from "@/lib/store";
import { toChanges } from "@/lib/taskFiles";
import { placeOf, WEB } from "@/lib/openFiles";
import { useWebAddress } from "@/lib/webPage";
import { checkoutOf } from "@/lib/places";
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

/** Shows or hides the sidebar; it sits at the start of whatever comes first. */
export function SidebarToggle() {
  const sidebar = useSidebarShown();
  return (
    <IconButton
      label={sidebar ? "Hide the sidebar" : "Show the sidebar"}
      keys={"⌘\\"}
      className="pane-toggle"
      on={sidebar}
      onClick={toggleSidebar}
    >
      <PanelLeft />
    </IconButton>
  );
}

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
  const { view, go, goBack, data, repos } = useStore();
  const { open, talks } = useAgent();
  const sidebar = useSidebarShown();
  // A task's own screen, and the one that starts a task, are the conversation.
  const agent = "repo" in view && view.kind !== "task" && view.kind !== "start" && view.kind !== "replay";
  // What is shown was opened beside this task: closing it goes back to it.
  const repo = "repo" in view ? view.repo : "";
  // The review has no task beside it.
  const pane = agent && open && view.kind !== "review";
  const beside = agent && open ? talks[repo] : undefined;
  // A file the task changed can be seen as its changes instead.
  const changed =
    beside && view.kind === "files" && changedPaths(data[repo]?.notes?.tasks?.find((t) => t.id === beside)).includes(view.file ?? "");
  // The app's own project has no docs, files or history to show.
  const own = !!repos.find((r) => r.path === repo)?.home;
  const hasContext = !own && ["start", "page", "files", "task", "review"].includes(view.kind);
  const context = useContextShown();
  // A task's page is served from its own worktree.
  const its = view.kind === "task" ? data[repo]?.notes?.tasks?.find((t) => t.id === view.task)?.worktree : undefined;
  const webFrom = its ? checkoutOf(repo, its) : undefined;
  // Its page is a tool of the title bar only once one is open; ⌘K opens it.
  const web = useWebAddress(placeOf(repo, webFrom));
  const focused = !sidebar && (!agent || !open) && !(hasContext && context);
  return (
    <header className="toolbar" data-tauri-drag-region="deep">
      {/* With the task beside this, its head comes first and holds both. */}
      {!pane && <SidebarToggle />}
      {agent && !open && view.kind !== "review" && (
        <IconButton label="Show the task beside this" keys={"⌥⌘\\"} className="pane-toggle" onClick={showAgent}>
          <MessageSquare />
        </IconButton>
      )}
      <div className="toolbar-path">
        {path ? (
          <button type="button" className="crumb-pick path-whole" title={path} onClick={onPath}>
            {/* Beside a conversation there is room for its name. */}
            <span>{beside ? path.split("/").pop() : path}</span>
            <span ref={trail} className="crumb-trail" />
            <ChevronDown className="crumb-more" aria-hidden="true" />
          </button>
        ) : (
          <Crumbs parts={parts} onPick={onCrumb} />
        )}
      </div>
      <div className="toolbar-tools">
        {changed && beside && view.kind === "files" && (
          <div className="seg tv-file-mode" role="radiogroup" aria-label="Show">
            <button
              type="button"
              role="radio"
              aria-checked={false}
              className="seg-option"
              onClick={() => {
                toChanges(beside, view.file!);
                go({ kind: "task", repo, task: beside });
              }}
              title="What the change did to this file"
            >
              Changes
            </button>
            <button type="button" role="radio" aria-checked className="seg-option is-on" title="The whole file, to read and edit">
              File
            </button>
          </div>
        )}
        {tools && <span ref={tools} className="toolbar-own" />}
        {!own && repoPath(data[repo], "") && (
          <IconButton
            label={view.kind === "replay" ? "Leave the time machine" : view.kind === "files" && view.file ? "Time machine: how this file came to be" : "Time machine: how the project came to be"}
            keys={"⇧⌘H"}
            className="pane-toggle"
            on={view.kind === "replay"}
            onClick={() => {
              if (view.kind !== "replay") go({ kind: "replay", repo, ...(view.kind === "files" && view.file && view.file !== WEB ? { file: view.file } : {}) });
              else if (!goBack()) go({ kind: "start", repo });
            }}
          >
            <History />
          </IconButton>
        )}
        <IconButton
          label={focused ? "Leave focus mode" : "Focus mode: hide the panes"}
          keys={"⇧⌘\\"}
          className="pane-toggle is-focus"
          on={focused}
          onClick={toggleFocus}
        >
          {focused ? <Minimize2 /> : <Maximize2 />}
        </IconButton>
        {web && view.kind === "task" && (
          <IconButton
            label="The project's web page"
            className="pane-toggle"
            onClick={() => go({ kind: "files", repo, page: "", file: WEB, checkout: webFrom })}
          >
            <Globe />
          </IconButton>
        )}
        {hasContext && (
          <IconButton
            label={context ? "Hide the docs and files" : "Show the docs and files"}
            keys={"⌥⌘B"}
            className="pane-toggle"
            on={context}
            onClick={toggleContext}
          >
            <PanelRight />
          </IconButton>
        )}
        {beside && (
          <IconButton label="Close this, back to the task" onClick={() => go({ kind: "task", repo, task: beside })}>
            <X />
          </IconButton>
        )}
      </div>
    </header>
  );
}
