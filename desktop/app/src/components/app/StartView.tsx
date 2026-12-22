import { BookOpen, FileSearch, Inbox, LoaderCircle } from "lucide-react";
import { useEffect } from "react";
import { Kbd } from "@/components/ui/kbd";
import { useStore } from "@/lib/store";
import { NewTaskForm } from "./NewTask";
import { Opening, Welcome } from "./Screens";
import { TaskRow, useTasks } from "./TaskList";
import { Toolbar } from "./Toolbar";

/** Tasks shown under the box: the ones to come back to, not a history. */
const OPEN_SHOWN = 6;

/** A repository before anything in it is chosen: a box to start a task, and
 *  the tasks that are working or wait for the person. Its files and docs are
 *  one step away; work starts from what should happen, not from a file. */
export function StartScreen({ repo }: { repo: string }) {
  const { repos, data, lines, open, go, setPalette } = useStore();
  const entry = repos.find((r) => r.path === repo);
  const d = data[repo];
  const tasks = useTasks(repo).filter((t) => t.need === "working" || t.need === "needs");
  const needsStart = entry?.status === "stopped";
  useEffect(() => {
    if (needsStart) open(repo);
  }, [needsStart, open, repo]);
  if (!entry) return <Welcome />;
  if (entry.status === "failed" || (entry.status === "ready" && d?.error && !d.info))
    return (
      <>
        <Toolbar parts={[entry.name]} />
        <Opening repo={{ ...entry, status: "failed", error: entry.error || d?.error || "" }} />
      </>
    );
  const opening = entry.status !== "ready" || !d?.notes;
  // Nothing of it was ever read: the first index takes a while, so its lines
  // show; a later open takes seconds and says so in one.
  const firstTime = opening && !d?.tree;
  const readme = d?.tree?.docs?.find((doc) => doc.path === "README.md") ?? d?.tree?.docs?.[0];
  const said = (lines[repo] ?? []).slice(-6);
  return (
    <>
      <Toolbar parts={[entry.name]} />
      <div className="start">
        <div className="start-in">
          <h1 className="sr-only">New task in {entry.name}</h1>
          <NewTaskForm key={repo} repo={repo} />
          {opening && (
            <div className="start-opening late-in" role="status">
              <p>
                <LoaderCircle className="status-spin" />
                {firstTime
                  ? "Reading the repository for the first time, which can take a few minutes. A task sent now starts once it is done."
                  : "Opening the repository. A task sent now starts once it is done."}
              </p>
              {firstTime && said.length > 0 && (
                <ol className="opening-lines">
                  {said.map((line, i) => (
                    <li key={i}>{line}</li>
                  ))}
                </ol>
              )}
            </div>
          )}
          {tasks.length > 0 && (
            <section className="start-tasks" aria-label="Open tasks">
              <h2>Open tasks</h2>
              <ul>
                {tasks.slice(0, OPEN_SHOWN).map((t) => (
                  <li key={t.id}>
                    <button type="button" className="tlist-row" title={t.title} onClick={() => go({ kind: "task", repo, task: t.id })}>
                      <TaskRow repo={repo} thread={t} />
                    </button>
                  </li>
                ))}
              </ul>
            </section>
          )}
          <nav className="start-links" aria-label="In this repository">
            {readme && (
              <button type="button" className="start-link" onClick={() => go({ kind: "page", repo, page: readme.id })}>
                <BookOpen />
                {readme.path === "README.md" ? "README" : readme.title}
              </button>
            )}
            <button type="button" className="start-link" onClick={() => setPalette({ open: true, mode: "files" })}>
              <FileSearch />
              Find a file <Kbd>⌘P</Kbd>
            </button>
            <button type="button" className="start-link" onClick={() => go({ kind: "inbox" })}>
              <Inbox />
              Inbox <Kbd>⌘I</Kbd>
            </button>
          </nav>
        </div>
      </div>
    </>
  );
}
