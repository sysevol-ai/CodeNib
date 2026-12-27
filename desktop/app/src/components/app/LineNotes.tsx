// Comments on the lines of a change, wherever its diff is shown: written under
// the line, sent together, and answered where they stand.

import { ownSteps } from "@/lib/subagents";
import { X } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Kbd } from "@/components/ui/kbd";
import { message } from "@/lib/backend";
import { followUp, sendLater } from "@/lib/followUp";
import {
  addComment,
  answersOf,
  commentsMessage,
  dropComment,
  markSent,
  numbered,
  placeComments,
  useLineComments,
  type Answer,
  type LineComment,
} from "@/lib/lineComments";
import { agentName, type Task, type TaskEvent } from "@/lib/model";
import { repoPath, useStore } from "@/lib/store";
import { cn } from "@/lib/utils";
import { Markdown } from "./markdown";
import type { Hunk } from "./ReviewView";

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

/** What a diff needs to take comments: `on` a hunk's lines, `loose` for those
 *  whose line is gone, and the `bar` that sends them. */
export function useLineNotes({
  repo,
  task,
  hunks,
  steps,
}: {
  repo: string;
  task: Task | undefined;
  hunks: Hunk[];
  /** The task's steps, where its conversation is on screen too. */
  steps?: TaskEvent[];
}) {
  const { data, call, refreshNotes, go } = useStore();
  const d = data[repo];
  const taskId = task?.id ?? "";
  const status = task?.status;
  const base = task && repoPath(d, `/tasks/${taskId}`);
  const canComment = task?.kind === "change" && !!task.worktree && (status === "needs_review" || status === "running");
  const [busy, setBusy] = useState(false);
  // Comments stay on their lines, to go to the agent together.
  const comments = useLineComments(taskId);
  const [writing, setWriting] = useState("");
  const drafts = comments.filter((c) => !c.sent);
  const placed = useMemo(() => {
    const rows = new Map<string, { key: string; n: string; sign: string; line: string }[]>();
    for (const h of hunks) {
      const own = numbered(h.header, h.lines).map((l, i) => ({ key: `${h.id}:${i}`, n: l.n, sign: l.sign, line: l.text }));
      rows.set(h.path, [...(rows.get(h.path) ?? []), ...own]);
    }
    const all = new Map<string, string>();
    for (const [path, own] of rows)
      placeComments(comments.filter((c) => c.path === path), own).forEach((key, id) => all.set(id, key));
    return all;
  }, [comments, hunks]);
  // The agent's answers stand under what they answer. Read once it rests.
  const awaited = comments.some((c) => c.sent);
  const [read, setEvents] = useState<TaskEvent[]>([]);
  const events = steps ?? read;
  const beside = !!steps;
  useEffect(() => {
    if (beside || !base || !awaited || status === "running") return;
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
  }, [beside, awaited, base, call, repo, status]);
  const answers = useMemo(() => answersOf(ownSteps(events), comments, status === "running"), [events, comments, status]);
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
      // Beside the conversation it is seen to arrive there.
      if (!beside)
        toast(`Sent to ${agentName(task.agent)}`, { action: { label: "Follow it", onClick: follow } });
      await refreshNotes(repo);
    } catch (e) {
      markSent(taskId, ids, false);
      toast.error(message(e));
    } finally {
      setBusy(false);
    }
  };
  const card = (c: LineComment, gone?: boolean) => (
    <CommentCard key={c.id} c={c} gone={gone} answer={answers.get(c.id)} onFollow={follow} onDrop={() => dropComment(taskId, c.id)} />
  );

  const on = (hunk: Hunk) => ({
    onLine: canComment ? (_: unknown, i: number) => setWriting(`${hunk.id}:${i}`) : undefined,
    under: (i: number) => {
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
          {here.map((c) => card(c))}
          {writing === key && canComment && (
            <CommentBox
              onKeep={keep}
              onSend={(words) => void sendComments([...drafts, keep(words)])}
              onClose={() => setWriting("")}
            />
          )}
        </span>
      );
    },
  });

  // Its line is no longer in the change; the words are not lost.
  const loose = (path: string) => {
    const left = comments.filter((c) => c.path === path && !placed.has(c.id) && (!c.sent || answers.has(c.id)));
    return left.length > 0 && <div className="rv-notes is-loose">{left.map((c) => card(c, true))}</div>;
  };

  const bar = drafts.length > 0 && canComment && (
    <div className="rv-send">
      <span>
        {drafts.length} {drafts.length === 1 ? "comment" : "comments"} to send
      </span>
      <Button size="sm" disabled={busy} onClick={() => void sendComments(drafts)}>
        Send to {agentName(task?.agent)}
      </Button>
    </div>
  );
  return { on, loose, bar, drafts: drafts.length };
}
