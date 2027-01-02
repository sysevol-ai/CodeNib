import { AlertTriangle, ArrowLeftRight, Check, ChevronDown, ChevronRight, CircleDashed, FlaskConical, GitMerge, GitPullRequest, LoaderCircle, MessageSquare, Undo2 } from "lucide-react";
import { useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { AGENT_IDS, backend, message, type WriterId } from "@/lib/backend";
import { agentProblem } from "@/lib/agentProblem";
import { beyondLimits, notVerified, whatFailed } from "@/lib/failed";
import { agentName, comparisonOf, hasEnded, mergedNote, taskInput, taskTitle, threadRoot, versionsOf, type Annotation, type Task } from "@/lib/model";
import { useAgentsAt } from "@/lib/machines";
import { mergeTarget } from "@/lib/places";
import { repoPath, useStore } from "@/lib/store";
import { isShown, outcomeOf, pageName, sizeOf, tally, testsChanged, tookOf, worksAlone, type Outcome } from "@/lib/takes";
import { effortLabel, taskEffort, taskMode, taskModel } from "@/lib/taskModel";
import { cn } from "@/lib/utils";
import { AgentLogo } from "./AgentLogo";
import { Markdown } from "./markdown";
import { modelName } from "./ModelPick";
import { PullRequest } from "./PullRequest";
import { StatusMark } from "./StatusMark";

const count = (n: number, one: string) => `${n} ${one}${n === 1 ? "" : "s"}`;

/** What can be done with the versions of a card. */
function useTakes(repo: string) {
  const { data, call, refreshNotes, refreshCheckouts, checkouts } = useStore();
  const [busy, setBusy] = useState(false);
  const act = async (work: () => Promise<unknown>, said?: string) => {
    if (busy) return;
    setBusy(true);
    try {
      await work();
      if (said) toast(said);
    } catch (e) {
      toast.error(message(e));
    }
    await Promise.all([refreshNotes(repo), refreshCheckouts(repo)]);
    setBusy(false);
  };
  const post = (path: string, body?: object, method = "POST") => {
    const at = repoPath(data[repo], path);
    return at ? call(repo, method, at, body) : Promise.reject(new Error("This project is not open"));
  };
  const annotations = data[repo]?.notes?.annotations ?? [];
  const target = (task: Task) => mergeTarget(repo, taskInput(task, annotations)?.on.at, checkouts[repo]);
  return {
    busy,
    annotations,
    target,
    /** Its branch was pushed, and the others put away with that. */
    pushed: () => act(() => Promise.resolve()),
    merge: (task: Task) =>
      act(() => post(`/tasks/${task.id}/accept`, { mode: "merge" }), mergedNote(task, target(task))),
    bringBack: (task: Task) => act(() => post(`/board/takes/${task.id}/back`)),
    takeNone: (task: Task) => act(() => post(`/board/takes/${task.id}/none`)),
    /** Have an agent read the answers against each other. */
    compare: (task: Task, agent: WriterId) => {
      const mode = taskMode(agent);
      const how = { agent, model: taskModel(agent), effort: taskEffort(agent), mode: worksAlone(mode) ? mode : "auto" };
      return act(() => post(`/board/takes/${task.id}/compare`, how));
    },
    /** The answers were read: nothing of them waits any more. */
    read: (tasks: Task[]) =>
      act(async () => {
        for (const task of tasks) {
          const first = taskInput(task, annotations);
          if (first) await post(`/annotations/${threadRoot(first, annotations).id}`, { status: "resolved" }, "PATCH");
        }
      }),
  };
}

/** The versions made of one card, side by side. The person picks: nothing is
 *  chosen or ranked here, and what did not pass is folded away, with why. */
export function TakesView({ repo, card, tools }: { repo: string; card: string; tools: HTMLElement | null }) {
  const { data, repos } = useStore();
  const { busy, annotations, target, pushed, merge, bringBack, takeNone, compare, read } = useTakes(repo);
  /** The version whose pull request is being written. */
  const [pulling, setPulling] = useState("");
  const onGitHub = !!repos.find((r) => r.path === repo)?.remote;
  const every = versionsOf(data[repo]?.notes?.tasks ?? [], card);
  if (!every.length)
    return (
      <section className="review review-page">
        <p className="review-sub">These versions are gone: their threads were deleted.</p>
      </section>
    );
  const all = every.map((task) => ({ task, outcome: outcomeOf(task, annotations) }));
  const open = all.filter((t) => t.outcome !== "away");
  // More than one, when a version was brought back and merged as well.
  const picked = every.filter((t) => t.take?.picked);
  const works = !every.every(hasEnded);
  const shown = open.filter((t) => isShown(t.outcome) || t.task.take?.picked);
  const folded = open.filter((t) => !shown.includes(t));
  const away = all.filter((t) => t.outcome === "away");
  const answers = open.filter((t) => t.outcome === "answer");
  const onlyAnswers = answers.length > 1 && answers.length === open.length;
  const compared = comparisonOf(data[repo]?.notes?.tasks ?? [], card);
  const comparing = !!compared && !hasEnded(compared);
  const unread = [...answers.map((t) => t.task), ...(compared && !comparing ? [compared] : [])].filter((t) => {
    const first = taskInput(t, annotations);
    return first && threadRoot(first, annotations).status !== "resolved";
  });
  const limits = every[0].limits;
  const line = (task: Task, outcome: Outcome) => (
    <Take
      key={task.id}
      repo={repo}
      task={task}
      outcome={outcome}
      annotations={annotations}
      acts={
        outcome === "away" ? (
          // One the person discarded in its review has no branch to come from.
          task.take?.was && (
            <Button size="sm" variant="outline" disabled={busy} onClick={() => void bringBack(task)}>
              <Undo2 />
              Bring back
            </Button>
          )
        ) : (
          (outcome === "passed" || outcome === "unsure") &&
          task.status === "needs_review" && (
            <TakeThis
              into={target(task) ?? "the main checkout"}
              disabled={busy || works}
              wait={works}
              onPull={onGitHub ? () => setPulling(task.id) : undefined}
              onMerge={() => void merge(task)}
            />
          )
        )
      }
    />
  );
  return (
    <section className="review review-page take-page" aria-label={pageName(every, annotations)}>
      <div className="review-head">
        {!onlyAnswers && (
          <div className="note-who">{picked.length ? `${picked.length > 1 ? "Versions" : "Version"} ${picked.map((t) => t.take?.n).join(" and ")} ${picked.length > 1 ? "were" : "was"} picked` : open.length ? tally(open.map((t) => t.task), annotations) : "None was picked"}</div>
        )}
        <h2 className="review-title">{taskTitle(every[0], annotations)}</h2>
        {(picked.length > 0 || !open.length) && <p className="review-sub">The versions not picked keep their branch and conversation, and can be brought back.</p>}
        {(limits?.only || limits?.command) && (
          <p className="review-sub">
            {limits.command && (
              <>
                Has to pass <code>{limits.command}</code>
              </>
            )}
            {limits.command && limits.only && " · "}
            {limits.only && (
              <>
                Only <code>{limits.only.join(", ")}</code>
              </>
            )}
          </p>
        )}
      </div>
      {tools &&
        !picked.length &&
        open.length > 0 &&
        createPortal(
          <div className="tv-actions">
            {unread.length > 0 && !works && !comparing && answers.length === shown.length && (
              <Button size="sm" disabled={busy} title="You are done with these answers: the card moves to Done" onClick={() => void read(unread)}>
                <Check />
                Done
              </Button>
            )}
            {answers.length > 1 && !works && !comparing && (
              <CompareBy repo={repo} versions={answers.map((t) => t.task)} again={!!compared} disabled={busy} onPick={(agent) => void compare(every[0], agent)} />
            )}
            {/* Of answers there is none to take. */}
            {!onlyAnswers && (
              <Button
                size="sm"
                variant="ghost"
                disabled={busy || works}
                title={works ? "Once all versions are done" : "Put all of them away; each can be brought back"}
                onClick={() => void takeNone(every[0])}
              >
                Take none
              </Button>
            )}
          </div>,
          tools,
        )}
      {compared && <Compared repo={repo} task={compared} versions={every} annotations={annotations} />}
      {shown.length > 0 && <div className="take-grid">{shown.map((t) => line(t.task, t.outcome))}</div>}
      {folded.length > 0 && (
        // Once nothing passed, why is what there is to read.
        <Fold key={shown.length ? "some" : "none"} open={!shown.length} says={`${folded.length} did not pass`}>
          {folded.map((t) => line(t.task, t.outcome))}
        </Fold>
      )}
      {away.length > 0 && (
        <Fold open={!open.length} says={`${away.length} not picked`}>
          {away.map((t) => line(t.task, t.outcome))}
        </Fold>
      )}
      {pulling && <PullRequest repo={repo} task={pulling} onClose={() => setPulling("")} onPushed={() => void pushed()} />}
    </section>
  );
}

/** Who reads the answers against each other: one that gave none of them comes
 *  first, as it has no answer of its own to favour. */
function CompareBy({ repo, versions, again, disabled, onPick }: { repo: string; versions: Task[]; again: boolean; disabled: boolean; onPick: (agent: WriterId) => void }) {
  const agents = useAgentsAt(repo);
  const wrote = (id: WriterId) => versions.filter((v) => v.agent === id).map((v) => v.take?.n);
  const able = AGENT_IDS.filter((id) => !agentProblem(agents, id));
  const ordered = [...able.filter((id) => !wrote(id).length), ...able.filter((id) => wrote(id).length)];
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button size="sm" variant="outline" disabled={disabled || !ordered.length} title="Another agent reads the answers and checks where they differ">
          <ArrowLeftRight />
          {again ? "Compare again" : "Compare"}
          <ChevronDown />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="wb-menu">
        <DropdownMenuLabel>Compared by</DropdownMenuLabel>
        {ordered.map((id) => (
          <DropdownMenuItem key={id} onSelect={() => onPick(id)}>
            <AgentLogo id={id} />
            {agentName(id)}
            <span className="wb-detail">{wrote(id).length ? `wrote version ${wrote(id).join(" and ")}` : "wrote none of them"}</span>
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

/** What came of reading the answers against each other, above them. */
function Compared({ repo, task, versions, annotations }: { repo: string; task: Task; versions: Task[]; annotations: Annotation[] }) {
  const { go } = useStore();
  const found = annotations.filter((a) => a.task === task.id && a.kind === "answer").pop();
  const works = !hasEnded(task);
  const since = versions.some((v) => task.compares?.versions?.includes(v.id) && (v.finished ?? "") > task.created);
  return (
    <article className="take take-compared" aria-label="Comparison">
      <h3 className="take-head">
        Comparison
        <span>{madeBy(task)}</span>
      </h3>
      {works ? (
        <p className="take-said">
          <StatusMark status="working" />
          <span>{task.progress || "Reading the answers"}</span>
        </p>
      ) : (
        !found && (
          <p className="take-said is-error">
            <AlertTriangle aria-hidden="true" />
            <span>
              Did not finish
              {task.error && <span className="take-detail">{task.error}</span>}
            </span>
          </p>
        )
      )}
      {!works && found && since && <p className="take-size">A version answered again since. Compare again to include that.</p>}
      {!works && found && (
        <div className="take-words note-text note-md">
          <Markdown text={found.text} />
        </div>
      )}
      <div className="take-acts">
        <OpenConversation onClick={() => go({ kind: "task", repo, task: task.id })} />
      </div>
    </article>
  );
}

const OpenConversation = ({ onClick }: { onClick: () => void }) => (
  <Button size="sm" variant="outline" title="What its agent read and did. Write there to go on with this one alone" onClick={onClick}>
    <MessageSquare />
    Open conversation
  </Button>
);

/** Take a version: as a pull request where the project is on GitHub, with the
 *  merge a click further; else the merge, which says where it goes. */
function TakeThis({ into, disabled, wait, onPull, onMerge }: { into: string; disabled: boolean; wait: boolean; onPull?: () => void; onMerge: () => void }) {
  const later = "Once all versions are done";
  const merges = `Merge into ${into}. Nothing is pushed`;
  if (!onPull)
    return (
      <Button size="sm" className="max-w-full" disabled={disabled} title={wait ? later : merges} onClick={onMerge}>
        <GitMerge />
        <span className="truncate">Merge into {into}</span>
      </Button>
    );
  return (
    <div className="take-split">
      <Button size="sm" disabled={disabled} title={wait ? later : "Read its title and description, then push it"} onClick={onPull}>
        <GitPullRequest />
        Open pull request
      </Button>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <button type="button" className="take-other" disabled={disabled} aria-label="Other ways to take it" title={wait ? later : "Merge it instead"}>
            <ChevronDown aria-hidden="true" />
          </button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start" className="wb-menu">
          <DropdownMenuItem title={merges} onSelect={onMerge}>
            <GitMerge />
            Merge into {into}
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
  );
}

function Fold({ open, says, children }: { open: boolean; says: string; children: ReactNode }) {
  return (
    <details className="inbox-more take-more" open={open}>
      <summary>
        <ChevronRight className="task-chev" aria-hidden="true" />
        {says}
      </summary>
      <div className="take-grid">{children}</div>
    </details>
  );
}

/** Who made a version, and with what. */
export const madeBy = (task: Task) =>
  [agentName(task.agent), task.model && modelName(task.agent as WriterId, task.model), task.effort && effortLabel(task.effort)].filter(Boolean).join(" · ");

/** How a version came out, and why. */
export function said(task: Task, outcome: Outcome): { words: string; detail: string } {
  const checks = task.checks;
  const ran = [checks?.command, checks?.summary].filter(Boolean).join(": ");
  if (outcome === "working") return { words: task.progress || (task.status === "queued" ? "Waiting for its turn" : "Working"), detail: "" };
  if (outcome === "passed") return { words: task.limits?.command ? "Passed its check" : "The tests passed", detail: ran };
  if (outcome === "unsure") return { words: "Not verified", detail: notVerified(task) ?? "" };
  if (outcome === "answer") return { words: "Answered; it changed no files", detail: "" };
  if (outcome === "error") return { words: "Did not finish", detail: task.error };
  if (outcome === "away") return { words: task.take?.was ? "Not picked" : "Discarded", detail: "" };
  const wrong = [beyondLimits(task), whatFailed(task)].filter((w) => !!w);
  const words = wrong.map((w) => w.words).join(", and ");
  return { words: words[0].toUpperCase() + words.slice(1), detail: wrong.map((w) => w.detail).filter(Boolean).join(" · ") };
}

const MARKS = { passed: Check, unsure: CircleDashed, working: LoaderCircle, failed: AlertTriangle, error: AlertTriangle, answer: MessageSquare, away: CircleDashed };

function Take({ repo, task, outcome, annotations, acts }: { repo: string; task: Task; outcome: Outcome; annotations: Annotation[]; acts: ReactNode }) {
  const { go } = useStore();
  const { words, detail } = said(task, outcome);
  const { files, added, deleted } = sizeOf(task);
  const tests = testsChanged(task);
  const took = hasEnded(task) ? tookOf(task) : "";
  const last = annotations.find((a) => a.task === task.id && a.kind === (outcome === "answer" ? "answer" : "summary"));
  const Mark = MARKS[outcome];
  return (
    <article className="take" aria-label={`Version ${task.take?.n}`} data-outcome={outcome}>
      <h3 className="take-head">
        Version {task.take?.n}
        <span>{madeBy(task)}</span>
      </h3>
      <p className={cn("take-said", `is-${outcome}`)}>
        {outcome === "working" ? <StatusMark status="working" /> : <Mark aria-hidden="true" />}
        <span>
          {words}
          {detail && <span className="take-detail">{detail}</span>}
        </span>
      </p>
      {(files > 0 || took) && (
        <p className="take-size">
          {files > 0 && (
            <>
              {count(files, "file")} <span className="take-added">+{added}</span>
              {deleted > 0 && <span className="take-deleted"> −{deleted}</span>}
            </>
          )}
          {files > 0 && took && " · "}
          {took && <span className="take-took">{took}</span>}
        </p>
      )}
      {tests.length > 0 && (
        <p className="take-tests" title={tests.join("\n")}>
          <FlaskConical aria-hidden="true" />
          Changed {count(tests.length, "test file")}
        </p>
      )}
      {last && outcome !== "working" && (
        <div className={cn("take-words note-text note-md", outcome !== "answer" && "is-short")}>
          <Markdown text={last.text} />
        </div>
      )}
      <div className="take-acts">
        {acts}
        {task.pull_request && (
          <Button size="sm" variant="outline" onClick={() => void backend.openExternal(task.pull_request!)}>
            <GitPullRequest />
            Pull request
          </Button>
        )}
        {files > 0 && outcome !== "away" && (
          <Button size="sm" variant="outline" onClick={() => go({ kind: "review", repo, task: task.id })}>
            Review
          </Button>
        )}
        <OpenConversation onClick={() => go({ kind: "task", repo, task: task.id })} />
      </div>
    </article>
  );
}

/** On a version's own thread or review: which one it is, and the way to the
 *  others. Nothing for a change that is the only one. */
export function TakeLink({ repo, task }: { repo: string; task: Task | undefined }) {
  const { go } = useStore();
  const take = task?.take;
  const compares = task?.compares;
  if (compares?.card)
    return (
      <>
        <button type="button" className="tv-parent" title="Back to the answers it compares" onClick={() => go({ kind: "versions", repo, card: compares.card! })}>
          Compares {compares.versions?.length} answers
        </button>
        {" · "}
      </>
    );
  if (!take?.card) return null;
  return (
    <>
      <button type="button" className="tv-parent" title="Compare the versions" onClick={() => go({ kind: "versions", repo, card: take.card! })}>
        Version {take.n} of {take.of}
      </button>
      {" · "}
    </>
  );
}
