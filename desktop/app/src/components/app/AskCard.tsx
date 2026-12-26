import { ShieldQuestion } from "lucide-react";
import { useMemo, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { message } from "@/lib/backend";
import { agentName, type Task, type TaskEvent } from "@/lib/model";
import { repoPath, useStore } from "@/lib/store";

/** Answers what a task's agent asks for; rejects when it no longer waits. */
export type Answer = (id: string, allow: boolean, always?: boolean) => Promise<void>;

export function useAnswer(repo: string, task: Task | undefined): Answer | undefined {
  const { data, call, refreshNotes } = useStore();
  const path = task?.status === "running" ? repoPath(data[repo], `/tasks/${task.id}/answer`) : null;
  return useMemo(
    () =>
      path
        ? async (id, allow, always = false) => {
            await call(repo, "POST", path, { id, allow, always });
            await refreshNotes(repo);
          }
        : undefined,
    [path, repo, call, refreshNotes],
  );
}

/** What each `ask` came to, by its request. */
export function answersOf(events: TaskEvent[]): Map<string, string> {
  return new Map(events.filter((e) => e.kind === "asked" && e.call).map((e) => [e.call!, e.text ?? ""]));
}

/** The agent waits for the person: what it wants to do, and yes or no. Once
 *  allowed the step itself says it, so only a no stays in the conversation. */
export function AskCard({
  e,
  agent,
  from,
  answer,
  said,
  children,
}: {
  e: TaskEvent;
  agent?: string;
  /** What the subagent that asks was started for; "" on its own page. */
  from?: string;
  /** Absent once the run is over: nobody listens any more. */
  answer?: Answer;
  said?: string;
  /** The lines it would change, or the command. */
  children: React.ReactNode;
}) {
  const [sent, setSent] = useState(false);
  const what = e.path ? `change ${e.path.split("/").pop()}` : e.command ? "run this" : `use ${e.text}`;
  if (said === "allowed" || said === "always") return null;
  if (said || !answer)
    return (
      <li className="tp-asked">
        {said === "denied" ? "You said no to: " : "Not answered: "}
        <span className="mono">{e.command ?? e.path ?? e.text}</span>
      </li>
    );
  const tell = (allow: boolean, always = false) => {
    setSent(true);
    answer(e.call!, allow, always).catch((error) => {
      setSent(false);
      toast.error(message(error));
    });
  };
  return (
    <li className="tp-ask" role="group" aria-label="Permission">
      <p className="tp-ask-head">
        <ShieldQuestion aria-hidden="true" />
        <span>
          {from === "" ? (
            "This subagent"
          ) : from ? (
            <>
              The subagent <em>{from}</em>
            </>
          ) : (
            agentName(agent)
          )}{" "}
          wants to {what}
        </span>
      </p>
      {children}
      <div className="tp-ask-row">
        <Button size="sm" disabled={sent} onClick={() => tell(true)}>
          Allow
        </Button>
        <Button size="sm" variant="ghost" disabled={sent} onClick={() => tell(true, true)} title="Don't ask about the like again until it is done">
          Allow all like this
        </Button>
        <Button size="sm" variant="ghost" disabled={sent} onClick={() => tell(false)}>
          Don&apos;t allow
        </Button>
      </div>
    </li>
  );
}
