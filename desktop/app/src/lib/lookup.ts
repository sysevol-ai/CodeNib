import { useEffect, useState } from "react";
import { useStore } from "@/lib/store";

/** The last answer to each, so that another view of the change opens with it. `n`:
 *  which question it answers, for one that is answered late does not replace it. */
const kept = new Map<string, { of: unknown; found: unknown; n: number }>();
let questions = 0;

/** What the service says of a finished change, asked again in each view and
 *  each time `of` tells of a new state. Null until it is known, or for no
 *  `path`, or from an older service, which cannot say.
 *
 *  `goesOn`: of a change that is still being made. What was last said stays
 *  until the next answer. Edits come in bursts, so after the first look only the
 *  last of them is asked about. */
export function useLookup<T>(repo: string, path: string | null, of: unknown, goesOn = false): T | null {
  const { call } = useStore();
  const key = `${repo} ${path}`;
  const [, setSeen] = useState({});
  useEffect(() => {
    if (!path) return;
    let alive = true;
    const ask = () => {
      const n = ++questions;
      void call<T>(repo, "GET", path)
        .then((found) => {
          if ((kept.get(key)?.n ?? 0) < n) kept.set(key, { of, found, n });
          if (alive) setSeen({});
        })
        .catch(() => undefined);
    };
    const timer = goesOn && kept.has(key) ? window.setTimeout(ask, 600) : void ask();
    return () => {
      alive = false;
      window.clearTimeout(timer);
    };
  }, [repo, path, key, of, goesOn, call]);
  const last = path ? kept.get(key) : undefined;
  return last && (goesOn || last.of === of) ? ((last.found as T) ?? null) : null;
}
