import type { RepoView } from "@/lib/backend";
import { comingAt, useNewThreads } from "@/lib/newThreads";
import { useStore } from "@/lib/store";
import { onTreeKey } from "@/lib/treeKeys";
import { toChanges } from "@/lib/taskFiles";
import { runOf, useSide, useSideScroll } from "@/lib/taskSide";
import { FileRows } from "./ChangedFiles";
import { CheckoutList } from "./Checkouts";
import { TalkContents } from "./TalkContents";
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
  const about = task ? data[repo]?.notes?.tasks?.find((t) => t.id === task) : undefined;
  const side = useSide(view.kind === "review" ? undefined : task, about ? runOf(about) : "");
  const scroll = useSideScroll(repo);
  const unsent = useNewThreads(repo);
  const coming = view.kind === "start" && comingAt(unsent);
  const entry = repos.find((r) => r.path === repo);
  if (!entry) return null;
  // Beside a file opened from a task, what the task changed stays at hand.
  const diff = about?.diff;
  const changed = diff?.files ?? [];
  const others = new Set(diff?.pulled?.paths);
  const own = changed.filter((f) => !others.has(f.path));
  const file = view.kind === "files" ? view.file : undefined;
  // What changed in it, beside the conversation.
  const pick = (path: string) => {
    toChanges(task!, path);
    go({ kind: "task", repo, task: task! });
  };
  return (
    <>
    <PaneEdge pane="side" />
    <aside
      className="context-pane tv-side"
      {...scroll}
      aria-label="Docs and files"
      data-view={view.kind}
    >
      {side && (
        <>
          {side.goal}
          <TalkContents task={task!} first={side.first} events={side.events} />
          {side.parts(pick, file ?? null)}
        </>
      )}
      {!side && own.length > 0 && (
        <section className="tv-files">
          <h3>Changed</h3>
          <FileRows
            files={own}
            shown={file}
            onPick={(path) => {
              if (view.kind === "review")
                return document.querySelector(`.rv-file[aria-label="${CSS.escape(path)}"]`)?.scrollIntoView({ block: "start" });
              pick(path);
            }}
          />
        </section>
      )}
      <section className="tv-files tv-tree">
        <h3>Docs and files</h3>
        {coming ? (
          <p className="tv-quiet">Those of {coming.split("/").pop()} show here once it is in CodeNib.</p>
        ) : (
          <RepoContents repo={entry} checkouts={view.kind !== "review" && !side} />
        )}
      </section>
    </aside>
    </>
  );
}
