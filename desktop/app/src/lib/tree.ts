// One tree per repository: its folders and files, with each Wiki page in the
// folder whose code it explains. Docs are files of the tree that open as pages.

export interface Folder {
  name: string;
  path: string;
  folders: Map<string, Folder>;
  files: { name: string; path: string; cites: number }[];
}

export function buildTree(files: { path: string; cited_by: unknown[] }[]): Folder {
  const root: Folder = { name: "", path: "", folders: new Map(), files: [] };
  for (const file of files) {
    const parts = file.path.split("/");
    let at = root;
    for (const part of parts.slice(0, -1)) {
      const next = at.folders.get(part) ?? {
        name: part,
        path: at.path ? `${at.path}/${part}` : part,
        folders: new Map(),
        files: [],
      };
      at.folders.set(part, next);
      at = next;
    }
    at.files.push({ name: parts[parts.length - 1], path: file.path, cites: file.cited_by.length });
  }
  return root;
}

/** The folders that hold a path, outermost first. */
export function parentsOf(file?: string): string[] {
  if (!file) return [];
  const parts = file.split("/").slice(0, -1);
  return parts.map((_, i) => parts.slice(0, i + 1).join("/"));
}

export function isTest(path: string): boolean {
  const name = path.split("/").pop() ?? "";
  return /(^|\/)(tests?|__tests__|spec)\//.test(path) || /^test_|_test\.|\.test\.|\.spec\./.test(name);
}

/** The folder a Wiki page explains: the deepest one holding at least half of
 *  the code files it cites ("" for the repository's top). Tests cite the code
 *  from beside it, so they do not count. */
export function pageHomes(
  files: { path: string; cited_by: { page: string }[] }[],
  pages: { id: string }[],
): Map<string, string> {
  const cited = new Map<string, string[]>();
  for (const f of files) for (const c of f.cited_by) cited.set(c.page, [...(cited.get(c.page) ?? []), f.path]);
  const homes = new Map<string, string>();
  for (const p of pages) {
    const all = cited.get(p.id) ?? [];
    const code = all.filter((path) => !isTest(path));
    const paths = code.length ? code : all;
    let home = "";
    if (paths.length) {
      const counts = new Map<string, number>();
      for (const path of paths) for (const folder of parentsOf(path)) counts.set(folder, (counts.get(folder) ?? 0) + 1);
      for (const [folder, n] of counts)
        if (n / paths.length >= 0.5 && folder.split("/").length > (home ? home.split("/").length : 0)) home = folder;
    }
    homes.set(p.id, home);
  }
  return homes;
}
