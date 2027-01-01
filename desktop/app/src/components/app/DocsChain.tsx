// The repository's own docs and the generated pages, joined: a doc says
// which of its references no longer hold and offers the fix as a change; a
// generated page names the docs about its code, or that none covers it, and
// can become a doc itself. Docs are the skeleton; generated pages fill gaps.

import { FileText, FileWarning, FilePlus2, Hammer } from "lucide-react";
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

/** What a document names and, beside it or on the next line, where. */
function NameAndPlace({ of: b, kind }: { of: DocBreak; kind?: string }) {
  return (
    <span className="dh-line">
      <span>
        {kind && (
          <>
            <span className="dh-kind">{kind}</span>{" "}
          </>
        )}
        <code>{b.text}</code>
      </span>
      {!!b.doc_line && (
        <span className="dh-where">
          line {b.doc_line}
          {b.section ? ` in ${b.section}` : ""}
        </span>
      )}
    </span>
  );
}

/** On a design doc: the code it describes that is not built yet, each
 *  offered as a change for the agent to build as the section says. */
export function DesignPlanCallout({ repo, page }: { repo: string; page: Page }) {
  const { taskAgent } = useStore();
  const annotate = useAnnotate(repo);
  const [sent, setSent] = useState<Set<string>>(new Set());
  const planned = page.doc_health?.planned ?? [];
  if (!page.doc_health?.design || !planned.length) return null;
  const keyOf = (b: DocBreak) => `${b.text}:${b.doc_line ?? ""}`;
  const build = async (items: DocBreak[]) => {
    try {
      // One change for several: the agent builds them together, as one design.
      const request =
        items.length === 1
          ? items[0].request
          : `Build what this design describes and the repository lacks:\n${items.map((b) => `- \`${b.text}\` (${b.section ?? "this page"})`).join("\n")}`;
      await annotate("change", request, items.length === 1 ? items[0].anchor : { page: items[0].anchor.page });
      setSent((all) => {
        const next = new Set(all);
        items.forEach((b) => next.add(keyOf(b)));
        return next;
      });
      toast(`Sent to ${agentName(taskAgent)}. It builds in a worktree of its own; the change waits in the Inbox.`);
    } catch (e) {
      toast.error(message(e));
    }
  };
  const waiting = planned.filter((b) => !sent.has(keyOf(b)));
  return (
    <section className="doc-health design-plan" aria-label="Not built yet">
      <h2>
        <Hammer />
        {planned.length === 1 ? "One part of this design is" : `${planned.length} parts of this design are`} not built yet
        {waiting.length > 1 && (
          <Button size="sm" variant="outline" onClick={() => void build(waiting)}>
            Build {waiting.length === 2 ? "both" : `all ${waiting.length}`} with {agentName(taskAgent)}
          </Button>
        )}
      </h2>
      <ul>
        {planned.map((b) => {
          const key = keyOf(b);
          return (
            <li key={key}>
              <span className="dh-what">
                <NameAndPlace of={b} />
              </span>
              <Button
                size="sm"
                variant="outline"
                disabled={sent.has(key)}
                title={`${agentName(taskAgent)} builds it in a worktree of its own`}
                onClick={() => void build([b])}
              >
                {sent.has(key) ? "Sent" : waiting.length > 1 ? "Build" : `Build with ${agentName(taskAgent)}`}
              </Button>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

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
                <NameAndPlace of={b} kind={KIND_WORDS[b.kind] ?? b.kind} />
                {/* "No such file" has said it, unless it was looked for elsewhere. */}
                {!(b.kind === "path" && (b.file ?? b.text) === b.text) && <span className="dh-reason">{b.reason}</span>}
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
/** How many of the repository's docs a page names before "+N more". */
const SHOWN_DOCS = 3;

export function RelatedDocs({ repo, pageId }: { repo: string; pageId: string }) {
  const { data, go, view } = useStore();
  const [all, setAll] = useState(false);
  const tree = data[repo]?.tree;
  if (!tree) return null;
  const node = findPage(tree.pages, pageId);
  // The page's docs come ranked, the ones most about it first; docs placed in
  // this area follow.
  const byId = new Map((tree.docs ?? []).map((d) => [d.id, d]));
  const ranked = (node?.docs ?? []).flatMap((id) => (byId.has(id) ? [byId.get(id)!] : []));
  const docs = [...ranked, ...(tree.docs ?? []).filter((d) => d.area === pageId && !ranked.includes(d))];
  const undocumented = tree.coverage?.undocumented_areas.includes(pageId);
  if (!docs.length && !undocumented) return null;
  const shown = all ? docs : docs.slice(0, SHOWN_DOCS);
  return (
    <p className="related-docs">
      {docs.length > 0 ? (
        <>
          <FileText />
          <span>The project&apos;s own {docs.length === 1 ? "doc" : "docs"} on this:</span>
          {shown.map((d) => (
            <button
              key={d.id}
              type="button"
              className="cb-chip"
              onClick={() => go({ kind: "page", repo, page: d.id, checkout: viewCheckout(view) })}
            >
              {d.title}
            </button>
          ))}
          {docs.length > SHOWN_DOCS && (
            <button type="button" className="related-more" onClick={() => setAll(!all)}>
              {all ? "Fewer" : `+${docs.length - SHOWN_DOCS} more`}
            </button>
          )}
        </>
      ) : (
        <span className="related-none">No doc in the project covers this area yet.</span>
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

/** Ask the agent to write this generated page into the project's docs. */
export function PromoteButton({ repo, pageId }: { repo: string; pageId: string }) {
  const { data, call, go, taskAgent, refreshNotes } = useStore();
  const [busy, setBusy] = useState(false);
  const promote = async () => {
    const path = repoPath(data[repo], `/pages/${encodeURIComponent(pageId)}/promote`);
    if (!path || busy) return;
    setBusy(true);
    try {
      const r = await call<{ path: string; task: { id: string } | null; detail?: string }>(repo, "POST", path, {
        agent: taskAgent,
        send: true,
      });
      const task = r.task?.id;
      if (task)
        toast(`${agentName(taskAgent)} is writing ${r.path}. It waits in the Inbox for you to review.`, {
          action: { label: "Watch it", onClick: () => go({ kind: "task", repo, task }) },
        });
      else toast(`Saved as a draft for ${r.path}${r.detail ? `: ${r.detail}` : ""}.`);
      await refreshNotes(repo);
    } catch (e) {
      toast.error(message(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <button
      type="button"
      className="rail-link"
      disabled={busy}
      title="Have your agent write this page into the project's docs, for you to review"
      onClick={() => void promote()}
    >
      <FilePlus2 />
      Make it a project doc
    </button>
  );
}
