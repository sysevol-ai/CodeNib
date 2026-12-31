// Runs the kernel a change edited beside what it was before it, on this machine:
// the source says which lines go to memory, and only this says whether it
// matters. What it finds stands with the versions its agent measured.

import { firstLine } from "./TalkContents";
import { Gauge, LoaderCircle } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { message } from "@/lib/backend";
import { useLookup } from "@/lib/lookup";
import { useStore } from "@/lib/store";

/** The kernel of a change that can be measured without its agent, if any. */
export const useMeasured = (repo: string, base: string | null, of: string | null | undefined) =>
  useLookup<{ kernel?: string; on?: string }>(repo, base && `${base}/measure`, of);

/** Those being measured, for a view of the change that was left and opened again. */
const going = new Map<string, Promise<void>>();

export function Measure({ kernel, on, repo, base, title }: { kernel?: string; on?: string; repo: string; base: string; title: string }) {
  const { call, refreshNotes } = useStore();
  const key = `${repo} ${base}`;
  const [, setSeen] = useState({});
  if (!kernel) return null;
  const start = () => {
    const run = call(repo, "POST", `${base}/measure`, { title: firstLine(title).slice(0, 200) })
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
    <button type="button" className="tp-measure" disabled={going.has(key)} onClick={start} title="Checks its answer, then takes turns with the code before the change">
      {going.has(key) ? <LoaderCircle className="status-spin" aria-hidden="true" /> : <Gauge aria-hidden="true" />}
      <span>
        {going.has(key) ? "Measuring" : "Measure"} <code>{kernel}</code> on the {on}
      </span>
    </button>
  );
}
