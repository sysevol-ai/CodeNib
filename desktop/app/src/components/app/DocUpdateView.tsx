import { Fragment, useState } from "react";
import { createPortal } from "react-dom";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { message } from "@/lib/backend";
import { agentName, threadSource, type DocEdit, type LessonOutcome } from "@/lib/model";
import { repoPath, useStore } from "@/lib/store";
import { hunksOf } from "@/lib/trials";
import { cn } from "@/lib/utils";
import { agoSaid, day } from "@/lib/when";
import { Quoted } from "./markdown";
import { HunkDiff } from "./ReviewView";
import { StatusMark } from "./StatusMark";

const KIND: Record<DocEdit["kind"], string> = {
  decision: "Decision",
  gotcha: "Gotcha",
  convention: "Convention",
  "dead-end": "Dead end",
};

/** Names from the code, in a sentence. */
function Names({ of }: { of: string[] }) {
  return of.map((name, i) => (
    <Fragment key={i}>
      {i > 0 && ", "}
      <code>{name}</code>
    </Fragment>
  ));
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
            {h.ended ? ` · ${day(h.ended)}` : ""} · “{h.title}”
            {h.evidence && (
              <span className="doc-lesson-quote">
                <Quoted text={h.evidence} />
              </span>
            )}
          </button>
        ))}
    </div>
  );
}

/** What a finished thread taught, as edits to the repository's own docs:
 *  each with why it matters and where the thread shows it, to keep or drop.
 *  It is read as a change is reviewed: the same head, the same cards, and its
 *  keys in the bar (*tools*). */
export function DocUpdateView({ repo, id, tools }: { repo: string; id: string; tools: HTMLElement | null }) {
  const { data, call, refreshDocs, reload, go } = useStore();
  const d = data[repo];
  const update = d?.docUpdates?.proposals.find((p) => p.id === id);
  const [skipped, setSkipped] = useState<Set<number>>(new Set());
  const [busy, setBusy] = useState(false);
  if (!update)
    return (
      <div className="empty-state">
        <h2>This proposal is no longer here</h2>
        <p>It was written to the docs or discarded since.</p>
      </div>
    );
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
  const one = refs.length === 1;
  return (
    <section className="review review-page doc-update" aria-label={fix ? "What no longer holds" : "What this thread taught"}>
      <div className="review-head">
        <div className="note-who">
          <StatusMark status={need} />
          {fix ? (
            <>
              {threadSource(update.thread.source)} · {refs.length} {one ? "reference" : "references"} · found{" "}
              {agoSaid(update.thread.updated)}
            </>
          ) : (
            <>
              {threadSource(update.thread.source)} · {update.thread.requests}{" "}
              {update.thread.requests === 1 ? "request" : "requests"} · ended {agoSaid(update.thread.updated)}
            </>
          )}
        </div>
        <h1 className="review-title">
          {fix ? "What no longer holds." : "What this thread taught."}{" "}
          <span className="two-tone">{update.thread.title}</span>
        </h1>
        {update.status === "working" && (
          <p className="review-sub" role="status">
            {fix
              ? `${who} is finding what each reference points at now.`
              : `${who} is reading the thread and the docs it touches.`}
          </p>
        )}
        {update.status === "failed" && (
          <p className="review-sub review-failed" role="status">
            {update.error || `${who} could not finish.`}
          </p>
        )}
        {update.status === "nothing" && (
          <p className="review-sub">
            {fix ? "No fix proposed: the document is left as it is." : "Nothing here the docs need: no edit proposed."}
          </p>
        )}
        {update.summary && <p className="review-sub"><Quoted text={update.summary} /></p>}
        {update.status === "applied" && (
          <p className="review-sub">
            Written to {(update.written ?? []).join(", ")}. Not committed: it is in your working tree.
          </p>
        )}
        {update.status === "rejected" && <p className="review-sub">Discarded. No file changed.</p>}
      </div>
      {tools &&
        (waiting || update.status === "failed") &&
        createPortal(
          <div className="tv-actions">
            {waiting ? (
              <>
                <Button size="sm" disabled={busy || kept.length === 0} onClick={() => void decide("accept")}>
                  {kept.length === update.edits.length
                    ? `Write ${kept.length === 1 ? "it" : `all ${kept.length}`} to the docs`
                    : `Write ${kept.length} of ${update.edits.length} to the docs`}
                </Button>
                <Button variant="ghost" size="sm" disabled={busy} title="No file changes" onClick={() => void decide("reject")}>
                  Discard
                </Button>
              </>
            ) : (
              <Button size="sm" disabled={busy} onClick={() => void retry()}>
                {fix ? "Try again" : "Read it again"}
              </Button>
            )}
          </div>,
          tools,
        )}

      {fix && refs.length > 0 && (
        <section className="doc-told" aria-label="References that no longer hold">
          <p>
            The code moved under this document: {one ? "this reference" : "these references"} now {one ? "points" : "point"}{" "}
            at nothing.
          </p>
          <ul>
            {refs.map((r, i) => (
              <li key={i}>
                <code>{r.text}</code>
                {r.doc_line ? <span>line {r.doc_line}</span> : null}
                <span>{r.reason}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
      {hitAgain.length > 0 && (
        <section className="doc-told" aria-label="Lessons hit again">
          <p className="doc-look">
            This thread hit again {hitAgain.length === 1 ? "a lesson" : `${hitAgain.length} lessons`} already in the docs.{" "}
            {hitAgain.length === 1 ? "It was" : "They were"} not found, not clear, or not followed.
          </p>
          <ul>
            {hitAgain.map((l) => (
              <li key={l.id}>
                <button type="button" className="doc-lesson-link" onClick={() => go({ kind: "docupdate", repo, id: l.proposal })}>
                  <code>{l.path}</code> · <Quoted text={l.why} />
                </button>
                {quote(l.id) && (
                  <blockquote className="doc-quote">
                    <Quoted text={quote(l.id)} />
                  </blockquote>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}

      {update.edits.map((edit, i) => {
        const done = update.status === "applied" && update.applied?.includes(i);
        return (
          <section key={i} className={cn("doc-edit", skipped.has(i) && "is-skipped")} aria-label={edit.path}>
            <p className="doc-why"><Quoted text={edit.why} /></p>
            {edit.evidence && (
              <blockquote className="doc-quote">
                <Quoted text={edit.evidence} />
              </blockquote>
            )}
            {done && <LessonSince outcome={lessons.get(`l:${update.id}:${i}`)} repo={repo} />}
            {(edit.recurs?.length ?? 0) > 0 && (
              <div className="doc-edit-recurs">
                <span>
                  Also came up in {edit.recurs!.length} other {edit.recurs!.length === 1 ? "session" : "sessions"}:
                </span>
                {edit.recurs!.map((r) => (
                  <span key={r.key} className="doc-edit-recur">
                    {r.agent === "transcript" ? "Transcript" : threadSource(r.agent)}
                    {r.started ? ` · ${day(r.started)}` : ""} · “{r.title}”
                  </span>
                ))}
              </div>
            )}
            {(edit.unverified?.length ?? 0) > 0 && (
              <p className="doc-look">
                Not found in this checkout: <Names of={edit.unverified!} />. The agent may have taken{" "}
                {edit.unverified!.length === 1 ? "it" : "them"} from the thread without checking the code.
              </p>
            )}
            <div className="hunk rv-file">
              <div className="hunk-head">
                <span className="mono hunk-file">{edit.path}</span>
                <span className="hunk-range">
                  {fix ? "Fix" : KIND[edit.kind]}
                  {edit.creates && " · new file"}
                </span>
                {waiting && (
                  <label className="rv-seen">
                    <input
                      type="checkbox"
                      checked={!skipped.has(i)}
                      onChange={(e) => {
                        const next = new Set(skipped);
                        if (e.target.checked) next.delete(i);
                        else next.add(i);
                        setSkipped(next);
                      }}
                    />
                    Keep
                  </label>
                )}
                {done && <span className="rv-seen">Written</span>}
              </div>
              {hunksOf(edit.diff).map((h) => (
                <div key={h.header} className="rv-hunk">
                  <div className="rv-hunk-head">
                    <span className="mono rv-at">{h.header}</span>
                  </div>
                  <HunkDiff hunk={{ ...h, path: edit.path }} bare />
                </div>
              ))}
            </div>
          </section>
        );
      })}

      {fix && still.length > 0 && update.edits.length > 0 && (
        <p className="doc-look">
          Still pointing at nothing after these edits: <Names of={still.map((r) => r.text)} />.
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
                <code>{d.path || "?"}</code>: <Quoted text={d.why || d.kind} /> <span className="muted">({d.reason})</span>
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  );
}
