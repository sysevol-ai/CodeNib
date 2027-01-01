import { Check, CircleDashed, LoaderCircle, X } from "lucide-react";
import type { Need } from "@/lib/model";

const LABEL: Record<Need, string> = {
  needs: "Needs you",
  working: "Working",
  done: "Done",
  failed: "Failed",
};

/** The only blue dot in a list is a task that needs you. *still* is for one of a
 *  project that is not open: nothing works there now. */
export function StatusMark({ status, still }: { status: Need; still?: boolean }) {
  return (
    <span className={`status-mark is-${status}`} role="img" aria-label={still && status === "working" ? "At work when last seen" : LABEL[status]}>
      {status === "needs" && <span className="status-dot" />}
      {status === "working" && (still ? <CircleDashed /> : <LoaderCircle className="status-spin" />)}
      {status === "done" && <Check />}
      {status === "failed" && <X />}
    </span>
  );
}
