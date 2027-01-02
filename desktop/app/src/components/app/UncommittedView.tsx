import { FileText, RotateCw } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { createPortal } from "react-dom";
import { Button } from "@/components/ui/button";
import { message } from "@/lib/backend";
import { repoPath, useStore } from "@/lib/store";
import { KIND_LETTER, refreshUncommitted, useUncommitted, type ChangedFile } from "@/lib/uncommitted";
import { cn } from "@/lib/utils";
import { IconButton } from "./IconButton";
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
/** A doc that links to lines changed here, or that they made wrong (`broken`
 *  says where and why), as the service finds it. */
interface ReachedDoc {
  id: string;
  title?: string;
  files?: string[];
  sections?: string[];
  path?: string;
  broken?: { text: string; line: number; reason?: string }[];
}

export function UncommittedView({ repo, tools }: { repo: string; tools: HTMLElement | null }) {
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

  // The repository's docs that link to the lines changed here: each may now
  // say something wrong. Read once the diff is, as it costs more.
  const docsPath = repoPath(d, scope === "branch" ? "/uncommitted/docs?against=branch" : "/uncommitted/docs");
  const [reached, setReached] = useState<ReachedDoc[] | null>(null);
  const diffKey = changes ? `${changes.hunks.length}:${changes.added}:${changes.deleted}` : "";
  useEffect(() => {
    if (!docsPath || !diffKey) return;
    let alive = true;
    call<{ docs: ReachedDoc[] }>(repo, "GET", docsPath)
      .then((r) => alive && setReached(r.docs))
      .catch(() => alive && setReached([]));
    return () => void (alive = false);
  }, [call, repo, docsPath, diffKey]);
  const docPaths = useMemo(() => new Map((d?.tree?.docs ?? []).map((doc) => [doc.id, doc.path])), [d?.tree?.docs]);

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
    <section className="review review-page uncommitted" aria-label={onBranch ? "Changes on this branch" : "Uncommitted changes"}>
      {/* Which changes the page is of: a switch of its bar, as a file's is. */}
      {tools &&
        createPortal(
          <>
            <div className="seg" role="radiogroup" aria-label="Which changes">
              {(
                [
                  ["head", "Uncommitted"],
                  ["branch", `This branch vs ${against}`],
                ] as const
              ).map(([value, label]) => (
                <button
                  key={value}
                  type="button"
                  role="radio"
                  aria-checked={scope === value}
                  className={cn("seg-option", scope === value && "is-on")}
                  onClick={() => choose(value)}
                >
                  {label}
                </button>
              ))}
            </div>
            <IconButton
              label="Read them again"
              onClick={() => {
                refreshUncommitted(repo);
                load();
              }}
            >
              <RotateCw />
            </IconButton>
          </>,
          tools,
        )}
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
          {changes && files.length > 0 && (
            <span className="rv-sum">
              {changes.added > 0 && <span className="is-add">+{changes.added}</span>}{" "}
              {changes.deleted > 0 && <span className="is-del">−{changes.deleted}</span>}
            </span>
          )}
        </h2>
        <p className="review-sub">
          {onBranch
            ? changes
              ? `${changes.ahead ? `${changes.ahead} ${changes.ahead === 1 ? "commit" : "commits"} since it left ${against}` : `No commits since ${against}`}, and the edits not committed yet.`
              : ""
            : files.length === 0
              ? "Your working tree matches the last commit."
              : "Your own edits in this checkout, not committed yet. CodeNib only shows them; commit from your editor or terminal."}
        </p>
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
                <span className="rt-git" data-kind={f.kind} aria-label={KIND_WORD[f.kind]}>
                  {KIND_LETTER[f.kind]}
                </span>
                <span className="mono">{f.path}</span>
              </button>
            </li>
          ))}
        </ul>
      )}

      {reached && reached.length > 0 && (
        <section className="unc-docs" aria-label="Docs these edits reach">
          <h3>Docs that may now be out of date</h3>
          <ul className="unc-files">
            {reached.map((p) => {
              const path = p.path ?? docPaths.get(p.id) ?? p.title ?? p.id;
              const edited = files.some((f) => f.path === path);
              const wrong = p.broken?.[0];
              const links = `${p.sections?.length ? `${p.sections.join(", ")} · ` : ""}links to ${(p.files ?? []).join(", ")}`;
              return (
                <li key={p.id}>
                  <button
                    type="button"
                    className="unc-file"
                    // One that is wrong opens where it is, to put right.
                    onClick={() => go(wrong ? { kind: "files", repo, page: "", file: path, line: wrong.line } : { kind: "page", repo, page: p.id })}
                    title={
                      wrong
                        ? p.broken!.map((b) => `${path}:${b.line} ${b.reason ?? `still says ${b.text}`}`).join("\n")
                        : `${path} links to ${(p.files ?? []).join(", ")}, which ${onBranch ? "this branch" : "you"} changed`
                    }
                  >
                    <span className="rt-git" aria-label={edited ? "edited too" : "not edited"}>
                      {edited ? "M" : "?"}
                    </span>
                    <span className="mono">{path}</span>
                    <span className="unc-doc-why">
                      {wrong ? `line ${wrong.line} ${wrong.reason ?? `still says ${wrong.text}`}${p.broken!.length > 1 ? `, and ${p.broken!.length - 1} more` : ""}` : links}
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
        </section>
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
            <section key={f.path} id={`unc-${f.path}`} className="hunk rv-file" aria-label={f.path}>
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
                hunks.map((h) => (
                  <div key={h.id} className="rv-hunk">
                    <div className="rv-hunk-head">
                      <span className="mono rv-at">{h.header}</span>
                    </div>
                    <HunkDiff hunk={h} bare />
                  </div>
                ))
              )}
            </section>
          );
        })}
    </section>
  );
}
