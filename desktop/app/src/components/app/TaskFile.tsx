import { useEffect, useMemo, useRef, useState } from "react";

import { message } from "@/lib/backend";
import { highlightLines } from "@/lib/highlight";
import { withPlace } from "@/lib/places";
import { repoPath, useStore } from "@/lib/store";
import { cn } from "@/lib/utils";

import type { Hunk } from "./ReviewView";

interface FileBody {
  text: string;
  binary: boolean;
  truncated: boolean;
}

interface Source {
  start_line: number;
  end_line: number;
  content: string;
}

/** Highlighting a very large file would hold up the window. */
const HIGHLIGHT_BYTES = 300_000;
/** The service reads at most this many lines of the source a request. */
const SOURCE_PAGE = 1000;
/** And beside a task, the first this many lines are enough. */
const SOURCE_LINES = 5000;

/** Lines on the new side that a hunk adds, from its header's +start. */
export function addedLines(hunks: Pick<Hunk, "header" | "lines">[]): Set<number> {
  const added = new Set<number>();
  for (const h of hunks) {
    let n = Number(/\+(\d+)/.exec(h.header)?.[1] ?? "0");
    for (const line of h.lines) {
      if (line[0] === "-") continue;
      if (line[0] === "+") added.add(n);
      n += 1;
    }
  }
  return added;
}

/** A file read beside a task: as a change left it in its worktree (`task`,
 *  the task's API path), else as it is in the repository. `marked` lines
 *  are the change's additions, or the lines a question was asked about. */
export function FileBeside({
  repo,
  path,
  task,
  at = "",
  marked,
  mark = "is-add",
  stamp = "",
}: {
  repo: string;
  path: string;
  task?: string;
  /** Without a task: the worktree or branch it is read from. */
  at?: string;
  marked: Set<number>;
  mark?: "is-add" | "is-asked";
  /** Changes when the agent changes the file again, to read it afresh. */
  stamp?: string;
}) {
  const { call, data } = useStore();
  const d = data[repo];
  const [body, setBody] = useState<FileBody | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let alive = true;
    setError("");
    const read = async (): Promise<FileBody> => {
      if (task) return call<FileBody>(repo, "GET", `${task}/file?path=${encodeURIComponent(path)}`);
      // From the repository: pages of the source, joined; a short page ends it.
      let text = "";
      for (let start = 1; start <= SOURCE_LINES; start += SOURCE_PAGE) {
        const url = repoPath(
          d,
          withPlace(
            `/source?file=${encodeURIComponent(path)}&start=${start}&end=${start + SOURCE_PAGE - 1}&definition=false`,
            at,
          ),
        );
        if (!url) throw new Error("The repository is not open");
        const page = await call<Source>(repo, "GET", url);
        text += page.content;
        if (page.end_line < start + SOURCE_PAGE - 1) return { text, binary: false, truncated: false };
      }
      return { text, binary: false, truncated: true };
    };
    read()
      .then((b) => alive && setBody(b))
      .catch((e) => {
        if (!alive) return;
        setBody(null);
        setError(message(e));
      });
    return () => void (alive = false);
    // The repository's id, not its whole data, says where to read.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [call, repo, task, at, path, stamp, d?.info?.id]);
  const text = useMemo(() => {
    if (!body || body.binary) return "";
    return body.text.endsWith("\n") ? body.text.slice(0, -1) : body.text;
  }, [body]);
  const coloured = useMemo(
    () => (text && text.length <= HIGHLIGHT_BYTES ? highlightLines(text, path) : null),
    [text, path],
  );
  const rows = useMemo(() => coloured ?? text.split("\n"), [coloured, text]);
  // Opened on the first marked line.
  const box = useRef<HTMLPreElement>(null);
  const first = useMemo(() => Math.min(...marked), [marked]);
  const shownFor = useRef("");
  useEffect(() => {
    if (!body || shownFor.current === path) return;
    shownFor.current = path;
    if (Number.isFinite(first)) box.current?.querySelector(`[data-n="${first}"]`)?.scrollIntoView({ block: "center" });
  }, [body, path, first]);

  if (error) {
    const gone = /no longer has a worktree/i.test(error);
    return <p className="tv-quiet">{gone ? "The change's worktree is gone; what it changed is still listed." : error}</p>;
  }
  if (!body) return <p className="tv-quiet">Reading the file…</p>;
  if (body.binary) return <p className="tv-quiet">This file is not text.</p>;
  return (
    <>
      <pre className="diff tv-whole" ref={box}>
        <code>
          {rows.map((html, i) => (
            <span key={i} className={cn("diff-row", marked.has(i + 1) && mark)} data-n={i + 1}>
              <span className="diff-n" aria-hidden="true">
                {i + 1}
              </span>
              <span className="diff-sign" aria-hidden="true">
                {marked.has(i + 1) && mark === "is-add" ? "+" : ""}
              </span>
              <span className="diff-t">
                {coloured ? <span className="hljs" dangerouslySetInnerHTML={{ __html: html || " " }} /> : html || " "}
              </span>
            </span>
          ))}
        </code>
      </pre>
      {body.truncated && (
        <p className="tv-quiet">Only the start of the file is shown; open the file to read the rest.</p>
      )}
    </>
  );
}
