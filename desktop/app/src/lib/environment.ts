import { useSyncExternalStore } from "react";

// What a project's commands and tests run in. CodeNib finds it by itself, so
// the window says nothing of it until the person chooses, or tests could not
// run for want of it.

export interface Python {
  id: string;
  name: string;
  version: string;
}

/** As /environment answers it. */
export interface Environment {
  /** The one in use, by its id in `pythons`. */
  python: string;
  /** The one the person chose; "" when CodeNib found it. */
  chosen: string;
  pythons: Python[];
  /** Where the proxy comes from; "" without one. */
  proxy: string;
}

export const pythonName = (p: Python) => (p.version ? `${p.name} · ${p.version}` : p.name);

/** Whether a file says that its project has Python in it. */
export const isPython = (path: string) => /\.py$|(^|\/)(pyproject\.toml|Pipfile|environment\.yml|[^/]*requirements[^/]*\.txt)$/.test(path);

/** Whether tests stopped at a Python that lacks something, which another
 *  environment may have. */
export const wantsPython = (checks: { command?: string; summary?: string; output?: string }) =>
  /pytest/.test(checks.command ?? "") &&
  /No module named|ModuleNotFoundError|no Python environment|pytest is not installed|could not set up the tests/.test(`${checks.summary ?? ""}\n${checks.output ?? ""}`);

/** The project whose Python is being chosen, and how often one was. */
let now: { repo: string | null; chosen: number } = { repo: null, chosen: 0 };
const heard = new Set<() => void>();

function set(next: Partial<typeof now>) {
  now = { ...now, ...next };
  heard.forEach((tell) => tell());
}

export const choosePython = (repo: string) => set({ repo });
export const closePython = () => set({ repo: null });
export const pythonChosen = () => set({ repo: null, chosen: now.chosen + 1 });

export const useChoosing = () =>
  useSyncExternalStore(
    (tell) => (heard.add(tell), () => void heard.delete(tell)),
    () => now,
  );
