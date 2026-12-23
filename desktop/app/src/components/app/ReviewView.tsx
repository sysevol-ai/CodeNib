import { isSeen, markReviewed, markSeen, seenFiles } from "@/lib/reviewed";
import { Check, ChevronRight, Copy, MessageCircleQuestion, MessageSquareText, X } from "lucide-react";
import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import {
  ContextMenu,
  ContextMenuContent,
  ContextMenuItem,
  ContextMenuSeparator,
  ContextMenuShortcut,
  ContextMenuTrigger,
} from "@/components/ui/context-menu";
import { Kbd } from "@/components/ui/kbd";
import { backend, message } from "@/lib/backend";
import { followUp, sendLater } from "@/lib/followUp";
import {
  addComment,
  answersOf,
  type Answer,
  commentsMessage,
  dropComment,
  markSent,
  placeComments,
  useLineComments,
  type LineComment,
} from "@/lib/lineComments";
import { agentName, isDocPage, mergedNote, ago, taskNeed, taskTitle, type TaskEvent } from "@/lib/model";
import { mergeTarget } from "@/lib/places";
import { repoPath, useStore } from "@/lib/store";
import { cn } from "@/lib/utils";
import { seekStep } from "@/lib/wrote";
import { CodeLine } from "./CodeLines";
import { Markdown } from "./markdown";
import { StatusMark } from "./StatusMark";

export interface Hunk {
  id: string;
  path: string;
  header: string;
  added: number;
  deleted: number;
  state: "open" | "accepted" | "rejected";
  lines: string[];
}

/** Line numbers on the new side, from the hunk header's +start. */
function numbered(header: string, lines: string[]) {
  let n = Number(/\+(\d+)/.exec(header)?.[1] ?? "0");
  return lines.map((line) => {
    const sign = line[0] === "+" || line[0] === "-" ? line[0] : " ";
    const shown = sign === "-" ? "" : String(n);
    if (sign !== "-") n += 1;
    return { sign, text: line.slice(1), n: shown };
  });
}

export interface DiffLine {
  path: string;
  /** The line's number on the new side; empty for a removed line. */
  n: string;
  sign: string;
  text: string;
}

/** One hunk as a diff, numbered on the new side. With onLine, a line's
 *  number is a button that comments on that line. */
export function HunkDiff({
  hunk,
  onLine,
  under,
  bare,
}: {
  hunk: Pick<Hunk, "header" | "lines" | "path">;
  onLine?: (line: DiffLine, index: number) => void;
  /** What stands under a line, such as a comment on it. */
  under?: (index: number) => React.ReactNode;
  /** Its header is shown elsewhere. */
  bare?: boolean;
}) {
  return (
    <pre className="diff">
      <code>
        {!bare && (
          <span className="diff-row is-meta">
            <span className="diff-n" aria-hidden="true" />
            <span className="diff-sign" aria-hidden="true" />
            <span className="diff-t">{hunk.header}</span>
          </span>
        )}
        {numbered(hunk.header, hunk.lines).map((l, i) => (
          <Fragment key={i}>
          <span className={cn("diff-row", l.sign === "+" && "is-add", l.sign === "-" && "is-del")}>
            {onLine ? (
              <button
                type="button"
                className="diff-n diff-n-pick"
                title={l.n ? `Comment on line ${l.n}` : "Comment on this removed line"}
                aria-label={l.n ? `Comment on line ${l.n}` : "Comment on this removed line"}
                onClick={() => onLine({ path: hunk.path, ...l }, i)}
              >
                {l.n}
              </button>
            ) : (
              <span className="diff-n" aria-hidden="true">
                {l.n}
              </span>
            )}
            <span className="diff-sign" aria-hidden="true">
              {l.sign === " " ? "" : l.sign}
            </span>
            <span className="diff-t">
              <CodeLine text={l.text} lang={hunk.path} />
            </span>
          </span>
          {under?.(i)}
          </Fragment>
        ))}
      </code>
    </pre>
  );
}

/** A comment on a line of the change: to be sent, or what was asked there. */
function CommentCard({ c, gone, answer, onFollow, onDrop }: { c: LineComment; gone?: boolean; answer?: Answer; onFollow?: () => void; onDrop: () => void }) {
  return (
    <span className={cn("rv-note", c.sent && "is-sent")}>
      <span className="rv-note-text">
        {gone && <span className="rv-note-line mono">{c.line.trim()}</span>}
        {c.words}
        {answer?.text && (
          <span className="rv-answer note-md">
            <Markdown text={answer.text} />
          </span>
        )}
      </span>
      {c.sent &&
        (answer && !answer.text ? (
          <button type="button" className="rv-note-state rv-note-follow" onClick={onFollow}>
            Answered in the conversation
          </button>
        ) : (
          !answer && <span className="rv-note-state">Sent</span>
        ))}
      <button type="button" className="rv-note-x" aria-label="Delete the comment" title="Delete the comment" onClick={onDrop}>
        <X />
      </button>
    </span>
  );
}

/** Where a comment is written: ↩, or going elsewhere, keeps it; ⌘↩ sends it
 *  with the others; Esc drops it. */
function CommentBox({ onKeep, onSend, onClose }: { onKeep: (words: string) => void; onSend: (words: string) => void; onClose: () => void }) {
  const [words, setWords] = useState("");
  const done = useRef(false);
  const end = (how: () => void) => {
    if (done.current) return;
    done.current = true;
    how();
  };
  return (
    <span className="rv-note is-open">
      <textarea
        autoFocus
        rows={2}
        value={words}
        placeholder="Say what to change here"
        aria-label="Comment on this line"
        onChange={(e) => setWords(e.target.value)}
        onBlur={() => {
          // Another window in front is not going elsewhere.
          if (words.trim() && document.hasFocus()) end(() => onKeep(words.trim()));
        }}
        onKeyDown={(e) => {
          if (e.key === "Escape") {
            e.stopPropagation();
            end(onClose);
          }
          if (e.key !== "Enter" || e.shiftKey || e.nativeEvent.isComposing) return;
          e.preventDefault();
          if (!words.trim()) return;
          end(() => (e.metaKey || e.ctrlKey ? onSend : onKeep)(words.trim()));
        }}
      />
      <span className="rv-note-keys">
        <span>
          <Kbd>↩</Kbd> keep
        </span>
        <span>
          <Kbd>⌘↩</Kbd> send
        </span>
      </span>
    </span>
  );
}

/** Review a change hunk by hunk: a to apply, x to discard, right-click for more. */
export function ReviewView({
  repo,
  taskId,
  tools,
}: {
  repo: string;
  taskId: string;
  /** The title bar's place for what can be done with the whole change. */
  tools: HTMLElement | null;
}) {
  const { data, call, refreshNotes, go, repos, checkouts, refreshCheckouts, restart } = useStore();
  const d = data[repo];
  const [hunks, setHunks] = useState<Hunk[] | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const annotations = d?.notes?.annotations ?? [];
  // Opening the review makes merging the task's main action.
  useEffect(() => markReviewed(taskId), [taskId]);
  const task = d?.notes?.tasks.find((t) => t.id === taskId);
  const asked = annotations.find((a) => task?.inputs.includes(a.id));
  const summary = annotations.find((a) => a.kind === "summary" && a.task === taskId);
  const base = repoPath(d, `/tasks/${taskId}`);

  const load = useCallback(async () => {
    if (!base) return;
    try {
      const review = await call<{ hunks: Hunk[] }>(repo, "GET", `${base}/diff`);
      setHunks(review.hunks);
    } catch (e) {
      setError(message(e));
    }
  }, [base, call, repo]);

  // While the agent works the change is read as it grows; it is decided on
  // once the agent is done.
  const status = task?.status;
  const settled = status === "needs_review";
  useEffect(() => {
    void load();
    if (status !== "running") return;
    const timer = window.setInterval(() => void load(), 5000);
    return () => window.clearInterval(timer);
  }, [load, status]);

  const decide = useCallback(
    async (decision: "accept" | "reject", ids: string[]) => {
      if (!base || busy) return;
      setBusy(true);
      try {
        await call(repo, "POST", `${base}/${decision}`, { hunks: ids });
        const where = repos.find((r) => r.path === repo)?.name ?? "the repository";
        toast(decision === "accept" ? `Applied to ${where}` : "Discarded", {
          description: ids.length === 1 ? hunks?.find((h) => h.id === ids[0])?.path : `${ids.length} hunks`,
        });
        await Promise.all([load(), refreshNotes(repo)]);
      } catch (e) {
        toast.error(message(e));
      } finally {
        setBusy(false);
      }
    },
    [base, busy, call, repo, repos, hunks, load, refreshNotes],
  );

  const worktree = checkouts[repo]?.find((c) => c.task && c.task === taskId.toUpperCase());
  const target = mergeTarget(repo, asked?.on.at, checkouts[repo]);
  const commits = task?.diff?.commits?.length ?? 0;
  // The whole change at once: merged on its branch, or pushed for review.
  const finish = useCallback(
    async (mode: "merge" | "pull_request") => {
      if (!base || busy) return;
      setBusy(true);
      try {
        const r = await call<{ pull_request?: string }>(repo, "POST", `${base}/accept`, { mode });
        if (mode === "pull_request" && r?.pull_request) void backend.openExternal(r.pull_request);
        toast(mode === "merge" ? mergedNote(task, target) : "Pushed the branch");
        await Promise.all([load(), refreshNotes(repo), refreshCheckouts(repo)]);
        // A Wiki opened on a design before its code indexes only the docs; once
        // a merge brings code, start it again so it can be searched.
        // One into another worktree brings the Wiki none.
        const code = (hunks ?? []).some((h) => !/\.(md|mdx|markdown|rst|txt)$/i.test(h.path));
        if (mode === "merge" && code && !asked?.on.at && !d?.info?.capabilities?.symbol_navigation) {
          toast("Code arrived: indexing it");
          await restart(repo);
        }
      } catch (e) {
        toast.error(message(e));
      } finally {
        setBusy(false);
      }
    },
    [base, busy, call, repo, target, asked, load, refreshNotes, refreshCheckouts, d, hunks, restart],
  );

  // One card per file. A file marked as seen folds to its name.
  const files = useMemo(() => {
    const by = new Map<string, Hunk[]>();
    for (const h of hunks ?? []) by.set(h.path, [...(by.get(h.path) ?? []), h]);
    return [...by].map(([path, own]) => ({ path, own, lines: own.flatMap((h) => h.lines) }));
  }, [hunks]);
  const [seen, setSeen] = useState(() => seenFiles(taskId));
  useEffect(() => setSeen(seenFiles(taskId)), [taskId]);
  const see = useCallback(
    (f: { path: string; lines: string[] }, yes: boolean) => setSeen(markSeen(taskId, f.path, f.lines, yes)),
    [taskId],
  );
  const unseen = files.filter((f) => !isSeen(seen, f.path, f.lines));
  // Comments stay on their lines, to go to the agent together.
  const comments = useLineComments(taskId);
  const [writing, setWriting] = useState("");
  const drafts = comments.filter((c) => !c.sent);
  const canComment = task?.kind === "change" && !!task.worktree && (settled || status === "running");
  const placed = useMemo(() => {
    const all = new Map<string, string>();
    for (const f of files) {
      const rows = f.own.flatMap((h) =>
        numbered(h.header, h.lines).map((l, i) => ({ key: `${h.id}:${i}`, n: l.n, sign: l.sign, line: l.text })),
      );
      placeComments(comments.filter((c) => c.path === f.path), rows).forEach((key, id) => all.set(id, key));
    }
    return all;
  }, [comments, files]);
  // The agent's answers stand under what they answer. Read once it rests.
  const awaited = comments.some((c) => c.sent);
  const [events, setEvents] = useState<TaskEvent[]>([]);
  useEffect(() => {
    if (!base || !awaited || status === "running") return;
    let alive = true;
    void (async () => {
      const all: TaskEvent[] = [];
      for (let after = 0, page = 0; page < 20; page++) {
        const r = await call<{ events: TaskEvent[]; next?: number; more?: boolean }>(repo, "GET", `${base}/events?after=${after}`);
        all.push(...r.events);
        after = r.next ?? r.events[r.events.length - 1]?.seq ?? after;
        if (!r.more || !r.events.length) break;
      }
      if (alive) setEvents(all);
    })().catch(() => undefined); // the conversation still has them
    return () => void (alive = false);
  }, [awaited, base, call, repo, status]);
  const answers = useMemo(() => answersOf(events, comments, status === "running"), [events, comments, status]);
  const follow = () => go({ kind: "task", repo, task: taskId });
  const sendComments = async (list: LineComment[]) => {
    if (!task || busy || !list.length) return;
    const words = commentsMessage(list);
    const ids = list.map((c) => c.id);
    setBusy(true);
    markSent(taskId, ids);
    try {
      if (status === "running") sendLater(repo, taskId, words);
      else await followUp(call, d, repo, task, words);
      toast(`Sent to ${agentName(task.agent)}`, {
        action: { label: "Follow it", onClick: () => go({ kind: "task", repo, task: taskId }) },
      });
      await refreshNotes(repo);
    } catch (e) {
      markSent(taskId, ids, false);
      toast.error(message(e));
    } finally {
      setBusy(false);
    }
  };

  // The keys act on the first open hunk that can be read.
  const next = unseen.flatMap((f) => f.own).find((h) => h.state === "open");

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement;
      if (target.closest("input, textarea, [contenteditable]") || e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === "v" && unseen[0]) see(unseen[0], true);
      if (!next || !settled) return;
      if (e.key === "a") void decide("accept", [next.id]);
      if (e.key === "x") void decide("reject", [next.id]);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [decide, next, see, settled, unseen]);

  if (error) {
    return (
      <div className="empty-state">
        <h2>This change did not open</h2>
        <p>{error}</p>
      </div>
    );
  }

  // What can be decided on: nothing yet while the agent works.
  const open = settled ? (hunks?.filter((h) => h.state === "open") ?? []) : [];
  // Design pages whose planned files this change wrote.
  const designs = (task?.diff?.pages ?? []).filter((p) => p.builds?.length && isDocPage(p.id));
  // Nothing decided yet: the change can still go in as one.
  const whole =
    !!task?.worktree && task.status === "needs_review" && !!hunks?.length && open.length === hunks.length;
  return (
    <section className="review review-page" aria-label="Review the change">
      <div className="review-head">
        <div className="note-who">
          {task && <StatusMark status={taskNeed(task, annotations)} />}
          Change · you asked {asked ? (ago(asked.created) === "now" ? "just now" : `${ago(asked.created)} ago`) : ""}
        </div>
        <h2 className="review-title">{task ? taskTitle(task, annotations) : "A change"}</h2>
        <p className="review-sub">
          {agentName(task?.agent)} changed {files.length} {files.length === 1 ? "file" : "files"} in a separate worktree. Your working
          tree stays as it is until you apply.
          {isDocPage(asked?.on.page) && (
            <>
              {" "}
              <button
                type="button"
                className="sb-link"
                onClick={() => go({ kind: "page", repo, page: asked?.on.page ?? "" })}
              >
                Open the page it was asked on
              </button>
            </>
          )}
        </p>
        {designs.length > 0 && (
          <p className="review-sub review-builds">
            Builds what {designs.length === 1 ? "the design" : "the designs"}{" "}
            {designs.map((p, index) => (
              <span key={p.id}>
                {index > 0 && (index === designs.length - 1 ? " and " : ", ")}
                <button type="button" className="sb-link" onClick={() => go({ kind: "page", repo, page: p.id })}>
                  {p.title || p.id}
                </button>
              </span>
            ))}{" "}
            {designs.length === 1 ? "plans" : "plan"}: {[...new Set(designs.flatMap((p) => p.builds ?? []))].map((f, index) => (
              <span key={f}>
                {index > 0 && ", "}
                <code>{f}</code>
              </span>
            ))}
            .
          </p>
        )}
        {summary && (
          <div className="note-text note-md review-summary">
            <Markdown text={summary.text} />
          </div>
        )}
        {tools && (whole || open.length > 1) && createPortal(
          <div className="tv-actions">
            {whole && (
              // With comments to send, sending them is the main thing to do.
              <Button variant={drafts.length ? "outline" : "default"} size="sm" disabled={busy} title={`Everything goes into ${target ?? "the main checkout"}`} onClick={() => void finish("merge")}>
                {commits ? `Add to ${target ?? "main"}` : "Merge"}
              </Button>
            )}
            {whole && (
              <Button variant="outline" size="sm" disabled={busy} title="Push the branch and open a pull request" onClick={() => void finish("pull_request")}>
                Pull request
              </Button>
            )}
            {open.length > 1 && (
              <Button
                variant={whole ? "outline" : "default"}
                size="sm"
                disabled={busy}
                onClick={() => void decide("accept", open.map((h) => h.id))}
              >
                {whole ? "Apply all" : `Apply the rest (${open.length})`}
              </Button>
            )}
            {open.length > 1 && (
              <Button variant="ghost" size="sm" disabled={busy} onClick={() => void decide("reject", open.map((h) => h.id))}>
                {whole ? "Discard all" : "Discard the rest"}
              </Button>
            )}
            {whole && worktree && (
              <Button variant="ghost" size="sm" onClick={() => go({ kind: "page", repo, page: "", checkout: worktree.key })}>
                Worktree
              </Button>
            )}
          </div>,
          tools,
        )}
      </div>

      {hunks === null && <p className="empty-wait">Reading the change…</p>}
      {hunks?.length === 0 && <p className="empty-wait">This task changed no code.</p>}
      {files.length > 1 && (
        <p className="rv-count">
          {files.length - unseen.length} of {files.length} files seen
          {unseen.length > 0 && (
            <span>
              <Kbd>v</Kbd> marks the next one
            </span>
          )}
        </p>
      )}
      {files.map((file) => {
        const done = isSeen(seen, file.path, file.lines);
        return (
          <section key={file.path} className={cn("hunk rv-file", done && "is-seen")} aria-label={file.path}>
            <div className="hunk-head">
              <button
                type="button"
                className="rv-name"
                aria-expanded={!done}
                title={done ? "Show its changes" : "Fold it as seen"}
                onClick={() => see(file, !done)}
              >
                <ChevronRight aria-hidden="true" />
                <span className="mono hunk-file">{file.path}</span>
              </button>
              <span className="rv-sum">
                <span className="is-add">+{file.own.reduce((n, h) => n + h.added, 0)}</span>{" "}
                <span className="is-del">−{file.own.reduce((n, h) => n + h.deleted, 0)}</span>
              </span>
              <label className="rv-seen">
                <input type="checkbox" checked={done} onChange={(e) => see(file, e.target.checked)} />
                Seen
              </label>
            </div>
            {!done &&
              file.own.map((hunk, index) => (
              <ContextMenu key={hunk.id}>
                <ContextMenuTrigger asChild>
                  <div
                    tabIndex={0}
                    className={cn("rv-hunk", hunk.state === "accepted" && "is-applied", hunk.state === "rejected" && "is-discarded")}
                    aria-label={`Hunk ${index + 1} of ${file.own.length} in ${hunk.path}`}
                  >
                    <div className="rv-hunk-head">
                      <span className="mono rv-at">{hunk.header}</span>
                      <span className="hunk-acts">
                        <Button
                          variant="ghost"
                          size="icon-xs"
                          className="hunk-why"
                          aria-label="Show where the agent wrote this"
                          title="Show where the agent wrote this"
                          onClick={() => {
                            seekStep(taskId, { path: hunk.path, lines: hunk.lines });
                            go({ kind: "task", repo, task: taskId });
                          }}
                        >
                          <MessageSquareText />
                        </Button>
                        {hunk.state === "open" && !settled ? null : hunk.state === "open" ? (
                          <>
                            <Button variant="ghost" size="sm" disabled={busy} onClick={() => void decide("reject", [hunk.id])}>
                              <X />
                              Discard {hunk === next && <Kbd>x</Kbd>}
                            </Button>
                            <Button variant="ghost" size="sm" disabled={busy} onClick={() => void decide("accept", [hunk.id])}>
                              <Check />
                              Apply {hunk === next && <Kbd>a</Kbd>}
                            </Button>
                          </>
                        ) : (
                          <span className="hunk-done">{hunk.state === "accepted" ? "Applied" : "Discarded"}</span>
                        )}
                      </span>
                    </div>
                    <HunkDiff
                      hunk={hunk}
                      bare
                      onLine={canComment ? (_, i) => setWriting(`${hunk.id}:${i}`) : undefined}
                      under={(i) => {
                        const key = `${hunk.id}:${i}`;
                        const here = comments.filter((c) => placed.get(c.id) === key);
                        if (!here.length && writing !== key) return null;
                        const keep = (words: string) => {
                          const l = numbered(hunk.header, hunk.lines)[i];
                          setWriting((was) => (was === key ? "" : was));
                          return addComment(taskId, { path: hunk.path, n: l.n, sign: l.sign, line: l.text }, words);
                        };
                        return (
                          <span className="rv-notes">
                            {here.map((c) => (
                              <CommentCard key={c.id} c={c} answer={answers.get(c.id)} onFollow={follow} onDrop={() => dropComment(taskId, c.id)} />
                            ))}
                            {writing === key && canComment && (
                              <CommentBox
                                onKeep={keep}
                                onSend={(words) => void sendComments([...drafts, keep(words)])}
                                onClose={() => setWriting("")}
                              />
                            )}
                          </span>
                        );
                      }}
                    />
                  </div>
                </ContextMenuTrigger>
                <ContextMenuContent className="w-64">
                  <ContextMenuItem onSelect={() => void decide("accept", [hunk.id])} disabled={hunk.state !== "open" || !settled}>
                    <Check />
                    Apply this hunk
                    <ContextMenuShortcut>
                      <Kbd>a</Kbd>
                    </ContextMenuShortcut>
                  </ContextMenuItem>
                  <ContextMenuItem onSelect={() => void decide("reject", [hunk.id])} disabled={hunk.state !== "open" || !settled}>
                    <X />
                    Discard this hunk
                    <ContextMenuShortcut>
                      <Kbd>x</Kbd>
                    </ContextMenuShortcut>
                  </ContextMenuItem>
                  <ContextMenuSeparator />
                  <ContextMenuItem
                    onSelect={() =>
                      void navigator.clipboard
                        .writeText([hunk.header, ...hunk.lines].join("\n"))
                        .then(() => toast("Copied the hunk"))
                    }
                  >
                    <Copy />
                    Copy this hunk
                  </ContextMenuItem>
                  {isDocPage(asked?.on.page) && (
                    <ContextMenuItem onSelect={() => go({ kind: "page", repo, page: asked?.on.page ?? "" })}>
                      <MessageCircleQuestion />
                      Ask about it on its page
                    </ContextMenuItem>
                  )}
                </ContextMenuContent>
              </ContextMenu>
              ))}
            {!done && comments.some((c) => c.path === file.path && !placed.has(c.id) && (!c.sent || answers.has(c.id))) && (
              // Its line is no longer in the change; the words are not lost.
              <div className="rv-notes is-loose">
                {comments
                  .filter((c) => c.path === file.path && !placed.has(c.id) && (!c.sent || answers.has(c.id)))
                  .map((c) => (
                    <CommentCard key={c.id} c={c} gone answer={answers.get(c.id)} onFollow={follow} onDrop={() => dropComment(taskId, c.id)} />
                  ))}
              </div>
            )}
          </section>
        );
      })}
      {drafts.length > 0 && canComment && (
        <div className="rv-send">
          <span>
            {drafts.length} {drafts.length === 1 ? "comment" : "comments"} to send
          </span>
          <Button size="sm" disabled={busy} onClick={() => void sendComments(drafts)}>
            Send to {agentName(task?.agent)}
          </Button>
        </div>
      )}
    </section>
  );
}
