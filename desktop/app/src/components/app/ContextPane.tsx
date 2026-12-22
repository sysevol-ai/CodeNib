import { useEffect } from "react";
import type { RepoView } from "@/lib/backend";
import { leaveContext } from "@/lib/panes";
import { useStore } from "@/lib/store";
import { onTreeKey } from "@/lib/treeKeys";
import { CheckoutList } from "./Checkouts";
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
export function ContextPane({ repo, over }: { repo: string; over: boolean }) {
  const { repos, view } = useStore();
  const entry = repos.find((r) => r.path === repo);
  // Over the page, it steps aside once something is chosen from it.
  const at = JSON.stringify(view);
  useEffect(() => leaveContext, [at]);
  if (!entry) return null;
  return (
    <aside
      className="context-pane tv-side"
      aria-label="Docs and files"
      data-over={over ? "yes" : undefined}
      data-view={view.kind}
    >
      <section className="tv-files tv-tree">
        <h3>Docs and files</h3>
        <RepoContents repo={entry} />
      </section>
    </aside>
  );
}
