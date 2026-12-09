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
  // Nothing found: allow one typo per word ("sesion", "adapetr"), so a
  // slip of the finger still finds the thing instead of nothing.
  if (!scored.length && words.every((w) => w.length >= 4)) {
    for (const item of items) {
      const parts = tokens(key(item).toLowerCase());
      if (words.every((w) => parts.some((part) => oneTypo(part, w))))
        scored.push({ item, score: 1 - key(item).length / 1000 });
    }
  }
  scored.sort((a, b) => b.score - a.score);
  return scored.slice(0, limit).map((s) => s.item);
}

/** Whether `word` is the start of `part` but for one wrong, missing, extra
 *  or swapped letter. */
function oneTypo(part: string, word: string): boolean {
  for (const len of [word.length - 1, word.length, word.length + 1]) {
    if (len < 3 || len > part.length) continue;
    if (withinOne(part.slice(0, len), word)) return true;
  }
  return false;
}

function withinOne(a: string, b: string): boolean {
  if (a === b) return true;
  if (Math.abs(a.length - b.length) > 1) return false;
  let i = 0;
  while (i < a.length && i < b.length && a[i] === b[i]) i++;
  if (a.length === b.length) {
    if (a.slice(i + 1) === b.slice(i + 1)) return true; // one wrong letter
    return a[i] === b[i + 1] && a[i + 1] === b[i] && a.slice(i + 2) === b.slice(i + 2); // swapped
  }
  return a.length > b.length ? a.slice(i + 1) === b.slice(i) : a.slice(i) === b.slice(i + 1);
}

function wordScore(path: string, name: string, word: string): number {
  if (name === word) return 100;
  if (name.startsWith(word)) return 80;
  const parts = tokens(name);
  if (parts.some((part) => part.startsWith(word))) return 70;
  if (name.includes(word)) return 60;
  if (path.includes(word)) return 40;
  // Letters in order count only within one word of the name, or "sess"
  // finds LICENSE and "Advanced Usage".
  return word.length > 1 && parts.some((part) => inOrder(part, word)) ? 10 : 0;
}

function tokens(text: string): string[] {
  return text.split(/[\s_.\-/:()]+/).filter(Boolean);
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

/** Where the typed words match in `text`, as [start, end) ranges, to mark
 *  them: a word's first appearance, preferring one at a word's start. */
export function matchRanges(text: string, query: string): [number, number][] {
  const lower = text.toLowerCase();
  const ranges: [number, number][] = [];
  for (const word of query.toLowerCase().split(/\s+/).filter(Boolean)) {
    const escaped = word.replace(/[.*+?^$|()[\]{}\\]/g, "\\$&");
    const start = new RegExp(`(^|[\\s_.\\-/:()])${escaped}`).exec(lower);
    let at = start ? start.index + start[1].length : lower.indexOf(word);
    if (at >= 0) {
      ranges.push([at, at + word.length]);
      continue;
    }
    // Letters in order inside one word.
    const re = /[^\s_.\-/:()]+/g;
    for (let m = re.exec(lower); m; m = re.exec(lower)) {
      if (!inOrder(m[0], word)) continue;
      let pos = 0;
      for (const ch of word) {
        pos = m[0].indexOf(ch, pos);
        ranges.push([m.index + pos, m.index + pos + 1]);
        pos += 1;
      }
      break;
    }
  }
  ranges.sort((a, b) => a[0] - b[0]);
  return ranges.filter((r, i) => i === 0 || r[0] >= ranges[i - 1][1]);
}
