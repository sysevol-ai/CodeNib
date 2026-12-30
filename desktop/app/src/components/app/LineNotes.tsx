// Comments on the lines of a change, wherever its diff is shown: written under
// the line, sent together, and answered where they stand.

import { X } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Kbd } from "@/components/ui/kbd";
import { message } from "@/lib/backend";
import { followUp, sendLater, useWaiting } from "@/lib/followUp";
import {
  commentsMessage,
  commentsOf,
  dropKept,
  keepComment,
  markSent,
  numbered,
  placeComments,
  saveComment,
  toSend,
  useKeptComments,
  type LineComment,
} from "@/lib/lineComments";
import { agentName, type Annotation, type Task } from "@/lib/model";
import { repoPath, useStore } from "@/lib/store";
import { cn } from "@/lib/utils";
import { Markdown } from "./markdown";
import type { Hunk } from "./ReviewView";

const NO_NOTES: Annotation[] = [];

/** A comment on a line of the change: to be sent, or what was asked there. */
function CommentCard({ c, gone, onFollow, onDrop }: { c: LineComment; gone?: boolean; onFollow?: () => void; onDrop: () => void }) {
  return (
    <span className={cn("rv-note", !toSend(c) && "is-sent")}>
      <span className="rv-note-text">
        {gone && <span className="rv-note-line mono">{c.line.trim()}</span>}
        {c.words}
        {c.answer && (
          <span className="rv-answer note-md">
            <Markdown text={c.answer} />
          </span>
        )}
      </span>
      {c.state === "failed" && <span className="rv-note-state">Not answered</span>}
      {c.state === "sent" && <span className="rv-note-state">Sent</span>}
      {c.state === "answered" && !c.answer && (
        <button type="button" className="rv-note-state rv-note-follow" onClick={onFollow}>
          Answered in the conversation
        </button>
      )}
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
  beside,
}: {
  repo: string;
  task: Task | undefined;
  hunks: Hunk[];
  /** Its conversation is on screen too. */
  beside?: boolean;
}) {
  const { data, call, refreshNotes, go } = useStore();
  const d = data[repo];
  const taskId = task?.id ?? "";
  const status = task?.status;
  const canComment = task?.kind === "change" && !!task.worktree && (status === "needs_review" || status === "running");
  const [busy, setBusy] = useState(false);
  // Comments stay on their lines, to go to the agent together.
  const annotations = d?.notes?.annotations ?? NO_NOTES;
  const kept = useKeptComments(taskId);
  const waiting = useWaiting(repo, taskId);
  const [going, setGoing] = useState<string[]>([]);
  const [dropped, setDropped] = useState<string[]>([]);
  const comments = useMemo(() => {
    const away = new Set([...going, ...(waiting?.parts.flatMap((p) => p.comments ?? []) ?? [])]);
    return commentsOf(taskId, annotations, kept, away, status === "running").filter((c) => !dropped.includes(c.id));
  }, [taskId, annotations, kept, waiting, going, dropped, status]);
  // One among the notes is kept there.
  useEffect(() => {
    const ids = annotations.filter((a) => a.kind === "comment" && a.task === taskId).map((a) => a.id);
    dropKept(taskId, ids);
  }, [annotations, kept, taskId]);
  const [writing, setWriting] = useState("");
  const drafts = comments.filter(toSend);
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
  const follow = () => go({ kind: "task", repo, task: taskId });
  const notesAt = repoPath(d, "/annotations");
  const save = (c: LineComment) =>
    notesAt ? saveComment(call, repo, notesAt, taskId, c.id) : Promise.reject(new Error("This project is not open yet"));
  const sendComments = async (list: LineComment[]) => {
    if (!task || busy || !list.length) return;
    setBusy(true);
    setGoing(list.map((c) => c.id));
    try {
      const tried = await Promise.allSettled(list.map((c) => (c.local ? save(c) : c.id)));
      const ids = tried.flatMap((t) => (t.status === "fulfilled" ? [t.value] : []));
      const refused = tried.find((t) => t.status === "rejected")?.reason;
      // An older CodeNib keeps no comments: the words go all the same, and are
      // answered in the conversation.
      if (refused && (ids.length || !/HTTP 422/.test(message(refused)))) throw refused;
      setGoing([...list.map((c) => c.id), ...ids]);
      const words = commentsMessage(list);
      const saved = refused ? undefined : ids;
      if (status === "running") sendLater(repo, taskId, words, saved);
      else await followUp(call, d, repo, task, words, saved);
      if (refused) markSent(taskId, list.map((c) => c.id));
      // Beside the conversation it is seen to arrive there.
      if (!beside)
        toast(`Sent to ${agentName(task.agent)}`, { action: { label: "Follow it", onClick: follow } });
      await refreshNotes(repo);
    } catch (e) {
      toast.error(message(e));
    } finally {
      setGoing([]);
      setBusy(false);
    }
  };
  const drop = async (c: LineComment) => {
    dropKept(taskId, [c.id]);
    if (c.local || !notesAt) return;
    setDropped((ids) => [...ids, c.id]);
    try {
      // What was asked and answered stays among the notes, closed.
      if (toSend(c)) await call(repo, "DELETE", `${notesAt}/${c.id}`);
      else await call(repo, "PATCH", `${notesAt}/${c.id}`, { status: "resolved" });
      await refreshNotes(repo);
    } catch (e) {
      setDropped((ids) => ids.filter((id) => id !== c.id));
      toast.error(message(e));
    }
  };
  const card = (c: LineComment, gone?: boolean) => <CommentCard key={c.id} c={c} gone={gone} onFollow={follow} onDrop={() => void drop(c)} />;

  const on = (hunk: Hunk) => ({
    onLine: canComment ? (_: unknown, i: number) => setWriting(`${hunk.id}:${i}`) : undefined,
    under: (i: number) => {
      const key = `${hunk.id}:${i}`;
      const here = comments.filter((c) => placed.get(c.id) === key);
      if (!here.length && writing !== key) return null;
      const keep = (words: string): LineComment => {
        const l = numbered(hunk.header, hunk.lines)[i];
        setWriting((was) => (was === key ? "" : was));
        const made: LineComment = { ...keepComment(taskId, { path: hunk.path, n: l.n, sign: l.sign, line: l.text }, words), state: "draft", local: true };
        // Until it is among the notes, and if it cannot be, it is kept here.
        void save(made).then(() => refreshNotes(repo)).catch(() => undefined);
        return made;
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
    const left = comments.filter((c) => c.path === path && !placed.has(c.id) && c.state !== "sent");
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
