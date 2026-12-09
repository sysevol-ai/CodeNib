import { FileText, RotateCw } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Button } from "@/components/ui/button";
import { message } from "@/lib/backend";
import { repoPath, useStore } from "@/lib/store";
import { KIND_LETTER, refreshUncommitted, useUncommitted, type ChangedFile } from "@/lib/uncommitted";
import { HunkDiff } from "./ReviewView";

type Hunk = { id: string; path: string; header: string; added: number; deleted: number; lines: string[] };
type Changes = {
  branch: string;
  files: ChangedFile[];
  hunks: Hunk[];
  added: number;
  deleted: number;
  truncated: boolean;
  /** With the branch view: the default branch, and the branch's own commits. */
  against?: string;
  ahead?: number;
  commits?: { sha: string; subject: string }[];
};

/** Your uncommitted edits, or everything this branch changes since it left
 *  the default branch; the choice is kept on this Mac. */
type Scope = "head" | "branch";
const SCOPE_KEY = "codenib.changes-scope";

function savedScope(): Scope {
  try {
    return localStorage.getItem(SCOPE_KEY) === "branch" ? "branch" : "head";
  } catch {
    return "head";
  }
}

const KIND_WORD: Record<ChangedFile["kind"], string> = {
  modified: "changed",
  added: "added",
  new: "new",
  deleted: "deleted",
  renamed: "renamed",
};

/** What the person changed in their own checkout, read-only: what is not
 *  committed yet (`git diff HEAD` with untracked files as new), or the whole
 *  branch against the default branch, as an agent editor's changes panel. */
export function UncommittedView({ repo }: { repo: string }) {
  const { data, call, go } = useStore();
  const d = data[repo];
  const status = useUncommitted(repo);
  const [scope, setScope] = useState<Scope>(savedScope);
  const [changes, setChanges] = useState<Changes | null>(null);
  const [error, setError] = useState("");
  const path = repoPath(d, scope === "branch" ? "/uncommitted?hunks=1&against=branch" : "/uncommitted?hunks=1");
  const choose = (next: Scope) => {
    if (next === scope) return;
    setChanges(null);
    setError("");
    setScope(next);
    try {
      localStorage.setItem(SCOPE_KEY, next);
    } catch {
      // Forgotten next time only.
    }
  };

  const load = useCallback(() => {
    if (!path) return;
    call<Changes>(repo, "GET", path)
      .then((c) => {
        setChanges(c);
        setError("");
      })
      .catch((e) => setError(message(e)));
  }, [call, path, repo]);

  // Read again whenever the list of changed files moves.
  const key = JSON.stringify(status);
  useEffect(load, [load, key]);

  const byFile = useMemo(() => {
    const out = new Map<string, Hunk[]>();
    for (const h of changes?.hunks ?? []) out.set(h.path, [...(out.get(h.path) ?? []), h]);
    return out;
  }, [changes]);

  const files = changes?.files ?? (scope === "head" ? status?.files : undefined) ?? [];
  const onBranch = scope === "branch";
  const against = changes?.against?.replace(/^origin\//, "") ?? "main";
  const jump = (file: string) =>
    document.getElementById(`unc-${file}`)?.scrollIntoView({ behavior: "smooth", block: "start" });

  return (
    <section className="review uncommitted" aria-label={onBranch ? "Changes on this branch" : "Uncommitted changes"}>
      <div className="segmented unc-scope" role="tablist" aria-label="Which changes">
        {(
          [
            ["head", "Uncommitted"],
            ["branch", `This branch vs ${against}`],
          ] as const
        ).map(([value, label]) => (
          <button
            key={value}
            type="button"
            role="tab"
            className="segment"
            aria-selected={scope === value}
            data-active={scope === value ? "yes" : "no"}
            onClick={() => choose(value)}
          >
            {label}
          </button>
        ))}
      </div>
      <div className="review-head">
        <div className="note-who">
          {onBranch ? "This branch" : "Uncommitted"}
          {changes?.branch ? ` · on ${changes.branch}` : ""}
          {onBranch && changes?.against ? ` · against ${changes.against}` : ""}
        </div>
        <h2 className="review-title">
          {files.length === 0
            ? onBranch
              ? changes
                ? `Nothing apart from ${against}`
                : "Reading the branch…"
              : "Nothing to commit"
            : `${files.length} ${files.length === 1 ? "file" : "files"} changed`}
        </h2>
        <p className="review-sub">
          {onBranch
            ? changes
              ? `${changes.ahead ? `${changes.ahead} ${changes.ahead === 1 ? "commit" : "commits"} since it left ${against}` : `No commits since ${against}`}, and the edits not committed yet.`
              : ""
            : files.length === 0
              ? "Your working tree matches the last commit."
              : "Your own edits in this checkout, not committed yet. CodeNib only shows them; commit from your editor or terminal."}
          {changes && files.length > 0 && (
            <>
              {" "}
              {changes.added > 0 && <span className="unc-plus">+{changes.added}</span>}
              {changes.added > 0 && changes.deleted > 0 && " "}
              {changes.deleted > 0 && <span className="unc-minus">−{changes.deleted}</span>}
            </>
          )}
        </p>
        <div className="review-all">
          <Button
            variant="ghost"
            size="sm"
            onClick={() => {
              refreshUncommitted(repo);
              load();
            }}
          >
            <RotateCw />
            Refresh
          </Button>
        </div>
      </div>

      {onBranch && (changes?.commits?.length ?? 0) > 0 && (
        <ol className="unc-commits" aria-label="Commits on this branch">
          {changes!.commits!.map((c) => (
            <li key={c.sha}>
              <span className="mono unc-sha">{c.sha}</span>
              <span className="unc-subject">{c.subject}</span>
            </li>
          ))}
          {(changes!.ahead ?? 0) > changes!.commits!.length && (
            <li className="unc-more">and {changes!.ahead! - changes!.commits!.length} older</li>
          )}
        </ol>
      )}

      {files.length > 0 && (
        <ul className="unc-files" aria-label="Changed files">
          {files.map((f) => (
            <li key={f.path}>
              <button type="button" className="unc-file" onClick={() => jump(f.path)}>
                <span className={`rt-git is-${f.kind}`} aria-label={KIND_WORD[f.kind]}>
                  {KIND_LETTER[f.kind]}
                </span>
                <span className="mono">{f.path}</span>
              </button>
            </li>
          ))}
        </ul>
      )}

      {error && <p className="empty-wait">{error}</p>}
      {!changes && !error && files.length > 0 && <p className="empty-wait">Reading the diff…</p>}
      {changes?.truncated && (
        <p className="empty-wait">The diff is large; only part of it is shown. Open a file to see all of it.</p>
      )}

      {changes &&
        files.map((f) => {
          const hunks = byFile.get(f.path) ?? [];
          return (
            <div key={f.path} id={`unc-${f.path}`} className="hunk">
              <div className="hunk-head">
                <span className="mono hunk-file">{f.path}</span>
                <span className="hunk-range">{KIND_WORD[f.kind]}</span>
                <span className="hunk-acts">
                  {f.kind !== "deleted" && (
                    <Button variant="ghost" size="sm" onClick={() => go({ kind: "files", repo, page: "", file: f.path })}>
                      <FileText />
                      Open file
                    </Button>
                  )}
                </span>
              </div>
              {hunks.length === 0 ? (
                <p className="unc-none">No text changes to show.</p>
              ) : (
                hunks.map((h) => <HunkDiff key={h.id} hunk={h} />)
              )}
            </div>
          );
        })}
    </section>
  );
}
