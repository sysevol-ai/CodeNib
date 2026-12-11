// Which changes the person has opened the review of, on this Mac.
const REVIEWED = "codenib.reviewed:";

/** Whether the person has opened this change's review. */
export function wasReviewed(task: string): boolean {
  try {
    return localStorage.getItem(REVIEWED + task.toUpperCase()) === "yes";
  } catch {
    return false;
  }
}

export function markReviewed(task: string) {
  try {
    localStorage.setItem(REVIEWED + task.toUpperCase(), "yes");
  } catch {
    // Only the button's emphasis depends on it.
  }
}
