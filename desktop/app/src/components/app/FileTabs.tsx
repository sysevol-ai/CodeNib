import { Globe, X } from "lucide-react";
import { type ReactNode, type Ref, useEffect, useRef } from "react";
import { ContextMenu, ContextMenuContent, ContextMenuItem, ContextMenuTrigger } from "@/components/ui/context-menu";
import { closeFile, closeOthers, fileOpened, placeOf, useOpenFiles, WEB } from "@/lib/openFiles";
import { useAgent } from "@/lib/agent";
import { showsSource } from "@/lib/docSource";
import type { DocRef } from "@/lib/model";
import { useStore, type View } from "@/lib/store";
import { cn } from "@/lib/utils";

/** A document that is no file of the project (a GitHub Wiki page) has a tab
 *  by its id. */
const PAGE = "page:";
export const tabOf = (doc: DocRef) => (doc.source === "github_wiki" ? PAGE + doc.id : doc.path);
const docOfTab = (tab: string, docs: DocRef[]) => (tab.startsWith(PAGE) ? docs.find((d) => PAGE + d.id === tab) : undefined);
/** What a tab opens: a document as it reads, any other file in the editor. */
function viewOf(repo: string, tab: string, docs: DocRef[], checkout?: string): View {
  const doc = docs.find((d) => tabOf(d) === tab);
  return doc && !showsSource(placeOf(repo, checkout), tab) ? { kind: "page", repo, page: doc.id, checkout } : { kind: "files", repo, page: "", file: tab, checkout };
}

const nameOf = (file: string) => file.split("/").pop() ?? file;

/** A tab for each open file.
 *  ⌃Tab goes to the next. Closing the last leads back to the task the files
 *  were read beside, or to the project. */
export function FileTabs({ repo, file, checkout, tools, children }: {
  repo: string;
  file: string;
  checkout?: string;
  /** Where the file in view puts its own small tools: in the editor they act
   *  on, not in the window's title bar. */
  tools?: Ref<HTMLSpanElement>;
  children?: ReactNode;
}) {
  const { go, data } = useStore();
  const agent = useAgent();
  const talk = agent.open ? agent.talks[repo] : undefined;
  const place = placeOf(repo, checkout);
  const kept = useOpenFiles(place);
  // The file in view has its tab from the first frame.
  const tabs = kept.includes(file) ? kept : [...kept, file];
  /** The file in view before this one, in this place. */
  const before = useRef({ place, file: "" });
  const row = useRef<HTMLDivElement>(null);
  useEffect(() => {
    fileOpened(place, file, before.current.place === place ? before.current.file : undefined);
    return () => void (before.current = { place, file });
  }, [place, file]);
  // The open file's tab is in sight, and stays so when the strip gets narrower:
  // the panel beside the file takes its room a moment after the file is there.
  useEffect(() => {
    const strip = row.current;
    if (!strip) return;
    // Where there are more, the strip fades: a name is not cut at a letter.
    const edges = () => {
      const [left, right] = [strip.scrollLeft > 1, strip.scrollLeft + strip.clientWidth < strip.scrollWidth - 1];
      strip.dataset.more = left && right ? "both" : left ? "left" : right ? "right" : "no";
    };
    const show = () => {
      strip.querySelector(".is-on")?.scrollIntoView({ block: "nearest", inline: "nearest" });
      edges();
    };
    show();
    const sizes = new ResizeObserver(show);
    sizes.observe(strip);
    strip.addEventListener("scroll", edges, { passive: true });
    return () => {
      sizes.disconnect();
      strip.removeEventListener("scroll", edges);
    };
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
    if (t === WEB) return "Web page";
    const name = docOfTab(t, docs)?.title ?? nameOf(t);
    const twin = tabs.some((o) => o !== t && nameOf(o) === name);
    return twin ? t.split("/").slice(-2).join("/") : name;
  };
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
                    title={t === WEB ? "Web page" : t}
                    onClick={() => show(t)}
                  >
                    {t === WEB && <Globe aria-hidden="true" />}
                    {label(t)}
                  </button>
                  <button type="button" className="file-tab-x" aria-label={`Close ${t}`} onClick={() => close(t)}>
                    <X />
                  </button>
                </div>
              </ContextMenuTrigger>
              <ContextMenuContent>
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
      {tools && <span ref={tools} className="file-tools" />}
      {children}
    </div>
  );
}
