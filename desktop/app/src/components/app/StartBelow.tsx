import { useMemo } from "react";
import { percent, speedOf, partOf, type Kernel } from "@/lib/measuredPath";
import { ago, latelySays, recentThreads } from "@/lib/model";
import { useStore } from "@/lib/store";
import { useDataPaths } from "./DataPathView";
import { StatusMark } from "./StatusMark";

/** Threads listed under the box before the rest are left to the sidebar. */
const FEW = 4;

/** Where each chip stands on a kernel: its newest version and the fullest
 *  part of that version's path. */
function standing(kernel: Kernel) {
  return kernel.chips.map((chip) => {
    const version = chip.versions[chip.versions.length - 1];
    const part = partOf(version, version.tightest)!;
    return { chip: chip.chip, version, part };
  });
}

/** Under the box of a project's first page: what is waiting for the person,
 *  and where its kernels are held up, each a click away. Nothing is shown
 *  for a project that has neither. */
export function StartBelow({ repo }: { repo: string }) {
  const { data, go } = useStore();
  const notes = data[repo]?.notes;
  const threads = useMemo(() => (notes ? recentThreads(notes).filter((t) => t.need === "needs" || t.need === "failed") : []), [notes]);
  const { told } = useDataPaths(repo);
  const kernels = told?.kernels ?? [];
  const latest = told?.pipelines?.[0] ?? told?.pairs?.[0];
  const lately = notes ? latelySays(notes, Date.now()) : "";
  if (!threads.length && !kernels.length && !latest && !lately) return null;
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
                <button type="button" className="start-row" onClick={() => go({ kind: "task", repo, task: t.id })}>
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
      {latest && (
        <section aria-label="System ADE">
          <h2>System ADE</h2>
          <button type="button" className="start-row" onClick={() => go({ kind: "datapath", repo })}>
            <span className="start-row-title">{"program" in latest ? "Persistent megakernel" : latest.candidate.file} · {latest.chip}</span>
            <span className="start-row-end">{"program" in latest ? latest.trials.length + " sizes" : latest.kernels.length + " entries · " + latest.verdict}</span>
          </button>
        </section>
      )}
      {kernels.length > 0 && (
        <section aria-label="Where the kernels are held up">
          <h2>Held up at</h2>
          <ul>
            {kernels.flatMap((kernel) =>
              standing(kernel).map(({ chip, version, part }) => (
                <li key={`${kernel.name}:${chip}`}>
                  <button type="button" className="start-row" onClick={() => go({ kind: "datapath", repo })} title={`${version.name}: ${part.name} is the fullest part of the path`}>
                    <span className="start-row-title">
                      {kernel.name} <span className="start-row-on">on {chip}</span>
                    </span>
                    <span className="start-row-end">
                      <span className="start-row-tight">
                        {part.name} {percent(part.used)}
                      </span>
                      {version.speed ? ` · ${speedOf(version.speed)}` : ""}
                    </span>
                  </button>
                </li>
              )),
            )}
          </ul>
        </section>
      )}
    </div>
  );
}
