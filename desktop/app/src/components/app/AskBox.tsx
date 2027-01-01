import { ChevronLeft, ChevronRight, ShieldQuestion, Square } from "lucide-react";
import { Fragment, useLayoutEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { goesOn, writeIn } from "@/hooks/use-box";
import { message } from "@/lib/backend";
import { agentName, type Task, type TaskEvent } from "@/lib/model";
import { repoPath, useStore } from "@/lib/store";
import { isWorkflow, subagentName } from "@/lib/subagents";
import { IconButton } from "./IconButton";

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

const VIEW = ".task-view, .agent-panel";

/** The request the person can answer on this screen, if there is one. */
export const askIn = (at: Element | null): HTMLElement | undefined =>
  [...(at?.closest(VIEW)?.querySelectorAll<HTMLElement>(".tp-ask") ?? [])].find((ask) => !ask.closest("[inert]"));

/** Says no to the request on this screen; false where nothing is asked. */
export function refuse(at: Element | null): boolean {
  const ask = askIn(at);
  ask?.querySelector<HTMLButtonElement>("[data-answer=no]")?.click();
  return !!ask;
}

/** What came of a request that is over. Once allowed the step itself says it,
 *  so only a no stays in the conversation. */
export function AskedLine({ e, said }: { e: TaskEvent; said?: string }) {
  if (said === "allowed" || said === "always") return null;
  return (
    <li className="tp-asked">
      {said === "denied" ? "You said no to: " : said === "waits" ? "Asks for your OK: " : "Not answered: "}
      <span className="mono">{e.command ?? e.path ?? e.text}</span>
    </li>
  );
}

/** The agent waits for the person: what it wants to do, and yes or no, in the
 *  place of the reply box and in sight wherever the conversation is scrolled.
 *  The arrows choose an answer and ↩ gives it. Before one is chosen ↩ does
 *  nothing, so that one meant for a message never says yes. */
export function AskBox({
  asks,
  agent,
  nameOf,
  answer,
  onStop,
  children,
}: {
  /** Every request that waits, the first asked first. */
  asks: TaskEvent[];
  agent?: string;
  /** What the subagent that asks was started for; "" on its own page. */
  nameOf: (e: TaskEvent) => string | undefined;
  answer: Answer;
  onStop?: () => void;
  /** The lines it would change, or the command. */
  children: (e: TaskEvent) => React.ReactNode;
}) {
  const [picked, setPicked] = useState("");
  const at = Math.max(0, asks.findIndex((e) => e.call === picked));
  const e = asks[at];
  const own = useRef<HTMLLIElement>(null);
  const [sent, setSent] = useState("");
  const busy = sent === e.call;

  // It takes the keys when nobody else has them: an empty reply box gives them
  // up, one with words in it does not.
  useLayoutEffect(() => {
    const el = own.current;
    el?.querySelector(".tp-ask-what")?.scrollTo(0, 0);
    const has = document.activeElement;
    if (!el || el.closest("[inert]") || document.querySelector("[role=dialog], [role=menu], [role=listbox]")) return;
    const box = has?.matches(".ag-box textarea") && el.closest(VIEW)?.contains(has) ? (has as HTMLTextAreaElement) : null;
    if (!has || has === document.body || el.contains(has) || has.matches(".tp-events, .sub-view") || box?.value === "")
      el.focus({ preventScroll: true });
  }, [e.call]);

  const tell = (allow: boolean, always = false) => {
    if (busy) return;
    setSent(e.call!);
    answer(e.call!, allow, always).catch((error) => {
      setSent("");
      toast.error(message(error));
      own.current?.focus({ preventScroll: true });
    });
  };
  const press = (ev: React.KeyboardEvent<HTMLLIElement>) => {
    if (ev.defaultPrevented || ev.nativeEvent.isComposing || ev.metaKey || ev.ctrlKey || ev.altKey) return;
    if (ev.key === "Escape") {
      // With a file open beside the conversation, or over it, Esc closes that,
      // as it does without a request.
      if (ev.currentTarget.closest(".tv-body.has-file, .window-body[data-over]")) return;
      ev.preventDefault();
      if (!ev.repeat) tell(false);
      return;
    }
    const on = ev.target as HTMLElement;
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[ev.key];
    // In the lines themselves the arrows scroll.
    if (step && !on.closest(".tp-ask-what")) {
      ev.preventDefault();
      ev.stopPropagation();
      const answers = [...ev.currentTarget.querySelectorAll<HTMLButtonElement>("[data-answer]")];
      const now = answers.indexOf(on as HTMLButtonElement);
      answers[now < 0 ? 0 : Math.min(answers.length - 1, Math.max(0, now + step))].focus();
    } else if (ev.key.length === 1 && ev.key !== " " && on === ev.currentTarget) {
      // Typing writes to the agent, as anywhere on this page.
      writeIn(on.closest(VIEW)?.querySelector<HTMLTextAreaElement>(".ag-box textarea") ?? null);
    }
  };

  const from = nameOf(e);
  return (
    <li className="tp-ask" role="group" aria-label="Permission" ref={own} tabIndex={-1} onKeyDown={press}>
      <ShieldQuestion aria-hidden="true" />
      <div className="tp-ask-head">
        <p>
          {from === "" ? (
            "This subagent"
          ) : from ? (
            <>
              The subagent <em>{from}</em>
            </>
          ) : (
            agentName(agent)
          )}{" "}
          wants to{" "}
          {e.path ? (
            <>
              change <span className="mono">{e.path}</span>
            </>
          ) : isWorkflow(e) ? (
            <>
              start the workflow <em>{subagentName(e)}</em>
            </>
          ) : e.command ? (
            "run this"
          ) : (
            `use ${e.text}`
          )}
        </p>
        {asks.length > 1 && (
          <span className="tp-ask-count">
            {at + 1} of {asks.length}
            <IconButton label="The request before" disabled={at === 0} onClick={() => setPicked(asks[at - 1].call!)}>
              <ChevronLeft />
            </IconButton>
            <IconButton label="The next request" disabled={at === asks.length - 1} onClick={() => setPicked(asks[at + 1].call!)}>
              <ChevronRight />
            </IconButton>
          </span>
        )}
      </div>
      {(e.diff || e.command) && (
        // From one request to the next the box stays, and what is in it changes.
        // While the box itself was out, the conversation was shorter by it: WebKit
        // works the sizes out as a key is switched off, and cut the conversation to
        // that end. It stood above its end from then on and followed no more.
        <div className="tp-ask-what" ref={goesOn} tabIndex={0} aria-label={e.diff ? "The lines it would change" : isWorkflow(e) ? "Its script" : "The command"}>
          <Fragment key={e.call}>{children(e)}</Fragment>
        </div>
      )}
      <div className="tp-ask-row">
        <Button size="sm" data-answer="yes" disabled={busy} onClick={() => tell(true)}>
          Allow
        </Button>
        <Button
          size="sm"
          variant="ghost"
          data-answer="always"
          disabled={busy}
          onClick={() => tell(true, true)}
          title="Don't ask about the like again until it is done"
        >
          Allow all like this
        </Button>
        <Button
          size="sm"
          variant="ghost"
          data-answer="no"
          disabled={busy}
          onClick={() => tell(false)}
          // On a subagent's page Esc goes back.
          title={from === "" ? "Don't allow this one" : "Don't allow this one (Esc)"}
        >
          Don&apos;t allow
        </Button>
        <span className="tp-ask-keys" aria-hidden="true">
          <span>← → to choose, ↩ to answer</span>
        </span>
        {onStop && (
          <button type="button" className="ag-send" aria-label="Stop" title="Stop the agent" onClick={onStop}>
            <Square />
          </button>
        )}
      </div>
    </li>
  );
}
