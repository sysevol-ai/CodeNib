// A file opened from a task opens in the editor, where its names lead to their
// definitions and uses. What the task changed in it is the other way to see
// it; whichever was chosen last is how the next changed file opens.

/** The changed files left open beside a task, for coming back to it. */
export interface OpenChanges {
  tabs: string[];
  shown: string | null;
}

const left = new Map<string, OpenChanges>();
let asChanges = false;

export const openChanges = (task: string) => left.get(task);

export function keepChanges(task: string, open: OpenChanges) {
  if (open.tabs.length) left.set(task, open);
  else left.delete(task);
}

/** Whether a changed file opens as its changes. */
export const seesChanges = () => asChanges;

/** The task's screen shows this file's changes when it is next opened. */
export function toChanges(task: string, path: string) {
  asChanges = true;
  const tabs = left.get(task)?.tabs ?? [];
  left.set(task, { tabs: tabs.includes(path) ? tabs : [...tabs, path], shown: path });
}

/** From its changes to the file itself: they do not wait behind it. */
export function toFile(task: string) {
  asChanges = false;
  left.delete(task);
}
