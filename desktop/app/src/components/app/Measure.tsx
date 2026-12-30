// Runs the kernels a change edited beside what they were before it, on this
// machine's GPU: the source says which lines go to memory, and only this says
// whether it matters. What it finds stands with the versions of the change.

import { Gauge, LoaderCircle } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { message } from "@/lib/backend";
import { useLookup } from "@/lib/lookup";
import { useStore } from "@/lib/store";

/** The kernels of a change this machine can measure: none but on a Mac, and
 *  only where it knows how to feed them. */
export const useMeasured = (repo: string, base: string | null, of: string | null | undefined) =>
  useLookup<{ kernels: string[] }>(repo, base && `${base}/measure`, of)?.kernels ?? [];

/** Those being measured, for a view of the change that was left and opened again. */
const going = new Map<string, Promise<void>>();

export function Measure({ kernels, repo, base, title, again }: { kernels: string[]; repo: string; base: string; title: string; again: boolean }) {
  const { call, refreshNotes } = useStore();
  const key = `${repo} ${base}`;
  const [, setSeen] = useState({});
  if (!kernels.length) return null;
  const names = kernels.join(", ");
  const start = () => {
    const run = call(repo, "POST", `${base}/measure`, { title: title.trim().split("\n")[0]!.slice(0, 200) })
      .catch((e) => void toast.error(message(e)))
      .then(() => refreshNotes(repo))
      .then(() => {
        going.delete(key);
        setSeen({});
      });
    going.set(key, run);
    setSeen({});
  };
  return (
    <button type="button" className="tp-measure" disabled={going.has(key)} onClick={start} title="Runs it beside the code before the change, on pictures from small to large">
      {going.has(key) ? <LoaderCircle className="status-spin" aria-hidden="true" /> : <Gauge aria-hidden="true" />}
      <span>
        {going.has(key) ? "Measuring" : again ? "Measure again:" : "Measure"} <code>{names}</code> on the GPU
      </span>
    </button>
  );
}
