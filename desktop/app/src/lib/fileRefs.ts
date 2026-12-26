// The files an agent names in its words: `shop/pricing.py:17`, `pricing.py`,
// or a link to `shop/pricing.py#L17`.

export interface FileRef {
  file: string;
  line?: number;
}

/** Finds the repository's file that some words name, or null. */
export type FindFile = (words: string) => FileRef | null;

/** *paths* are the repository's files. A bare file name counts when only one
 *  file has it. */
export function fileFinder(paths: Iterable<string>): FindFile {
  const known = new Set<string>();
  const byName = new Map<string, string | null>();
  for (const path of paths) {
    if (known.has(path)) continue;
    known.add(path);
    const name = path.slice(path.lastIndexOf("/") + 1);
    byName.set(name, byName.has(name) ? null : path);
  }
  return (words) => {
    const m = /^(?:\.\/)?([\w@.+/-]+?)(?:(?::|#L)(\d+)(?:(?::\d+)|(?:-L?\d+))?)?$/.exec(words.trim());
    if (!m) return null;
    const file = known.has(m[1]) ? m[1] : m[1].includes(".") ? byName.get(m[1]) : null;
    return file ? { file, line: m[2] ? Number(m[2]) : undefined } : null;
  };
}
