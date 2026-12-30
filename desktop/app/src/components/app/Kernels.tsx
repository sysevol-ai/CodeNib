// The GPU kernels a change is compiled into, at the end of the conversation
// that made it: a function several of them share can gain in one and lose in
// another, so this is what has to be measured before the change is kept.

import { Cpu } from "lucide-react";
import { useEffect, useState } from "react";
import { useStore } from "@/lib/store";

export interface Kernel {
  name: string;
  path: string;
  line: number;
  /** Files, or named kernels of one template, that build it. */
  builds: number;
  /** Nothing in the project starts it. */
  unused: boolean;
  /** The functions between the kernel and the edited one, from the kernel down. */
  by: string[];
  /** The edited function it runs. */
  uses: string;
  at: { path: string; line: number };
}

export interface KernelReach {
  kernels: Kernel[];
  /** False when there may be more than the ones listed. */
  whole: boolean;
}

const plural = (n: number, one: string) => `${n} ${one}${n === 1 ? "" : "s"}`;

/** Looked up once the change is made; a project without kernels has none. */
export function useKernels(repo: string, base: string | null, edits: number): KernelReach | null {
  const { call } = useStore();
  const [reach, setReach] = useState<KernelReach | null>(null);
  useEffect(() => {
    if (!base) return setReach(null);
    let alive = true;
    void call<KernelReach>(repo, "GET", `${base}/kernels`)
      .then((r) => alive && setReach(r))
      .catch(() => alive && setReach(null)); // an older service has none to give
    return () => void (alive = false);
  }, [repo, base, edits, call]);
  return reach;
}

export function Kernels({ reach, onOpen }: { reach: KernelReach | null; onOpen: (path: string, line?: number) => void }) {
  const all = reach?.kernels ?? [];
  // One kernel, edited itself and built once, is what the diff says already.
  if (!all.length || (all.length === 1 && all[0]!.uses === all[0]!.name && all[0]!.builds < 2 && !all[0]!.unused)) return null;
  const live = all.filter((k) => !k.unused);
  const edited = [...new Set(all.map((k) => k.uses))];
  const builds = live.reduce((sum, k) => sum + k.builds, 0);
  return (
    <section className="tp-impact tp-kernels" aria-label="Kernels this change is compiled into">
      <h3>
        {edited.length === 1 ? <code>{edited[0]}</code> : "This change"} runs in {reach!.whole ? "" : "at least "}
        {live.length ? plural(live.length, "kernel") : "no kernel that is started"}
        {builds > live.length ? ` · ${builds} builds` : ""}
      </h3>
      <ul>
        {all.map((k) => (
          <li key={`${k.path}:${k.line}:${k.name}`}>
            <button
              type="button"
              className="tp-impact-row"
              data-unused={k.unused || undefined}
              onClick={() => onOpen(k.at.path, k.at.line)}
              title={k.uses === k.name ? `${k.path}:${k.line}` : [k.name, ...k.by, k.uses].join(" › ")}
            >
              <Cpu aria-hidden="true" />
              <code className="tp-impact-code">{k.name}</code>
              <span className="tp-kernels-builds">{k.unused ? "Nothing starts it" : k.builds > 1 ? `${k.builds} builds` : ""}</span>
              <span className="tp-impact-at mono">
                {k.at.path.split("/").pop()}:{k.at.line}
              </span>
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}
