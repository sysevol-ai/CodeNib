import { Check, FileText, X } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { message } from "@/lib/backend";
import { agentName, since, threadSource, type DocEdit, type LessonOutcome } from "@/lib/model";
import { repoPath, useStore } from "@/lib/store";
import { cn } from "@/lib/utils";
import { StatusMark } from "./StatusMark";

const KIND: Record<DocEdit["kind"], string> = {
  decision: "Decision",
  gotcha: "Gotcha",
  convention: "Convention",
  "dead-end": "Dead end",
};

/** An agent's sentence, with the words it put in backticks as code. */
function Said({ text }: { text: string }) {
  return text.split(/(`[^`\n]+`)/).map((part, i) => (i % 2 ? <code key={i}>{part.slice(1, -1)}</code> : part));
}

/** A unified diff as rows: file headers dropped, hunk headers kept. */
function DiffRows({ diff }: { diff: string }) {
  const lines = diff.split("\n").filter((l) => l && !l.startsWith("--- ") && !l.startsWith("+++ "));
  return (
    <pre className="diff">
      <code>
        {lines.map((line, i) => {
          const sign = line[0];
          const meta = line.startsWith("@@");
          return (
            <span
              key={i}
              className={cn("diff-row", meta && "is-meta", sign === "+" && "is-add", sign === "-" && "is-del")}
            >
              <span className="diff-n" aria-hidden="true" />
              <span className="diff-sign" aria-hidden="true">
                {meta || sign === " " ? "" : sign}
              </span>
              <span className="diff-t">{meta ? line : line.slice(1)}</span>
            </span>
          );
        })}
      </code>
    </pre>
  );
}

/** After a lesson was written: later threads read on its code, and those
 *  that hit it again anyway. */
function LessonSince({ outcome, repo }: { outcome?: LessonOutcome; repo: string }) {
  const { go } = useStore();
  if (!outcome) return null;
  const n = outcome.threads;
  return (
    <div className="doc-edit-recurs doc-lesson-since">
      <span>
        {!outcome.in_docs
          ? "No longer in the docs as written."
          : n === 0
            ? "No later thread on this code read yet."
            : outcome.hit_again.length === 0
              ? `Since written: ${n} later ${n === 1 ? "thread" : "threads"} on this code, none hit it again.`
              : `Since written: ${n} later ${n === 1 ? "thread" : "threads"} on this code, ${outcome.hit_again.length} hit it again:`}
      </span>
      {outcome.in_docs &&
        outcome.hit_again.map((h) => (
          <button
            key={h.proposal}
            type="button"
            className="doc-edit-recur doc-lesson-link"
            onClick={() => go({ kind: "docupdate", repo, id: h.proposal })}
          >
            {threadSource(h.source)}
            {h.ended ? ` · ${h.ended.slice(0, 10)}` : ""} · “{h.title}”
            {h.evidence && <span className="doc-lesson-quote">{h.evidence}</span>}
          </button>
        ))}
    </div>
  );
}

/** What a finished thread taught, as edits to the repository's own docs:
 *  each with why it matters and where the thread shows it, to keep or drop. */
export function DocUpdateView({ repo, id }: { repo: string; id: string }) {
  const { data, call, refreshDocs, reload, go } = useStore();
  const d = data[repo];
  const update = d?.docUpdates?.proposals.find((p) => p.id === id);
  const [skipped, setSkipped] = useState<Set<number>>(new Set());
  const [busy, setBusy] = useState(false);
  if (!update) return <p className="view-sub">This proposal is no longer here.</p>;
  const who = agentName(update.agent);
  const waiting = update.status === "needs_review";
  const kept = update.edits.map((_, i) => i).filter((i) => !skipped.has(i));
  const files = [...new Set(kept.map((i) => update.edits[i].path))];

  const decide = async (decision: "accept" | "reject") => {
    const path = repoPath(d, `/doc-updates/${update.id}/${decision}`);
    if (!path) return;
    setBusy(true);
    try {
      await call(repo, "POST", path, decision === "accept" ? { edits: kept } : undefined);
      await refreshDocs(repo);
      if (decision === "accept") {
        await reload(repo);
        toast(`Updated ${files.length === 1 ? files[0] : `${files.length} files`}. Commit it with your work.`);
      } else {
        toast("Discarded. No file changed.");
      }
    } catch (error) {
      toast.error(message(error));
    } finally {
      setBusy(false);
    }
  };

  // A read that failed (a timeout, a lapsed sign-in) is read again from
  // where it began.
  const retry = async () => {
    const path = repoPath(d, "/doc-updates");
    if (!path) return;
    setBusy(true);
    try {
      const again = await call<{ id: string }>(repo, "POST", path, {
        thread: update.thread.key,
        agent: update.agent,
        from_request: update.thread.from_request ?? 0,
      });
      await refreshDocs(repo);
      if (again?.id) go({ kind: "docupdate", repo, id: again.id });
    } catch (error) {
      toast.error(message(error));
    } finally {
      setBusy(false);
    }
  };

  const fix = update.thread.source === "docs";
  const lessons = new Map((d?.docUpdates?.lessons ?? []).map((l) => [l.id, l]));
  const hitAgain = (update.hit_again ?? []).flatMap((id) => (lessons.has(id) ? [lessons.get(id)!] : []));
  const quote = (id: string) => update.hits?.find((h) => h.id === id)?.evidence ?? "";
  const refs = update.broken ?? [];
  const still = update.still_broken ?? [];
  const need = waiting
    ? "needs"
    : update.status === "working"
      ? "working"
      : update.status === "failed"
        ? "failed"
        : "done";
  return (
    <div className="view revision doc-update">
      <div className="note-who">
        <StatusMark status={need} />
        {fix ? (
          <>
            {threadSource(update.thread.source)} · {refs.length}{" "}
            {refs.length === 1 ? "reference" : "references"} · found {since(update.thread.updated)}
          </>
        ) : (
          <>
            {threadSource(update.thread.source)} · {update.thread.requests}{" "}
            {update.thread.requests === 1 ? "request" : "requests"} · ended {since(update.thread.updated)}
          </>
        )}
      </div>
      <h1 className="view-title">
        {fix ? "What no longer holds." : "What this thread taught."}{" "}
        <span className="two-tone">{update.thread.title}</span>
      </h1>
      {fix && refs.length > 0 && (
        <section className="doc-fix-refs" aria-label="References that no longer hold">
          <p className="view-sub">
            The code moved under this document: {refs.length === 1 ? "this reference" : "these references"} now{" "}
            {refs.length === 1 ? "points" : "point"} at nothing.
          </p>
          <ul>
            {refs.map((r, i) => (
              <li key={i}>
                <code>{r.text}</code>
                {r.doc_line ? <span className="muted"> · line {r.doc_line}</span> : null}
                <span className="doc-fix-why">{r.reason}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
      {update.status === "working" && (
        <p className="view-sub">
          <StatusMark status="working" />{" "}
          {fix
            ? `${who} is finding what each reference points at now…`
            : `${who} is reading the thread and the docs it touches…`}
        </p>
      )}
      {update.status === "failed" && (
        <>
          <p className="add-warn">{update.error || `${who} could not finish.`}</p>
          <div className="walk-nav">
            <Button size="sm" disabled={busy} onClick={() => void retry()}>
              {fix ? "Try again" : "Read it again"}
            </Button>
          </div>
        </>
      )}
      {update.summary && <p className="view-sub"><Said text={update.summary} /></p>}
      {hitAgain.length > 0 && (
        <section className="doc-hit-again" aria-label="Lessons hit again">
          <p className="add-warn">
            This thread hit again {hitAgain.length === 1 ? "a lesson" : `${hitAgain.length} lessons`} already in the
            docs. {hitAgain.length === 1 ? "It was" : "They were"} not found, not clear, or not followed:
          </p>
          <ul>
            {hitAgain.map((l) => (
              <li key={l.id}>
                <button
                  type="button"
                  className="doc-lesson-link"
                  onClick={() => go({ kind: "docupdate", repo, id: l.proposal })}
                >
                  <code>{l.path}</code> · <Said text={l.why} />
                </button>
                {quote(l.id) && <blockquote className="revision-comment doc-edit-evidence"><Said text={quote(l.id)!} /></blockquote>}
              </li>
            ))}
          </ul>
        </section>
      )}
      {update.status === "nothing" && (
        <p className="view-sub">
          {fix ? "No fix proposed: the document is left as it is." : "Nothing here the docs need: no edit proposed."}
        </p>
      )}

      {update.edits.map((edit, i) => {
        const done = update.status === "applied" && update.applied?.includes(i);
        return (
          <section key={i} className={cn("doc-edit", skipped.has(i) && "is-skipped")}>
            <header className="doc-edit-head">
              {waiting && (
                <Checkbox
                  checked={!skipped.has(i)}
                  aria-label={`Keep the edit to ${edit.path}`}
                  onCheckedChange={(on) =>
                    setSkipped((s) => {
                      const next = new Set(s);
                      if (on) next.delete(i);
                      else next.add(i);
                      return next;
                    })
                  }
                />
              )}
              <span className="doc-edit-kind" data-kind={fix ? "fix" : edit.kind}>
                {fix ? "Fix" : KIND[edit.kind]}
              </span>
              <FileText aria-hidden="true" />
              <span className="doc-edit-path">{edit.path}</span>
              {edit.creates && <span className="doc-edit-new">new file</span>}
              {done && <span className="hunk-done">Applied</span>}
            </header>
            <p className="doc-edit-why"><Said text={edit.why} /></p>
            {done && <LessonSince outcome={lessons.get(`l:${update.id}:${i}`)} repo={repo} />}
            {(edit.recurs?.length ?? 0) > 0 && (
              <div className="doc-edit-recurs">
                <span>
                  Also came up in {edit.recurs!.length} other {edit.recurs!.length === 1 ? "session" : "sessions"}:
                </span>
                {edit.recurs!.map((r) => (
                  <span key={r.key} className="doc-edit-recur">
                    {r.agent === "transcript" ? "Transcript" : threadSource(r.agent)}
                    {r.started ? ` · ${r.started.slice(0, 10)}` : ""} · “{r.title}”
                  </span>
                ))}
              </div>
            )}
            {(edit.unverified?.length ?? 0) > 0 && (
              <p className="add-warn">
                Not found in this checkout: <Said text={edit.unverified!.map((n) => `\`${n}\``).join(", ")} />. The agent may have
                taken {edit.unverified!.length === 1 ? "it" : "them"} from the thread without checking the code.
              </p>
            )}
            {edit.evidence && <blockquote className="revision-comment doc-edit-evidence"><Said text={edit.evidence} /></blockquote>}
            <DiffRows diff={edit.diff} />
          </section>
        );
      })}

      {fix && still.length > 0 && update.edits.length > 0 && (
        <p className="add-warn">
          Still pointing at nothing after these edits:{" "}
          <Said text={still.map((r) => `\`${r.text}\``).join(", ")} />.
        </p>
      )}

      {update.dropped.length > 0 && (
        <details className="doc-dropped">
          <summary>
            {update.dropped.length} more {update.dropped.length === 1 ? "idea" : "ideas"} left out
          </summary>
          <ul>
            {update.dropped.map((d, i) => (
              <li key={i}>
                <code>{d.path || "?"}</code>: <Said text={d.why || d.kind} /> <span className="muted">({d.reason})</span>
              </li>
            ))}
          </ul>
        </details>
      )}

      {waiting && (
        <div className="walk-nav">
          <Button variant="outline" size="sm" disabled={busy} onClick={() => void decide("reject")}>
            <X />
            Discard
          </Button>
          <Button size="sm" disabled={busy || kept.length === 0} onClick={() => void decide("accept")}>
            <Check />
            {kept.length === update.edits.length
              ? `Write ${kept.length === 1 ? "it" : `all ${kept.length}`} to the docs`
              : `Write ${kept.length} of ${update.edits.length} to the docs`}
          </Button>
        </div>
      )}
      {update.status === "applied" && (
        <p className="view-sub">Written to {(update.written ?? []).join(", ")}. Not committed: it is in your working tree.</p>
      )}
      {update.status === "rejected" && <p className="view-sub">Discarded. No file changed.</p>}
    </div>
  );
}
