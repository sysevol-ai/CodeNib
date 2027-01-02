import { ChevronLeft } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode, type RefObject } from "react";
import { useCut } from "@/hooks/use-box";
import { Quoted } from "./markdown";

/** What a subagent was asked, in full once wanted: it is often a page long. */
export function SubagentAsked({ text }: { text: string }) {
  const [all, setAll] = useState(false);
  const words = useRef<HTMLParagraphElement>(null);
  const long = text.length > 420 || text.split("\n").length > 6;
  const cut = useCut(words, text, all);
  return (
    <li className="sub-asked">
      <p ref={words} data-clamped={(long && !all) || undefined} data-cut={(cut && !all) || undefined}>
        {/* The few lines it is cut to hold words, and no empty ones. */}
        <Quoted text={long && !all ? text.replace(/\n\s*\n/g, "\n") : text} />
      </p>
      {cut && (
        <button type="button" aria-expanded={all} onClick={() => setAll((a) => !a)}>
          {all ? "Show less" : "Show all of it"}
        </button>
      )}
    </li>
  );
}

/** The script a workflow runs, for who wants to read it. */
export function WorkflowScript({ text }: { text: string }) {
  const [open, setOpen] = useState(false);
  return (
    <li className="sub-asked">
      <button type="button" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        {open ? "Hide its script" : "Show its script"}
      </button>
      {open && <pre className="tp-output">{text}</pre>}
    </li>
  );
}

/** One subagent's work, over the conversation it belongs to: that stays as it
 *  was underneath, and the way back leads to the same line. */
export function SubagentView({
  over,
  name,
  what,
  about,
  waits,
  front,
  onBack,
  children,
}: {
  over: RefObject<HTMLElement | null>;
  name: string;
  /** "Subagent", or "Workflow" for one that starts them. */
  what: string;
  about: ReactNode;
  /** The agent waits for the person's word, back in the conversation. */
  waits: boolean;
  /** No subagent of its own is open over it. */
  front: boolean;
  onBack: () => void;
  children: ReactNode;
}) {
  const own = useRef<HTMLElement>(null);
  const [place, setPlace] = useState({ top: 0, left: 0, width: 0, height: 0 });
  useLayoutEffect(() => {
    const el = over.current;
    if (!el) return;
    const fit = () => setPlace({ top: el.offsetTop, left: el.offsetLeft, width: el.offsetWidth, height: el.offsetHeight });
    fit();
    const watch = new ResizeObserver(fit);
    watch.observe(el);
    return () => watch.disconnect();
  }, [over]);
  const back = useRef(onBack);
  back.current = onBack;
  useEffect(() => {
    if (front) (own.current?.querySelector<HTMLElement>(".tp-ask") ?? own.current)?.focus({ preventScroll: true });
  }, [front]);
  useEffect(() => {
    // Before anything else hears it: the same key stops the agent.
    const press = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || !own.current || own.current.querySelector(".sub-view")) return;
      const at = e.target as Element | null;
      if (document.querySelector("[role=dialog], [role=menu], [role=listbox]")) return;
      if (at && !own.current.contains(at) && at !== document.body) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      back.current();
    };
    window.addEventListener("keydown", press, true);
    return () => window.removeEventListener("keydown", press, true);
  }, []);
  return (
    <section
      ref={own}
      className="sub-view"
      aria-label={`${what}: ${name}`}
      style={place}
      tabIndex={-1}
      onClick={(e) => {
        // The empty page here is not the line the person writes on.
        if ((e.target as HTMLElement).matches(".sub-view, .tp-events, .tv-tail")) e.stopPropagation();
      }}
    >
      <header className="sub-head">
        <button type="button" className="sub-back" onClick={onBack} title="Back to the thread · Esc" aria-label="Back to the thread">
          <ChevronLeft aria-hidden="true" />
        </button>
        <span className="sub-name">{name}</span>
        <span className="sub-about">{about}</span>
      </header>
      <div className="sub-steps">{children}</div>
      {waits && (
        <button type="button" className="sub-waits" onClick={onBack}>
          The agent asks for your OK in the thread
        </button>
      )}
    </section>
  );
}
