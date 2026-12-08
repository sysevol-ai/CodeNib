/** Rank a repository's files for a typed query, best first, as a file
 *  finder does: a name that starts with the query beats one that contains
 *  it, which beats a path that contains it, which beats the query's letters
 *  appearing in order. Every word of the query must match. */
export function matchFiles(paths: string[], query: string, limit = 50): string[] {
  return rankBy(paths, (p) => p, query, limit);
}

/** The same ranking for any list, by the text `key` gives each item; for
 *  titles, the "name" is the whole title. */
export function rankBy<T>(items: T[], key: (item: T) => string, query: string, limit = 50): T[] {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return items.slice(0, limit);
  const scored: { item: T; score: number }[] = [];
  for (const item of items) {
    const path = key(item);
    const lower = path.toLowerCase();
    const name = lower.slice(lower.lastIndexOf("/") + 1);
    let score = 0;
    for (const word of words) {
      const s = wordScore(lower, name, word);
      if (s === 0) {
        score = 0;
        break;
      }
      score += s;
    }
    // Shorter paths first among equals: the file, not its deep namesakes.
    if (score > 0) scored.push({ item, score: score - path.length / 1000 });
  }
  scored.sort((a, b) => b.score - a.score);
  return scored.slice(0, limit).map((s) => s.item);
}

function wordScore(path: string, name: string, word: string): number {
  if (name === word) return 100;
  if (name.startsWith(word)) return 80;
  if (name.includes(word)) return 60;
  if (path.includes(word)) return 40;
  // Letters in order count only within the name, or "sess" finds LICENSE.
  return word.length > 1 && inOrder(name, word) ? 10 : 0;
}

function inOrder(text: string, letters: string): boolean {
  let at = 0;
  for (const ch of letters) {
    at = text.indexOf(ch, at);
    if (at < 0) return false;
    at += 1;
  }
  return true;
}
