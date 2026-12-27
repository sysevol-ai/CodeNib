/** What a task's agent does at this moment (`codenib/annotations/doing.py`).
 *  Its steps tell what it did; between two of them it thinks, writes a long
 *  edit or waits for a command, and the person should not have to guess. */
export interface Doing {
  what: string;
  path?: string;
  command?: string;
  text?: string;
  /** About how much it has written since the turn began. */
  tokens?: number;
  /** For how long, when the answer came. */
  seconds?: number;
}

/** The same, with its beginning by this window's clock: the host's may be off. */
export interface DoingNow extends Doing {
  since: number;
}

/** Kept while it is the same stretch, so that its clock does not jump about
 *  with how long each answer took to come. */
export function doingNow(told: Doing | undefined, was: DoingNow | null): DoingNow | null {
  if (!told?.what) return null;
  const since = Date.now() - (told.seconds ?? 0) * 1000;
  const same = was && was.what === told.what && Math.abs(was.since - since) < 1500;
  return { ...told, since: same ? was.since : since };
}

/** In a few words, for the top of the conversation: "is thinking". */
const SHORT: Record<string, string> = {
  waiting: "is waiting for the model",
  thinking: "is thinking",
  writing: "is writing",
  command: "is writing a command",
  reading: "is reading",
  editing: "is editing",
  searching: "is searching",
  running: "is running a command",
  subagent: "is waiting for a subagent",
  tool: "is using a tool",
  compacting: "is compacting the conversation",
};

export const doingShort = (now: Doing | null): string => (now && SHORT[now.what]) || "is working";

/** What it does, and on what, for the line under its last step. A command it
 *  runs stands above that line already. */
export function doingLine(now: Doing): { does: string; on?: string; mono?: boolean } {
  switch (now.what) {
    case "waiting":
      return { does: "Waiting for the model" };
    case "thinking":
      return { does: "Thinking", on: now.text };
    case "writing":
      return { does: "Writing" };
    case "command":
      return { does: "Writing a command" };
    case "reading":
      return { does: "Reading", on: now.path, mono: true };
    case "editing":
      return { does: "Editing", on: now.path, mono: true };
    case "searching":
      return { does: "Searching for", on: now.text, mono: true };
    case "running":
      return { does: "Running a command" };
    case "subagent":
      return { does: "Waiting for a subagent" };
    case "tool":
      return { does: "Using", on: now.text, mono: true };
    case "compacting":
      return { does: "Compacting the conversation" };
    default:
      return { does: "Working" };
  }
}

/** "340 tokens", "1.2k tokens". */
export function tokensSay(n: number | undefined): string {
  if (!n) return "";
  return `${n < 1000 ? n : `${(n / 1000).toFixed(n < 9950 ? 1 : 0)}k`} tokens`;
}

/** "12s", "3m 5s". */
export function secondsSay(s: number): string {
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${s % 60}s`;
}
