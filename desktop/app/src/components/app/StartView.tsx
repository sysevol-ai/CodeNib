import { LoaderCircle } from "lucide-react";
import { useEffect } from "react";
import { useStore } from "@/lib/store";
import { NewTaskForm } from "./NewTask";
import { Opening, Welcome } from "./Screens";
import { Toolbar } from "./Toolbar";

/** A repository before anything in it is chosen: an empty page to write the
 *  task on, with where and how it runs in the bar below. Its tasks, docs and
 *  files are in the sidebar; work starts from what should happen. */
export function StartScreen({ repo }: { repo: string }) {
  const { repos, data, lines, open } = useStore();
  const entry = repos.find((r) => r.path === repo);
  const d = data[repo];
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
  const said = (lines[repo] ?? []).slice(-6);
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
        </div>
      </div>
    </>
  );
}
