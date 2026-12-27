import { ArrowDownToLine, LoaderCircle, RotateCw } from "lucide-react";
import { useState } from "react";
import { takeUpdate, useUpdate } from "@/lib/update";

/** A newer version of the app: one line, there only while there is one. */
export function UpdateRow({ working }: { working: number }) {
  const update = useUpdate();
  const [warned, setWarned] = useState(false);
  if (!update) return null;
  const { stage, version } = update;
  // Restarting ends what agents are doing, so it is said first.
  const warn = stage === "ready" && working > 0 && !warned;
  const says =
    stage === "loading"
      ? `Downloading ${version}…`
      : stage === "found"
        ? `Update to ${version}`
        : warned && working
          ? `Stop ${working === 1 ? "the task" : `${working} tasks`} and restart`
          : "Restart to update";
  return (
    <button
      type="button"
      className="sb-update"
      disabled={stage === "loading"}
      onBlur={() => setWarned(false)}
      onClick={() => (warn ? setWarned(true) : void takeUpdate())}
      title={stage === "found" ? (update.installs ? "Download it; CodeNib goes on meanwhile" : "Open its page to download it") : undefined}
    >
      {stage === "loading" ? <LoaderCircle className="is-turning" aria-hidden="true" /> : stage === "ready" ? <RotateCw aria-hidden="true" /> : <ArrowDownToLine aria-hidden="true" />}
      {says}
    </button>
  );
}
