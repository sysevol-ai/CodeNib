import { LoaderCircle } from "lucide-react";
import { useEffect } from "react";
import { someThread, useNewThreads } from "@/lib/newThreads";
import { useStore } from "@/lib/store";
import { NewTaskForm } from "./NewTask";
import { Opening, Welcome } from "./Screens";
import { Toolbar } from "./Toolbar";

/** A repository before anything in it is chosen: an empty page to write the
 *  task on, with where and how it runs in the bar below. Its tasks, docs and
 *  files are in the sidebar; work starts from what should happen. */
export function StartScreen({ repo }: { repo: string }) {
  const { repos, data, open } = useStore();
  const entry = repos.find((r) => r.path === repo);
  const d = data[repo];
  const needsStart = entry?.status === "stopped";
  const { on } = useNewThreads(repo);
  useEffect(() => someThread(repo), [repo, on]);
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
  // Nothing of it was ever read: the first index takes a while and says so; a
  // later open takes seconds, and the mark in the sidebar is enough.
  const firstTime = opening && !d?.tree;
  return (
    <>
      <Toolbar parts={[entry.name]} />
      <div className="start">
        <div
          className="start-in"
          onClick={(e) => {
            // The empty page is all the line's own.
            if (e.target === e.currentTarget) window.dispatchEvent(new Event("codenib:focus-box"));
          }}
        >
          <h1 className="sr-only">New thread in {entry.name}</h1>
          {on && <NewTaskForm key={on} repo={repo} thread={on} />}
          {firstTime && (
            <div className="start-opening late-in" role="status">
              <p>
                <LoaderCircle className="status-spin" />
                Reading the project for the first time, which can take a few minutes. A task sent now starts once it is
                done.
              </p>
            </div>
          )}
        </div>
      </div>
    </>
  );
}
