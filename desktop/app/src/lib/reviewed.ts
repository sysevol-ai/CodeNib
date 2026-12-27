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

const SEEN = "codenib.seen:";

/** A file's change as a short key: a new edit to it is unseen again. */
function changeKey(lines: string[]): string {
  let h = 5381;
  for (const c of lines.join("\n")) h = ((h * 33) ^ c.codePointAt(0)!) >>> 0;
  return h.toString(36);
}

/** The files of a change the person marked as seen, by path. */
export function seenFiles(task: string): Record<string, string> {
  try {
    return JSON.parse(localStorage.getItem(SEEN + task.toUpperCase()) ?? "{}") as Record<string, string>;
  } catch {
    return {};
  }
}

export function isSeen(seen: Record<string, string>, path: string, lines: string[]): boolean {
  return seen[path] === changeKey(lines);
}

export function markSeen(task: string, path: string, lines: string[], yes: boolean): Record<string, string> {
  const seen = { ...seenFiles(task) };
  if (yes) seen[path] = changeKey(lines);
  else delete seen[path];
  try {
    localStorage.setItem(SEEN + task.toUpperCase(), JSON.stringify(seen));
  } catch {
    // It holds until the review closes.
  }
  return seen;
}
