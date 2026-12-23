import type { RepoView } from "@/lib/backend";
import { useStore } from "@/lib/store";
import { onTreeKey } from "@/lib/treeKeys";
import { cn } from "@/lib/utils";
import { CheckoutList } from "./Checkouts";
import { PaneEdge } from "./PaneEdge";
import { RepoFiles, type Trail } from "./RepoFiles";

/** A repository's checkouts, docs and files. Beside a task its rows carry
 *  marks where the agent has been. */
export function RepoContents({ repo, trail, checkouts = true, onOpenFile }: {
  repo: RepoView;
  trail?: Trail;
  checkouts?: boolean;
  onOpenFile?: (path: string) => void;
}) {
  const { data } = useStore();
  if (!data[repo.path]?.tree) return <p className="tv-quiet late-in">Reading its docs and files…</p>;
  return (
    <div className="cx" onKeyDown={onTreeKey}>
      <ul className="sb-sub">
        {checkouts && repo.status === "ready" && <CheckoutList repo={repo} />}
        <RepoFiles repo={repo} trail={trail} onOpenFile={onOpenFile} />
      </ul>
    </div>
  );
}

/** The right of the window while a file, a page or a new task is in view. A
 *  task has its own, which starts with what it changed. */
export function ContextPane({ repo, task }: { repo: string; task?: string }) {
  const { repos, view, data, go } = useStore();
  const entry = repos.find((r) => r.path === repo);
  if (!entry) return null;
  // Beside a file opened from a task, what the task changed stays at hand.
  const changed = data[repo]?.notes?.tasks?.find((t) => t.id === task)?.diff?.files ?? [];
  const checkout = "checkout" in view ? view.checkout : undefined;
  const file = view.kind === "files" ? view.file : undefined;
  return (
    <>
    <PaneEdge pane="side" />
    <aside
      className="context-pane tv-side"
      aria-label="Docs and files"
      data-view={view.kind}
    >
      {changed.length > 0 && (
        <section className="tv-files">
          <h3>Changed</h3>
          <ul>
            {changed.map(({ path, added, deleted }) => (
              <li key={path}>
                <button
                  type="button"
                  className={cn("tv-file", file === path && "is-on")}
                  onClick={() =>
                    view.kind === "review"
                      ? document.querySelector(`.rv-file[aria-label="${CSS.escape(path)}"]`)?.scrollIntoView({ block: "start" })
                      : go({ kind: "files", repo, page: "", file: path, checkout })
                  }
                  title={view.kind === "review" ? `Show ${path}` : `Open ${path}`}
                >
                  <span className="mono tv-path">{path}</span>
                  <span className="tv-count">
                    <span className="is-add">+{added}</span> <span className="is-del">−{deleted}</span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}
      <section className="tv-files tv-tree">
        <h3>Docs and files</h3>
        <RepoContents repo={entry} checkouts={view.kind !== "review"} />
      </section>
    </aside>
    </>
  );
}
