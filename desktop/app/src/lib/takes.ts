import { beyondLimits, notVerified, whatFailed } from "./failed.ts";
import { hasEnded, isAnswer, type Annotation, type Task } from "./model.ts";

/** How one of several versions of a card came out. Only `passed` and `failed`
 *  are judged; `unsure` is a change nothing was run on, which the person has
 *  to look at. */
export type Outcome = "working" | "passed" | "failed" | "unsure" | "answer" | "error" | "away";

export function outcomeOf(task: Task, annotations: Annotation[]): Outcome {
  if (task.status === "rejected") return "away";
  if (!hasEnded(task)) return "working";
  if (task.status === "failed") return "error";
  if (isAnswer(task, annotations)) return "answer";
  if (beyondLimits(task) || whatFailed(task)) return "failed";
  // Stopped part way: what an earlier turn passed says nothing of it now.
  if (task.error) return "error";
  return notVerified(task) ? "unsure" : "passed";
}

/** Worth comparing: the others are folded away, and say why when opened. */
export const isShown = (o: Outcome) => o !== "failed" && o !== "error" && o !== "away";

/** How a card's versions stand, in a few words. */
export function tally(versions: Task[], annotations: Annotation[]): string {
  const n = versions.length;
  const ended = versions.filter(hasEnded).length;
  if (ended < n) return `${ended} of ${n} done`;
  const all = versions.map((v) => outcomeOf(v, annotations));
  const count = (o: Outcome) => all.filter((x) => x === o).length;
  if (count("passed")) return `${count("passed")} of ${n} passed`;
  if (count("unsure")) return count("unsure") === n ? "None verified" : `${count("unsure")} of ${n} not verified`;
  if (count("answer")) return count("answer") === n ? `${n} answers` : `${count("answer")} of ${n} answered`;
  return `None of ${n} passed`;
}

/** What the page of a card's versions is called: there is one to pick only
 *  where files were changed. */
export function pageName(versions: Task[], annotations: Annotation[]): string {
  const open = versions.filter((v) => v.status !== "rejected");
  const answers = open.length > 1 && open.every((v) => outcomeOf(v, annotations) === "answer");
  return answers ? `${open.length} answers` : "Pick a version";
}

const TEST = /(^|\/)(tests?|__tests__|specs?|e2e)\/|(^|\/)(test_[^/]*|conftest)\.py$|_test\.(py|go|rb|cc|cpp|exs)$|[.-](test|spec)\.[cm]?[jt]sx?$|(Test|Tests|Spec)\.(java|kt|cs|swift|scala)$/;

/** The tests it changed, by their names: a check can pass because of that. */
export function testsChanged(task: Pick<Task, "diff">): string[] {
  return (task.diff?.files ?? []).map((f) => f.path).filter((p) => TEST.test(p));
}

/** What it adds and takes away. */
export function sizeOf(task: Pick<Task, "diff">): { files: number; added: number; deleted: number } {
  const files = task.diff?.files ?? [];
  return {
    files: files.length,
    added: files.reduce((n, f) => n + (f.added ?? 0), 0),
    deleted: files.reduce((n, f) => n + (f.deleted ?? 0), 0),
  };
}

/** How long its agent worked, over all its turns; "" when that is not known. */
export function tookOf(task: Pick<Task, "worked">): string {
  const s = task.worked ?? 0;
  if (!s) return "";
  if (s < 59.5) return `${Math.max(1, Math.round(s))} s`;
  const min = Math.round(s / 60);
  return min < 60 ? `${min} min` : `${Math.floor(min / 60)} h ${min % 60} min`;
}

/** Each takes no question to the person: in any other mode every version
 *  would stop to ask them the same things. */
export const worksAlone = (mode: string) => ["", "auto", "bypassPermissions"].includes(mode);
