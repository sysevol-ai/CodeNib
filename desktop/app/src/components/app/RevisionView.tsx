import { useState } from "react";
import { createPortal } from "react-dom";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { message } from "@/lib/backend";
import { agentName } from "@/lib/model";
import { agoSaid } from "@/lib/when";
import { repoPath, useStore } from "@/lib/store";
import { Markdown } from "./markdown";
import { StatusMark } from "./StatusMark";

/** A better paragraph the agent proposed from a comment: the paragraph as it
 *  is and as proposed, side by side, to accept into the page or discard. Its
 *  keys stand in the bar (*tools*), as a review's do. */
export function RevisionView({ repo, id, tools }: { repo: string; id: string; tools: HTMLElement | null }) {
  const { data, call, refreshDocs, reload, go } = useStore();
  const d = data[repo];
  const revision = d?.revisions?.find((r) => r.id === id);
  const [busy, setBusy] = useState(false);
  if (!revision)
    return (
      <div className="empty-state">
        <h2>This proposal is no longer here</h2>
        <p>It was put on the page or discarded since.</p>
      </div>
    );
  const who = agentName(revision.agent);
  const decide = async (decision: "accept" | "reject") => {
    const path = repoPath(d, `/revisions/${revision.id}/${decision}`);
    if (!path) return;
    setBusy(true);
    try {
      await call(repo, "POST", path);
      await refreshDocs(repo);
      if (decision === "accept") {
        await reload(repo);
        toast("The page now has the new paragraph.");
        go({ kind: "page", repo, page: revision.page });
      } else {
        toast("Proposal discarded. The page is unchanged.");
      }
    } catch (error) {
      toast.error(message(error));
    } finally {
      setBusy(false);
    }
  };
  const need =
    revision.status === "needs_review"
      ? "needs"
      : revision.status === "working"
        ? "working"
        : revision.status === "failed"
          ? "failed"
          : "done";
  return (
    <section className="review review-page revision" aria-label="Improve this passage">
      <div className="review-head">
        <div className="note-who">
          <StatusMark status={need} />
          Wiki · {revision.page_title} · you commented {agoSaid(new Date(revision.created * 1000).toISOString())}
        </div>
        <h1 className="review-title">
          Improve this passage. <span className="two-tone">“{revision.quote.slice(0, 80)}”</span>
        </h1>
        <blockquote className="doc-quote">{revision.comment}</blockquote>
        {revision.status === "working" && (
          <p className="review-sub" role="status">
            {who} is reading the passage and the code it cites.
          </p>
        )}
        {revision.status === "failed" && (
          <p className="review-sub review-failed" role="status">
            {revision.error || `${who} could not finish.`}
          </p>
        )}
        {revision.replacement && revision.summary && <p className="review-sub">{revision.summary}</p>}
        {revision.status === "applied" && <p className="review-sub">Applied to the page.</p>}
        {revision.status === "rejected" && <p className="review-sub">Discarded. The page is unchanged.</p>}
      </div>
      {tools &&
        revision.status === "needs_review" &&
        createPortal(
          <div className="tv-actions">
            <Button size="sm" disabled={busy} onClick={() => void decide("accept")}>
              Use the new paragraph
            </Button>
            <Button variant="ghost" size="sm" disabled={busy} title="The page stays as it is" onClick={() => void decide("reject")}>
              Discard
            </Button>
          </div>,
          tools,
        )}
      {revision.replacement && (
        <div className="revision-pair">
          <section>
            <h2>Now</h2>
            <div className="article revision-old">
              <Markdown text={revision.original} />
            </div>
          </section>
          <section>
            <h2>Proposed by {who}</h2>
            <div className="article revision-new">
              <Markdown text={revision.replacement} />
            </div>
          </section>
        </div>
      )}
    </section>
  );
}
