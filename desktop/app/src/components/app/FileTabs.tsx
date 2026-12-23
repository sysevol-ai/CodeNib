import { Columns2, X } from "lucide-react";
import { useEffect, useRef } from "react";
import { ContextMenu, ContextMenuContent, ContextMenuItem, ContextMenuTrigger } from "@/components/ui/context-menu";
import { closeFile, closeOthers, fileOpened, placeOf, showBeside, useOpenFiles } from "@/lib/openFiles";
import { useAgent } from "@/lib/agent";
import type { DocRef } from "@/lib/model";
import { useStore, type View } from "@/lib/store";
import { cn } from "@/lib/utils";
import { FileScreen } from "./FileView";
import { IconButton } from "./IconButton";

/** A document that is no file of the project (a GitHub Wiki page) has a tab
 *  by its id. */
const PAGE = "page:";
export const tabOf = (doc: DocRef) => (doc.source === "github_wiki" ? PAGE + doc.id : doc.path);
const docOfTab = (tab: string, docs: DocRef[]) => (tab.startsWith(PAGE) ? docs.find((d) => PAGE + d.id === tab) : undefined);
/** What a tab opens: a document as it reads, any other file in the editor. */
function viewOf(repo: string, tab: string, docs: DocRef[], checkout?: string): View {
  const doc = docs.find((d) => tabOf(d) === tab);
  return doc ? { kind: "page", repo, page: doc.id, checkout } : { kind: "files", repo, page: "", file: tab, checkout };
}

const nameOf = (file: string) => file.split("/").pop() ?? file;

/** A tab for each open file, and the file that stands beside the one in view.
 *  ⌃Tab goes to the next. Closing the last leads back to the task the files
 *  were read beside, or to the project. */
export function FileTabs({ repo, file, checkout }: { repo: string; file: string; checkout?: string }) {
  const { go, data } = useStore();
  const agent = useAgent();
  const talk = agent.open ? agent.talks[repo] : undefined;
  const place = placeOf(repo, checkout);
  const { tabs: kept, beside } = useOpenFiles(place);
  // The file in view has its tab from the first frame.
  const tabs = kept.includes(file) ? kept : [...kept, file];
  /** The file in view before this one, in this place. */
  const before = useRef({ place, file: "" });
  const row = useRef<HTMLDivElement>(null);
  useEffect(() => {
    fileOpened(place, file, before.current.place === place ? before.current.file : undefined);
    return () => void (before.current = { place, file });
  }, [place, file]);
  useEffect(() => {
    row.current?.querySelector(".is-on")?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [place, file, tabs.length]);
  const docs = data[repo]?.tree?.docs ?? [];
  const show = (t: string) => go(viewOf(repo, t, docs, checkout));
  const close = (t: string) => {
    const next = closeFile(place, t);
    if (next) return t === file ? show(next) : undefined;
    go(talk ? { kind: "task", repo, task: talk } : { kind: "start", repo });
  };
  useEffect(() => {
    if (tabs.length < 2) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Tab" || !e.ctrlKey || e.metaKey || e.altKey) return;
      e.preventDefault();
      const at = tabs.indexOf(file);
      show(tabs[(Math.max(at, 0) + (e.shiftKey ? -1 : 1) + tabs.length) % tabs.length]);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tabs, place, file]);
  // Two files of one name say which folder each is in.
  const label = (t: string) => {
    const name = docOfTab(t, docs)?.title ?? nameOf(t);
    const twin = tabs.some((o) => o !== t && nameOf(o) === name);
    return twin ? t.split("/").slice(-2).join("/") : name;
  };
  const last = before.current.place === place ? before.current.file : "";
  const other = last !== file && tabs.includes(last) ? last : tabs.find((t) => t !== file);
  return (
    <div className="file-tabs">
      <div className="file-tabs-row" role="tablist" aria-label="Open files" ref={row}>
        {tabs.map((t) => {
          const on = t === file;
          return (
            <ContextMenu key={t}>
              <ContextMenuTrigger asChild>
                <div className={cn("file-tab", on && "is-on")} onAuxClick={(e) => e.button === 1 && close(t)}>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={on}
                    className="file-tab-name"
                    title={`${t}\n⌥-click to show it beside`}
                    onClick={(e) => (e.altKey && !on && !t.startsWith(PAGE) ? showBeside(place, t) : show(t))}
                  >
                    {label(t)}
                  </button>
                  <button type="button" className="file-tab-x" aria-label={`Close ${t}`} onClick={() => close(t)}>
                    <X />
                  </button>
                </div>
              </ContextMenuTrigger>
              <ContextMenuContent>
                {!on && !t.startsWith(PAGE) && <ContextMenuItem onSelect={() => showBeside(place, t)}>Show beside</ContextMenuItem>}
                <ContextMenuItem onSelect={() => close(t)}>Close</ContextMenuItem>
                <ContextMenuItem
                  disabled={tabs.length < 2}
                  onSelect={() => {
                    closeOthers(place, t);
                    if (!on) show(t);
                  }}
                >
                  Close the others
                </ContextMenuItem>
              </ContextMenuContent>
            </ContextMenu>
          );
        })}
      </div>
      {tabs.length > 1 && <IconButton
        label={beside ? "One file at a time" : "Two files side by side"}
        on={!!beside}
        onClick={() => showBeside(place, beside ? null : (other ?? null))}
      >
        <Columns2 />
      </IconButton>}
    </div>
  );
}

/** The file beside the one in view: an editor of its own. */
export function BesideFile({ repo, file, checkout }: { repo: string; file: string; checkout?: string }) {
  const { go, data } = useStore();
  const place = placeOf(repo, checkout);
  const { beside } = useOpenFiles(place);
  if (!beside || beside === file) return null;
  return (
    <section className="file-beside" aria-label={`${beside}, beside`}>
      <header className="file-beside-head">
        <button
          type="button"
          className="file-beside-name mono"
          title={`${beside}\nClick to swap the two`}
          onClick={() => {
            showBeside(place, file);
            go(viewOf(repo, beside, data[repo]?.tree?.docs ?? [], checkout));
          }}
        >
          {nameOf(beside)}
        </button>
        <IconButton label="Close this side" onClick={() => showBeside(place, null)}>
          <X />
        </IconButton>
      </header>
      <FileScreen repo={repo} file={beside} checkout={checkout} tools={null} trail={null} aside />
    </section>
  );
}
