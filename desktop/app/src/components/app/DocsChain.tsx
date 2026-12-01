// The repository's own docs and the generated pages, joined: a doc says
// which of its references no longer hold and offers the fix as a change; a
// generated page names the docs about its code, or that none covers it, and
// can become a doc itself. Docs are the skeleton; generated pages fill gaps.

import { FileText, FileWarning, FilePlus2 } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { message } from "@/lib/backend";
import { agentName, type DocBreak, type Page } from "@/lib/model";
import { repoPath, useStore, viewCheckout } from "@/lib/store";
import { useAnnotate } from "./WikiView";

const KIND_WORDS: Record<DocBreak["kind"], string> = {
  path: "No such file",
  member: "No such name",
  link: "Broken link",
};

/** On a repository doc: references to code that no longer exist. */
export function DocHealthCallout({ repo, page }: { repo: string; page: Page }) {
  const { taskAgent } = useStore();
  const annotate = useAnnotate(repo);
  const [sent, setSent] = useState<Set<string>>(new Set());
  const broken = page.doc_health?.broken ?? [];
  if (!broken.length) return null;
  const fix = async (b: DocBreak) => {
    const key = `${b.text}:${b.doc_line ?? ""}`;
    try {
      await annotate("change", b.request, b.anchor);
      setSent((all) => new Set(all).add(key));
      toast(`Sent to ${agentName(taskAgent)}. The fix waits in the Inbox, in a worktree of its own.`);
    } catch (e) {
      toast.error(message(e));
    }
  };
  return (
    <section className="doc-health" aria-label="References that no longer hold">
      <h2>
        <FileWarning />
        {broken.length === 1 ? "One reference here" : `${broken.length} references here`} no longer{" "}
        {broken.length === 1 ? "holds" : "hold"}
      </h2>
      <ul>
        {broken.map((b) => {
          const key = `${b.text}:${b.doc_line ?? ""}`;
          return (
            <li key={key}>
              <span className="dh-what">
                <span className="dh-kind">{KIND_WORDS[b.kind] ?? b.kind}</span> <code>{b.text}</code>
                {b.doc_line ? <span className="dh-where"> · line {b.doc_line}{b.section ? ` in ${b.section}` : ""}</span> : null}
                <span className="dh-reason">{b.reason}</span>
              </span>
              <Button size="sm" variant="outline" disabled={sent.has(key)} onClick={() => void fix(b)}>
                {sent.has(key) ? "Sent" : `Fix with ${agentName(taskAgent)}`}
              </Button>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

/** On a generated page: the repository docs about the same code. */
export function RelatedDocs({ repo, pageId }: { repo: string; pageId: string }) {
  const { data, go, view } = useStore();
  const tree = data[repo]?.tree;
  if (!tree) return null;
  const node = findPage(tree.pages, pageId);
  const docs = (tree.docs ?? []).filter((d) => node?.docs?.includes(d.id) || d.area === pageId);
  const undocumented = tree.coverage?.undocumented_areas.includes(pageId);
  if (!docs.length && !undocumented) return null;
  return (
    <p className="related-docs">
      {docs.length > 0 ? (
        <>
          <FileText />
          <span>The repository&apos;s own {docs.length === 1 ? "doc" : "docs"} on this:</span>
          {docs.map((d) => (
            <button
              key={d.id}
              type="button"
              className="cb-chip"
              onClick={() => go({ kind: "page", repo, page: d.id, checkout: viewCheckout(view) })}
            >
              {d.title}
            </button>
          ))}
        </>
      ) : (
        <span className="related-none">No doc in the repository covers this area yet.</span>
      )}
    </p>
  );
}

function findPage(pages: { id: string; docs?: string[]; children?: unknown[] }[], id: string): { id: string; docs?: string[] } | null {
  for (const p of pages) {
    if (p.id === id) return p;
    const inner = findPage((p.children ?? []) as typeof pages, id);
    if (inner) return inner;
  }
  return null;
}

/** Ask the agent to write this generated page into the repository's docs. */
export function PromoteButton({ repo, pageId }: { repo: string; pageId: string }) {
  const { data, call, taskAgent, refreshNotes } = useStore();
  const [busy, setBusy] = useState(false);
  const promote = async () => {
    const path = repoPath(data[repo], `/pages/${encodeURIComponent(pageId)}/promote`);
    if (!path || busy) return;
    setBusy(true);
    try {
      const r = await call<{ path: string; task: unknown; detail?: string }>(repo, "POST", path, {
        agent: taskAgent,
        send: true,
      });
      toast(
        r.task
          ? `${agentName(taskAgent)} is writing ${r.path}. It waits in the Inbox for you to review.`
          : `Saved as a draft for ${r.path}${r.detail ? `: ${r.detail}` : ""}.`,
      );
      await refreshNotes(repo);
    } catch (e) {
      toast.error(message(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Button size="sm" variant="outline" disabled={busy} onClick={() => void promote()}>
      <FilePlus2 />
      Make it a repository doc
    </Button>
  );
}
