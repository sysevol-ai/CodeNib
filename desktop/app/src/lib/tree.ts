// One tree per repository: its folders and files. Docs are files of the tree
// that open as pages.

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

/** A folder that holds only one folder is shown with it, as one row. */
export function lone(folder: Folder): { name: string; folder: Folder } {
  let name = folder.name;
  let at = folder;
  while (!at.files.length && at.folders.size === 1) {
    at = at.folders.values().next().value!;
    name += `/${at.name}`;
  }
  return { name, folder: at };
}

/** The folders that hold a path, outermost first. */
export function parentsOf(file?: string): string[] {
  if (!file) return [];
  const parts = file.split("/").slice(0, -1);
  return parts.map((_, i) => parts.slice(0, i + 1).join("/"));
}
