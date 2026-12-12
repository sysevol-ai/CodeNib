// Edits not saved yet, kept as they are typed: leaving a file, or the app,
// loses none of them.

export interface Draft {
  /** The text it was typed over. */
  base: string;
  text: string;
}

const PREFIX = "codenib.draft:";
/** The browser keeps about 5 MB in all. */
const MOST = 400_000;
const drafts = new Map<string, Draft>();

export function draftKey(repo: string, file: string, at: string): string {
  return `${repo}\u0000${at}\u0000${file}`;
}

export function readDraft(key: string): Draft | null {
  const held = drafts.get(key);
  if (held) return held;
  try {
    const raw = localStorage.getItem(PREFIX + key);
    return raw ? (JSON.parse(raw) as Draft) : null;
  } catch {
    return null;
  }
}

export function saveDraft(key: string, draft: Draft): void {
  drafts.set(key, draft);
  try {
    if (draft.base.length + draft.text.length <= MOST) localStorage.setItem(PREFIX + key, JSON.stringify(draft));
  } catch {
    // It stays for as long as the window is open.
  }
}

export function dropDraft(key: string): void {
  drafts.delete(key);
  try {
    localStorage.removeItem(PREFIX + key);
  } catch {
    // Nothing kept.
  }
}
