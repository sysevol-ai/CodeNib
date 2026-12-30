import { useEffect, useState } from "react";
import { useStore } from "@/lib/store";

/** The last answer to each, so that another view of the change opens with it. */
const kept = new Map<string, { of: unknown; found: unknown }>();

/** What the service says of a finished change, asked again in each view and
 *  each time `of` tells of a new state. Null until it is known, or for no
 *  `path`, or from an older service, which cannot say. */
export function useLookup<T>(repo: string, path: string | null, of: unknown): T | null {
  const { call } = useStore();
  const key = `${repo} ${path}`;
  const [, setSeen] = useState({});
  useEffect(() => {
    if (!path) return;
    let alive = true;
    void call<T>(repo, "GET", path)
      .then((found) => {
        kept.set(key, { of, found });
        if (alive) setSeen({});
      })
      .catch(() => undefined);
    return () => void (alive = false);
  }, [repo, path, key, of, call]);
  const last = path ? kept.get(key) : undefined;
  return last?.of === of ? ((last?.found as T) ?? null) : null;
}
