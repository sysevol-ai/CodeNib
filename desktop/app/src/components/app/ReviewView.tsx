import { changeKey, isSeen, markReviewed, markSeen, seenFiles } from "@/lib/reviewed";
import { AlertTriangle, Check, ChevronRight, Copy, MessageCircleQuestion, MessageSquareText, X } from "lucide-react";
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
import { message } from "@/lib/backend";
import { numbered } from "@/lib/lineComments";
import { agentName, isDocPage, mergedNote, taskNeed, taskTitle } from "@/lib/model";
import { agoSaid } from "@/lib/when";
import { checkoutOf, mergeTarget } from "@/lib/places";
import { repoPath, useStore } from "@/lib/store";
import { cn } from "@/lib/utils";
import { besideOf, isKernelCode, type Move } from "@/lib/dataPath";
import { BEFORE, choose, chosenOf, hunksOf, sharesOf, trialsOf } from "@/lib/trials";
import { seekStep } from "@/lib/wrote";
import { Behaviours } from "./Behaviours";
import { Near } from "./Near";
import { pulledWords, type Pulled } from "./ChangedFiles";
import { CodeLine } from "./CodeLines";
import { useDataPaths } from "./FarReads";
import { useLineNotes } from "./LineNotes";
import { Markdown } from "./markdown";
import { NotOpened } from "./NotOpened";
import { PullRequest } from "./PullRequest";
import { StatusMark } from "./StatusMark";
import { TakeLink } from "./TakesView";
import { Impact } from "./Impact";
import { useReach, useTaskEvents } from "./TaskPane";
import { beyondLimits, notVerified, whatFailed } from "@/lib/failed";
import { DataPath, DataPathHead, Share, Versions } from "./Versions";

export interface Hunk {
  /** As a commit the agent pulled in left it. */
  pulled?: boolean;
  id: string;
  path: string;
  header: string;
  added: number;
  deleted: number;
  state: "open" | "accepted" | "rejected";
  lines: string[];
}

export interface DiffLine {
  path: string;
  /** The line's number on the new side; empty for a removed line. */
  n: string;
  sign: string;
  text: string;
}

/** A long hunk is drawn this many lines at a time, each a row this high. */
const CHUNK = 100;
const ROW = 20;
/** How the change was last read. */
const BY = "codenib.review-by";

/** One hunk as a diff, numbered on the new side. With onLine, a line's
 *  number is a button that comments on that line. */
export function HunkDiff({
  hunk,
  onLine,
  under,
  beside,
  stops,
  again = 0,
  shares,
  bare,
}: {
  hunk: Pick<Hunk, "header" | "lines" | "path">;
  onLine?: (line: DiffLine, index: number) => void;
  /** What stands under a line, such as a comment on it. */
  under?: (index: number) => React.ReactNode;
  /** Which memory each line goes to, and where data can stand there. */
  beside?: Move[][];
  /** How long the places are that had something first, in this file. */
  again?: number;
  stops?: string[];
  /** Each line's share of the time the code takes. */
  shares?: (number | undefined)[];
  /** Its header is shown elsewhere. */
  bare?: boolean;
}) {
  const chunks = useMemo(() => {
    const rows = numbered(hunk.header, hunk.lines);
    const parts: (typeof rows)[] = [];
    for (let i = 0; i < rows.length; i += CHUNK) parts.push(rows.slice(i, i + CHUNK));
    return parts;
  }, [hunk.header, hunk.lines]);
  // Room for each word over its line, and for the longest place named.
  const room = { "--stops": stops?.length, "--word": Math.max(0, ...(stops?.slice(1).map((s) => s.length) ?? [])), "--again": again };
  return (
    <pre className={cn("diff", beside && "has-path", again > 0 && "has-again", shares && "has-share")} style={beside && (room as React.CSSProperties)}>
      <code>
        {beside && <DataPathHead stops={stops ?? []} again={again > 0} />}
        {!bare && (
          <span className="diff-row is-meta">
            <span className="diff-n" aria-hidden="true" />
            <span className="diff-sign" aria-hidden="true" />
            <span className="diff-t">{hunk.header}</span>
          </span>
        )}
        {chunks.map((rows, c) => (
        <Near key={c} now={c === 0} height={rows.length * ROW}>{() => rows.map((l, at) => {
          const i = c * CHUNK + at;
          return (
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
            {beside && <DataPath moves={beside[i] ?? []} stops={stops ?? []} />}
            {shares && <Share share={shares[i]} />}
          </span>
          {under?.(i)}
          </Fragment>
          );
        })}</Near>
        ))}
      </code>
    </pre>
  );
}

const NO_HUNKS: Hunk[] = [];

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
  const [pulled, setPulled] = useState<Pulled | null>(null);
  const [withPulled, setWithPulled] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const annotations = d?.notes?.annotations ?? [];
  const task = d?.notes?.tasks.find((t) => t.id === taskId);
  // Opening the review makes merging the task's main action.
  // What the person saw and chose is of this change, not of one the thread
  // had merged before.
  const changeId = changeKey(task, taskId);
  const loaded = !!task;
  useEffect(() => {
    if (loaded) markReviewed(changeId);
  }, [loaded, changeId]);
  // The agent's own steps say whether its last command failed.
  const { events } = useTaskEvents(repo, taskId);
  const failed = useMemo(() => (task ? whatFailed(task, events) : null), [task, events]);
  const beyond = task ? beyondLimits(task) : null;
  const unsure = task?.status === "needs_review" ? notVerified(task) : null;
  const reach = useReach(repo, task?.kind === "change" && task.worktree && task.status === "needs_review" ? repoPath(d, `/tasks/${task.id}`) : null, 0);
  const asked = annotations.find((a) => task?.inputs.includes(a.id));
  // The summary is of the thread's first change: once that is merged and the
  // thread went on, it says nothing of the change in review.
  const summary = task?.landed?.length ? undefined : annotations.find((a) => a.kind === "summary" && a.task === taskId);
  const base = repoPath(d, `/tasks/${taskId}`);

  // Answers can overtake each other: one read while the agent worked must not
  // take the place of the finished change.
  const reads = useRef(0);
  const shownRead = useRef(0);
  const load = useCallback(async () => {
    if (!base) return;
    const read = ++reads.current;
    try {
      const review = await call<{ hunks: Hunk[]; pulled?: Pulled }>(repo, "GET", `${base}/diff`);
      if (read < shownRead.current) return;
      shownRead.current = read;
      setHunks(review.hunks);
      setPulled(review.pulled ?? null);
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
        const where = repos.find((r) => r.path === repo)?.name ?? "the project";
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
  const [pulling, setPulling] = useState(false);
  /** One of the versions tried becomes the change, measured again first. */
  const keep = async (v: string) => {
    try {
      await call(repo, "POST", `${base}/versions/${v}/keep`);
      choose(changeId, v);
      setPicked(v);
      await load();
    } catch (e) {
      toast.error(message(e));
    }
    await refreshNotes(repo);
  };
  // The whole change at once, merged on its branch.
  const merge = useCallback(
    async () => {
      if (!base || busy) return;
      setBusy(true);
      try {
        await call(repo, "POST", `${base}/accept`, { mode: "merge" });
        toast(mergedNote(task, target));
        await Promise.all([load(), refreshNotes(repo), refreshCheckouts(repo)]);
        // A Wiki opened on a design before its code indexes only the docs; once
        // a merge brings code, start it again so it can be searched.
        // One into another worktree brings the Wiki none.
        const code = (hunks ?? []).some((h) => !/\.(md|mdx|markdown|rst|txt)$/i.test(h.path));
        if (code && !asked?.on.at && d?.info?.languages?.length === 0) {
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
    for (const h of hunks ?? []) if (withPulled || !h.pulled) by.set(h.path, [...(by.get(h.path) ?? []), h]);
    return [...by].map(([path, own]) => ({ path, own, lines: own.flatMap((h) => h.lines) }));
  }, [hunks, withPulled]);
  const [seen, setSeen] = useState(() => seenFiles(changeId));
  useEffect(() => setSeen(seenFiles(changeId)), [changeId]);
  const see = useCallback(
    (f: { path: string; lines: string[] }, yes: boolean) => setSeen(markSeen(changeId, f.path, f.lines, yes)),
    [changeId],
  );
  // By what the program does, which the agent is asked to tell the first
  // time, or by file; as the person last chose.
  const [by, setBy] = useState<"behaviour" | "file">(() => (localStorage.getItem(BY) === "behaviour" ? "behaviour" : "file"));
  const readBy = (way: "behaviour" | "file") => {
    localStorage.setItem(BY, way);
    setBy(way);
  };
  const unseen = files.filter((f) => !isSeen(seen, f.path, f.lines));
  const notes = useLineNotes({ repo, task, hunks: hunks ?? NO_HUNKS });
  // Code that has to be fast: the version in the change, or another one that
  // was tried, to read beside it. What a measuring service holds is not in
  // this worktree, so the review of its change shows none of it.
  const measured = trialsOf(task);
  const trials = measured?.source ? null : measured;
  const [picked, setPicked] = useState(() => chosenOf(changeId));
  useEffect(() => setPicked(chosenOf(changeId)), [changeId]);
  // None of them once the agent went on with the code: then the change itself.
  const version = trials?.versions.find((v) => v.id === (picked ?? trials.now));
  const other = version && version.id !== trials?.now ? version : undefined;
  const chip = trials?.chips[0]?.id ?? "";
  const shares = (v: typeof version, hunk: { path: string; header: string; lines: string[] }) =>
    v ? sharesOf(trials?.before?.[chip]?.lines ?? [], v.on[chip]?.lines ?? [], hunk) : undefined;

  // Kernel code says beside each line which memory it goes to.
  const kernels = !!task?.worktree && files.some((f) => isKernelCode(f.path));
  const paths = useDataPaths(repo, kernels && settled ? base : null, task?.finished);
  const beside = useMemo(() => {
    const by = new Map<string, { moves: Move[][]; stops: string[]; again: number }>();
    for (const f of files) {
      const own = f.own.filter((h) => !h.pulled);
      const found = besideOf(paths, f.path, own);
      if (found) own.forEach((h, i) => by.set(h.id, { moves: found.marks[i]!, stops: found.stops, again: found.again }));
    }
    return by;
  }, [files, paths]);

  // The keys act on the first open hunk that can be read.
  const next = unseen.flatMap((f) => f.own).find((h) => h.state === "open");

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement;
      if (target.closest("input, textarea, [contenteditable], [role=dialog]") || e.metaKey || e.ctrlKey || e.altKey) return;
      if (by !== "file") return;
      if (e.key === "v" && unseen[0]) see(unseen[0], true);
      if (!next || !settled) return;
      if (e.key === "a") void decide("accept", [next.id]);
      if (e.key === "x") void decide("reject", [next.id]);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [by, decide, next, see, settled, unseen]);

  if (error) {
    return (
      <NotOpened
        what="This change"
        why={error}
        onAgain={() => {
          setError("");
          void load();
        }}
      />
    );
  }

  // What can be decided on: nothing yet while the agent works.
  const open = settled ? (hunks?.filter((h) => h.state === "open") ?? []) : [];
  // Design pages whose planned files this change wrote.
  const designs = (task?.diff?.pages ?? []).filter((p) => p.builds?.length && isDocPage(p.id));
  // Nothing decided yet: the change can still go in as one.
  const whole =
    !!task?.worktree && task.status === "needs_review" && !!hunks?.length && open.length === hunks.length;
  const drawHunk = (hunk: Hunk, label: string) => (
    <ContextMenu key={hunk.id}>
      <ContextMenuTrigger asChild>
        <div
          tabIndex={0}
          className={cn("rv-hunk", hunk.state === "accepted" && "is-applied", hunk.state === "rejected" && "is-discarded")}
          aria-label={label}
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
            beside={beside.get(hunk.id)?.moves}
            stops={beside.get(hunk.id)?.stops}
            again={beside.get(hunk.id)?.again}
            shares={version && !other ? shares(version, hunk) : undefined}
            {...notes.on(hunk)}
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
  );
  return (
    <section className="review review-page" aria-label="Review the change">
      <div className="review-head">
        <div className="note-who">
          {task && <StatusMark status={taskNeed(task, annotations)} />}
          <span>
            <TakeLink repo={repo} task={task} />
            Change
          </span>{" "}
          · you asked {agoSaid(asked?.created)}
        </div>
        <h2 className="review-title">{task ? taskTitle(task, annotations) : "A change"}</h2>
        <p className="review-sub">
          {hunks?.length === 0 && trials ? (
            `${agentName(task?.agent)} kept none of the versions it tried. The code is as it was.`
          ) : (
            <>
              {agentName(task?.agent)} changed{" "}
              {hunks ? `${files.length} ${files.length === 1 ? "file" : "files"}` : "files"} in a separate worktree. Your working
              tree stays as it is until you apply.
            </>
          )}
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
        {failed && (
          <p className="review-sub review-failed" role="status">
            <AlertTriangle aria-hidden="true" />
            <span>
              Before you merge: {failed.words}.{" "}
              <span>
                {failed.command && <span className="mono">{failed.command}</span>}
                {failed.ended}
              </span>
            </span>
          </p>
        )}
        {beyond && (
          <p className="review-sub review-failed" role="status">
            <AlertTriangle aria-hidden="true" />
            <span>
              Before you merge: {beyond.words}. <span className="mono">{beyond.detail}</span>
            </span>
          </p>
        )}
        {unsure && (
          <p className="review-sub">
            Not verified: {unsure}.
          </p>
        )}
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
        {summary && !version?.why && (
          <div className="note-text note-md review-summary">
            <Markdown text={summary.text} />
          </div>
        )}
        {tools && (whole || open.length > 1) && createPortal(
          <div className="tv-actions">
            {whole && (
              // With comments to send, sending them is the main thing to do.
              <Button variant={notes.drafts ? "outline" : "default"} size="sm" disabled={busy} title={`Everything goes into ${target ?? "the main checkout"}`} onClick={() => void merge()}>
                {commits ? `Add to ${target ?? "main"}` : trials?.now && trials.now !== BEFORE ? `Merge version ${trials.now}` : "Merge"}
              </Button>
            )}
            {whole && (
              <Button variant="outline" size="sm" disabled={busy} title="Push the branch and open a pull request" onClick={() => setPulling(true)}>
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

      {!!trials?.versions.length && (
        <Versions
          trials={trials}
          picked={version?.id ?? BEFORE}
          onPick={(v) => {
            choose(changeId, v);
            setPicked(v);
          }}
          onKeep={
            (settled && hunks?.every((h) => h.state === "open")) ||
            (status === "running" && !hunks?.some((h) => h.state !== "open"))
              ? keep
              : undefined
          }
          working={status === "running"}
          onLine={(file, line) => go({ kind: "files", repo, page: "", file, line, checkout: worktree?.key })}
        />
      )}
      {(other?.files ?? []).map(({ path, diff }) => (
        <section key={path} className="hunk rv-file" aria-label={path}>
          <div className="hunk-head">
            <span className="mono hunk-file">{path}</span>
            <span className="rv-seen">Tried, not in the change</span>
          </div>
          {hunksOf(diff).map((h) => (
            <div key={h.header} className="rv-hunk">
              <HunkDiff hunk={{ ...h, path }} bare shares={shares(other, { ...h, path })} />
            </div>
          ))}
        </section>
      ))}

      {hunks === null && <p className="empty-wait">Reading the change…</p>}
      {hunks?.length === 0 && !trials && <p className="empty-wait">This task changed no code.</p>}
      {pulled && (
        <p className="rv-pulled">
          Also pulled in: {pulledWords(pulled)}, which come along when you merge.{" "}
          <button type="button" className="sb-link" aria-pressed={withPulled} onClick={() => setWithPulled(!withPulled)}>
            {withPulled ? "Hide them" : "Show them"}
          </button>
        </p>
      )}
      {/* Code the change left alone that uses what it edits: read before merging. */}
      <Impact places={reach} docs={[]} onOpen={(path, line) => go({ kind: "files", repo, page: "", file: path, line, checkout: task?.worktree ? checkoutOf(repo, task.worktree) : undefined })} />
      {!!hunks?.length && !other && (
        <div className="seg rv-by" role="radiogroup" aria-label="Read the change by">
          {(["behaviour", "file"] as const).map((way) => (
            <button key={way} type="button" role="radio" aria-checked={by === way} className={cn("seg-option", by === way && "is-on")} onClick={() => readBy(way)}>
              {way === "behaviour" ? "What it does" : "Files"}
            </button>
          ))}
        </div>
      )}
      {by === "behaviour" && !other && base && !!hunks?.length && (
        <Behaviours
          repo={repo}
          base={base}
          agent={agentName(task?.agent)}
          hunks={hunks}
          settled={settled}
          busy={busy}
          draw={drawHunk}
          onLeaveOut={(ids) => void decide("reject", ids)}
          onFiles={() => readBy("file")}
        />
      )}
      {by === "file" && !other && files.length > 1 && (
        <p className="rv-count">
          {files.length - unseen.length} of {files.length} files seen
          {unseen.length > 0 && (
            <span>
              Press <Kbd>v</Kbd> to mark the next one
            </span>
          )}
        </p>
      )}
      {by === "file" && !other && files.map((file, at) => {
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
                {file.own.some((h) => h.deleted) && <span className="is-del">−{file.own.reduce((n, h) => n + h.deleted, 0)}</span>}
              </span>
              <label className="rv-seen">
                <input type="checkbox" checked={done} onChange={(e) => see(file, e.target.checked)} />
                Seen
              </label>
            </div>
            {!done && (
              <Near now={at < 2} height={file.own.reduce((n, h) => n + 36 + h.lines.length * ROW, 0)}>
              {() => file.own.map((hunk, index) => drawHunk(hunk, `Hunk ${index + 1} of ${file.own.length} in ${hunk.path}`))}
              </Near>
            )}
            {!done && notes.loose(file.path)}
          </section>
        );
      })}
      {notes.bar}
      {pulling && (
        <PullRequest
          repo={repo}
          task={taskId}
          onClose={() => setPulling(false)}
          onPushed={() => void Promise.all([load(), refreshNotes(repo), refreshCheckouts(repo)])}
        />
      )}
    </section>
  );
}
