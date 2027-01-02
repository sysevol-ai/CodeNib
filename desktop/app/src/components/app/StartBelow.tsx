import { useMemo } from "react";
import { ago, idsOf, latelySays, recentThreads } from "@/lib/model";
import { threadView, useStore } from "@/lib/store";
import { isArchived, useMarksVersion } from "@/lib/threadMarks";
import { StatusMark } from "./StatusMark";

/** Threads listed under the box before the rest are left to the sidebar. */
const FEW = 4;

/** Under the box of a project's first page: what is waiting for the person.
 *  Nothing is shown for a project that has none. What was measured of a kernel
 *  is not listed: a reading is shown in the thread that measured it, and the
 *  files of a project's `measurements/` folder are not a source of readings. */
export function StartBelow({ repo }: { repo: string }) {
  const { data, go } = useStore();
  const notes = data[repo]?.notes;
  const marks = useMarksVersion();
  const threads = useMemo(
    () => (notes ? recentThreads(notes).filter((t) => (t.need === "needs" || t.need === "failed") && !isArchived(repo, idsOf(t))) : []),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [notes, repo, marks],
  );
  const lately = notes ? latelySays(notes, Date.now()) : "";
  if (!threads.length && !lately) return null;
  return (
    <div className="start-tasks late-in">
      {lately && (
        <p className="start-lately">
          <span className="start-lately-when">Last 7 days</span>
          {lately}
        </p>
      )}
      {threads.length > 0 && (
        <section aria-label="Waiting for you">
          <h2>Waiting for you</h2>
          <ul>
            {threads.slice(0, FEW).map((t) => (
              <li key={t.id}>
                <button type="button" className="start-row" onClick={() => go(threadView(repo, t, t.id))}>
                  <StatusMark status={t.need} />
                  <span className="start-row-title">{t.title.split("\n")[0]}</span>
                  <span className="start-row-end">{t.need === "failed" ? "Failed" : ago(t.at)}</span>
                </button>
              </li>
            ))}
          </ul>
          {threads.length > FEW && <p className="start-more">and {threads.length - FEW} more in the sidebar</p>}
        </section>
      )}
    </div>
  );
}
