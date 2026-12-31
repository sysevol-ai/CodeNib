import { LoaderCircle } from "lucide-react";
import { useEffect } from "react";
import { comingProject, someThread, useNewThreads } from "@/lib/newThreads";
import { useStore } from "@/lib/store";
import { NewTaskForm } from "./NewTask";
import { Opening, Welcome } from "./Screens";
import { StartBelow } from "./StartBelow";
import { Toolbar } from "./Toolbar";

/** A repository before anything in it is chosen: a page to write the task
 *  on, with where it runs under the words and how in the bar below, and under
 *  the box what is waiting for the person and where its kernels are held up. */
export function StartScreen({ repo }: { repo: string }) {
  const { repos, data, open } = useStore();
  const entry = repos.find((r) => r.path === repo);
  const d = data[repo];
  const needsStart = entry?.status === "stopped";
  const { list, on } = useNewThreads(repo);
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
  // Nothing of it was ever read: what is sent waits for its first open, a few
  // seconds; a later open is quicker, and the mark in the sidebar is enough.
  // Once something is sent, its own line says that it waits.
  const thread = list.find((t) => t.id === on);
  // It may be about a project that is still to come.
  const name = comingProject(thread?.to) ?? entry.name;
  const firstTime = opening && !d?.tree && !thread?.held && !thread?.to;
  return (
    <>
      <Toolbar parts={[entry.home ? "Ask CodeNib" : name]} />
      <div className="start">
        <div
          className="start-in"
          onClick={(e) => {
            // The empty page is all the line's own.
            if (e.target === e.currentTarget) window.dispatchEvent(new Event("codenib:focus-box"));
          }}
        >
          <h1 className="sr-only">{entry.home ? "Ask CodeNib" : `New thread in ${name}`}</h1>
          {on && <NewTaskForm key={on} repo={repo} thread={on} />}
          {!opening && !entry.home && <StartBelow repo={repo} />}
          {firstTime && (
            <div className="start-opening late-in" role="status">
              <p>
                <LoaderCircle className="status-spin" />
                Opening it for the first time. What you send now starts in a moment.
              </p>
            </div>
          )}
        </div>
      </div>
    </>
  );
}
