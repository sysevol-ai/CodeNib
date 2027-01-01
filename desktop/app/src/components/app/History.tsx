// Why the code is the way it is: the past agent sessions that discussed a
// file, the commits that wrote it, and the sessions that ran in a worktree.
// Project memory finds them from the agents' own transcripts and git on the
// machine the Wiki runs on; nothing is summarised, every excerpt is quoted.

import { Bot, ChevronRight, GitCommitHorizontal, History as HistoryIcon, LoaderCircle } from "lucide-react";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { hostOf, message, pathOf } from "@/lib/backend";
import type { MemoryAnswer, MemoryCommit, MemoryRecord, MemorySession } from "@/lib/model";
import { cachedHistory, rememberHistory } from "@/lib/fileCache";
import { Markdown, Quoted } from "./markdown";
import { withPlace } from "@/lib/places";
import { repoPath, useStore } from "@/lib/store";

const SHOWN = 4;

/** "Dec 1", and "Dec 1, 2025" once it could be taken for a later one: in
 *  January last month's day needs no year. */
function day(iso: string): string {
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return "";
  const year = Math.abs(Date.now() - at.getTime()) < 300 * 86_400_000 ? undefined : "numeric";
  return at.toLocaleDateString(undefined, { month: "short", day: "numeric", year });
}

function folderName(path: string | null): string {
  return path ? (path.split("/").filter(Boolean).pop() ?? path) : "";
}

type Answer = MemoryAnswer | { status: "error"; error: string } | null;

/** Ask once, then again every few seconds while the index is being built; and
 *  once more when it is told to. */
function useMemory(repo: string, method: "GET" | "POST", rest: string | null, body?: unknown): [Answer, () => void] {
  const { data, call } = useStore();
  const path = rest ? repoPath(data[repo], rest) : null;
  const key = JSON.stringify(body ?? null);
  // A GET answered before (this session, or on hover) shows at once and is
  // asked again quietly.
  const kept = method === "GET" ? cachedHistory(repo, path) : undefined;
  const [answer, setAnswer] = useState<Answer>(kept ?? null);
  const [tries, setTries] = useState(0);
  useEffect(() => {
    const held = method === "GET" ? cachedHistory(repo, path) : undefined;
    setAnswer(held ?? null);
    if (!path) return;
    let live = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const ask = () =>
      call<MemoryAnswer>(repo, method, path, method === "POST" ? JSON.parse(key) : undefined)
        .then((a) => {
          if (!live) return;
          if (method === "GET") rememberHistory(repo, path, a);
          setAnswer(a);
          if (a.status === "building") timer = setTimeout(ask, 2500);
        })
        .catch((e) => live && !held && setAnswer({ status: "error", error: message(e) }));
    void ask();
    return () => {
      live = false;
      if (timer) clearTimeout(timer);
    };
  }, [repo, method, path, key, call, tries]);
  return [answer, () => setTries((n) => n + 1)];
}

function Waiting({ answer, what, onAgain }: { answer: Answer; what: string; onAgain: () => void }) {
  if (!answer || answer.status === "building")
    return (
      <p className="hist-note">
        <LoaderCircle className="status-spin" />
        {answer ? `Reading past agent sessions and commits for the first time… ${what}` : "Reading the history…"}
      </p>
    );
  if (answer.status === "off") return <p className="hist-note">Project memory is turned off (CODENIB_MEMORY=0).</p>;
  if (answer.status === "failed" || answer.status === "error")
    return (
      <div className="hist-note">
        Could not read the history: {(answer.error || "the index could not be built").replace(/\.$/, "")}.
        <Button variant="outline" size="sm" onClick={onAgain}>
          Try again
        </Button>
      </div>
    );
  return null;
}

/** A file's history: who discussed it with an agent, and which commits wrote it. */
const OPEN_KEY = "codenib.history-open";

/** A file's history: who discussed it with an agent, and which commits wrote
 *  it. One line until opened, the same while it is read, so the code below
 *  never moves when the history arrives. Open or shut is remembered. */
export function FileHistory({
  repo,
  file,
  at = "",
  bare = false,
  onCommit,
}: {
  repo: string;
  file: string;
  /** The worktree or branch whose commits these are. */
  at?: string;
  /** Only the list, open: something else says what it is. */
  bare?: boolean;
  /** Show the lines a commit last changed, in the file's code. */
  onCommit?: (sha: string) => void;
}) {
  const [answer, again] = useMemory(repo, "GET", withPlace(`/memory/file?path=${encodeURIComponent(file)}`, at));
  const [open, setOpen] = useState<MemoryRecord["key"] | null>(null);
  const [all, setAll] = useState(false);
  const [opened, setShown] = useState(() => {
    try {
      return localStorage.getItem(OPEN_KEY) === "1";
    } catch {
      return false;
    }
  });
  const shown = bare || opened;
  const toggle = () =>
    setShown((was) => {
      try {
        localStorage.setItem(OPEN_KEY, was ? "0" : "1");
      } catch {
        // Only the choice is lost.
      }
      return !was;
    });
  const ready = answer?.status === "ready" ? answer : null;
  const sessions = ready?.sessions ?? [];
  const commits = ready?.commits ?? [];
  const shownSessions = all ? sessions : sessions.slice(0, SHOWN);
  const shownCommits = all ? commits : commits.slice(0, SHOWN);
  const hidden = sessions.length - shownSessions.length + (commits.length - shownCommits.length);
  const sessionCount = sessions.length + (ready?.more_sessions ?? 0);
  const commitCount = commits.length + (ready?.more_commits ?? 0);
  return (
    <section className="hist" aria-label="History" data-open={shown ? "yes" : "no"}>
      {!bare && <h2 className="hist-head">
        <button type="button" className="hist-toggle" aria-expanded={shown} onClick={toggle}>
          <ChevronRight className="sb-chev" data-open={shown ? "yes" : "no"} />
          <HistoryIcon />
          History
          <span className="hist-count">
            {ready ? (
              `${sessionCount} agent ${sessionCount === 1 ? "session" : "sessions"} · ${commitCount} ${
                commitCount === 1 ? "commit" : "commits"
              }`
            ) : !answer || answer.status === "building" ? (
              <LoaderCircle className="status-spin" aria-label="Reading the history" />
            ) : (
              ""
            )}
          </span>
        </button>
      </h2>}
      {shown &&
        (!ready ? (
          <Waiting answer={answer} what="This happens once per project." onAgain={again} />
        ) : (
          <>
            {sessions.length === 0 && commits.length === 0 && (
              <p className="hist-note">
                No agent session on this machine discussed this file, and
                {ready.window ? ` none of the latest ${ready.window} commits changed it.` : " no commit has changed it yet."}
              </p>
            )}
            <ul className="hist-list">
              {shownSessions.map((s) => (
                <SessionRow key={s.key} session={s} onOpen={() => setOpen(s.key)} />
              ))}
              {shownCommits.map((c) => (
                <CommitRow key={c.key} commit={c} onLines={onCommit && (() => onCommit(c.sha))} />
              ))}
            </ul>
            {hidden > 0 && (
              <Button variant="ghost" size="sm" onClick={() => setAll(true)}>
                Show {hidden} more
              </Button>
            )}
          </>
        ))}
      <RecordDialog repo={repo} recordKey={open} onClose={() => setOpen(null)} />
    </section>
  );
}

function SessionRow({ session, onOpen }: { session: MemorySession; onOpen: () => void }) {
  const [expanded, setExpanded] = useState(false);
  const elsewhere = session.checkout && !session.in_source ? folderName(session.checkout) : "";
  return (
    <li className="hist-row" data-open={expanded ? "yes" : "no"}>
      <button type="button" className="hist-sum" aria-expanded={expanded} onClick={() => setExpanded((x) => !x)}>
        <ChevronRight className="sb-chev" data-open={expanded ? "yes" : "no"} />
        <Bot className="hist-kind" />
        <span className="hist-title">{session.title || "A session"}</span>
        <span className="hist-meta" title={session.started}>
          {day(session.started)}
          {elsewhere && <span className="hist-where"> · in {elsewhere}</span>}
        </span>
      </button>
      {expanded && (
        <div className="hist-body">
          {(session.excerpts ?? []).map((e) => (
            <p key={e.turn} className="hist-turn" data-role={e.role}>
              <span className="hist-who">{e.role === "user" ? "You" : session.agent}</span>
              <Quoted text={e.text} />
            </p>
          ))}
          <Button variant="outline" size="sm" onClick={onOpen}>
            Read the whole session ({session.turns} turns)
          </Button>
        </div>
      )}
    </li>
  );
}

function CommitRow({ commit, onLines }: { commit: MemoryCommit; onLines?: () => void }) {
  const [expanded, setExpanded] = useState(false);
  const rewritten = commit.rewritten.length > 0;
  return (
    <li className="hist-row" data-open={expanded ? "yes" : "no"} data-rewritten={rewritten || undefined}>
      <button
        type="button"
        className="hist-sum"
        aria-expanded={expanded}
        title={rewritten ? "Partly rewritten since" : undefined}
        onClick={() => {
          // Opening a commit shows the lines it wrote that are still there.
          if (!expanded) onLines?.();
          setExpanded((x) => !x);
        }}
      >
        <ChevronRight className="sb-chev" data-open={expanded ? "yes" : "no"} />
        <GitCommitHorizontal className="hist-kind" />
        <span className="hist-title">{commit.subject}</span>
        {rewritten && <span className="hist-flag">partly rewritten since</span>}
        <span className="hist-meta" title={commit.date}>
          <span className="hist-sha">
            <span className="mono">{commit.sha.slice(0, 7)}</span> ·{" "}
          </span>
          {day(commit.date)}
        </span>
      </button>
      {expanded && (
        <div className="hist-body">
          <p className="hist-line">
            {commit.author} · {new Date(commit.date).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })} ·{" "}
            <span className="mono">{commit.sha.slice(0, 10)}</span>
          </p>
          {commit.body && <p className="hist-turn">{commit.body}</p>}
          {commit.wrote.length > 0 && (
            <p className="hist-line">
              Wrote lines in <span className="mono">{commit.wrote.join(", ")}</span>
            </p>
          )}
          {commit.rewritten.map((r) => (
            <p key={r.symbol} className="hist-line hist-warn">
              In <span className="mono">{r.symbol}</span>, {r.kept} of the {r.added} lines it wrote are still there; later
              rewritten by{" "}
              {r.by.map((b, i) => (
                <span key={b.sha}>
                  {i > 0 && ", "}
                  <span className="mono">{b.sha.slice(0, 7)}</span> {b.subject && `“${b.subject}”`}
                </span>
              ))}
              .
            </p>
          ))}
        </div>
      )}
    </li>
  );
}

/** The agent sessions run in a worktree, for its banner: why it changed. */
export function CheckoutSessions({ repo, checkout, files }: { repo: string; checkout: string; files: string[] }) {
  // The Wiki's service knows the worktrees of its own machine only.
  const sameMachine = hostOf(checkout) === hostOf(repo);
  const [answer] = useMemory(repo, "POST", sameMachine ? "/memory/checkout" : null, { path: pathOf(checkout), files });
  const [open, setOpen] = useState<string | null>(null);
  if (!answer || answer.status !== "ready" || !answer.known) return null;
  const sessions = answer.sessions ?? [];
  if (sessions.length === 0) return null;
  return (
    <details className="cb-unplaced cb-sessions">
      <summary>
        {sessions.length + (answer.more_sessions ?? 0)} agent {sessions.length === 1 ? "session" : "sessions"} ran here
      </summary>
      <ul>
        {sessions.map((s) => (
          <li key={s.key}>
            <button type="button" className="cb-session" onClick={() => setOpen(s.key)}>
              <span className="cb-session-title">
                <Bot />
                {s.title || "A session"}
                <span className="hist-meta">{day(s.started)}</span>
              </span>
              {s.outcome && <span className="cb-session-outcome">{s.outcome}</span>}
              {(s.touched ?? []).length > 0 && (
                <span className="cb-session-files mono">{(s.touched ?? []).slice(0, 6).join(", ")}</span>
              )}
            </button>
          </li>
        ))}
      </ul>
      <RecordDialog repo={repo} recordKey={open} onClose={() => setOpen(null)} />
    </details>
  );
}

/** One past session, whole, as a conversation. */
export function RecordDialog({ repo, recordKey, onClose }: { repo: string; recordKey: string | null; onClose: () => void }) {
  const { data, call } = useStore();
  const [record, setRecord] = useState<MemoryRecord | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    setRecord(null);
    setError("");
    const path = recordKey ? repoPath(data[repo], `/memory/record?key=${encodeURIComponent(recordKey)}`) : null;
    if (!path) return;
    let live = true;
    call<MemoryRecord>(repo, "GET", path)
      .then((r) => live && setRecord(r))
      .catch((e) => live && setError(message(e)));
    return () => {
      live = false;
    };
    // Reload when another record is opened.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [recordKey, repo]);
  return (
    <Dialog open={recordKey !== null} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="hist-dialog">
        <DialogHeader>
          <DialogTitle>{record?.kind === "commit" ? record.subject : (record?.title ?? "A past session")}</DialogTitle>
          <DialogDescription>
            {record?.kind === "session" &&
              `${record.agent} · ${day(record.started)} · ${record.turns} turns${record.checkout && !record.in_source ? ` · in ${folderName(record.checkout)}` : ""}. Quoted from the transcript on this machine; tool output is left out.`}
            {record?.kind === "commit" && `${record.sha.slice(0, 10)} · ${record.author} · ${day(record.date)}`}
            {!record && (error || "Reading…")}
          </DialogDescription>
        </DialogHeader>
        <div className="hist-conv">
          {record?.kind === "session" &&
            record.conversation.map((t, i) => (
              <div key={i} className="hist-turn" data-role={t.role}>
                <span className="hist-who">{t.role === "user" ? "You" : record.agent}</span>
                {t.role === "user" ? (
                  <Quoted text={t.text} />
                ) : (
                  <div className="note-md">
                    <Markdown text={t.text} />
                  </div>
                )}
              </div>
            ))}
          {record?.kind === "commit" && (
            <>
              {record.body && <p className="hist-turn">{record.body}</p>}
              <p className="hist-line mono">{record.files.join("\n")}</p>
            </>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
