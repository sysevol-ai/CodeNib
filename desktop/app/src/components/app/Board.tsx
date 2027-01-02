import { AlertTriangle, Archive, Check, CircleDashed, FileText, FolderGit2, Github, Layers, ListChecks, Play, Plus } from "lucide-react";
import { useEffect, useRef, useState, type DragEvent, type KeyboardEvent, type ReactNode } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { message, type RepoView, type WriterId } from "@/lib/backend";
import { comparers, comparing, useCompareBy } from "@/lib/compareBy";
import { beyondLimits, notVerified, whatFailed } from "@/lib/failed";
import { followUp } from "@/lib/followUp";
import { agentName, goesOn, hasEnded, isChecking, planWaits, taskInput, threadRoot, TRY_AGAIN, type Annotation, type Card, type DocUpdate, type Maker, type Need, type Task } from "@/lib/model";
import { placeName, projectKey, projectsOnce, useAgentsAt } from "@/lib/machines";
import { outcomeOf, worksAlone } from "@/lib/takes";
import { repoPath, useStore } from "@/lib/store";
import { taskEffort, taskMode, taskModel } from "@/lib/taskModel";
import { cn } from "@/lib/utils";
import { SettingPicks, type Settings } from "./ModelPick";
import { StatusMark } from "./StatusMark";
import { madeBy, said } from "./TakesView";
import { AgentPick, Choice, Pick } from "./WhereBar";

type Column = "todo" | "doing" | "review" | "done";

const COLUMNS: { key: Column; label: string }[] = [
  { key: "todo", label: "To do" },
  { key: "doing", label: "In progress" },
  { key: "review", label: "Review" },
  { key: "done", label: "Done" },
];

/** A thread, as `InboxView` lists it. */
export interface BoardRow {
  repo: string;
  repoName: string;
  task: Task;
  need: Need;
  title: string;
  what: string;
  /** What it taught, as edits to the docs that wait for review. */
  docs: DocUpdate[];
  /** All versions of its card, while the person has not picked one. */
  versions: Task[];
  /** All its threads: these versions and what compares them, or the one. */
  ids: string[];
  /** An agent works in it that archiving it stops. */
  stops: boolean;
}

/** What waits on the board and is no thread: edits to the docs from a session
 *  outside CodeNib, a better Wiki passage, a GitHub reply; or a thread whose
 *  project is not open. It is looked at, not started, so it is not dragged. */
export interface BoardItem {
  id: string;
  from?: "docs" | "github" | "versions";
  /** What it is, in a few words. */
  kind: string;
  title: string;
  detail: string;
  repoName: string;
  /** A thread of a project that is not open, as last seen. */
  seen?: boolean;
  archive?: () => void;
  need: Need;
  /** When it came, in milliseconds. */
  at: number;
  open: () => void;
}

/** Where a thread stands. One that waits for a permission or a go-ahead is
 *  still under way; one that stopped is the person's to look at, and so is one
 *  that is done but taught something the docs lack. */
function columnOf({ task, need, docs, versions }: BoardRow): Column {
  if (versions.length && (need === "working" || !versions.every(hasEnded))) return "doing";
  if (task.status === "queued" || task.status === "running" || planWaits(task)) return "doing";
  return need === "done" && !docs.length ? "done" : "review";
}

const columnOfItem = ({ need }: BoardItem): Column => (need === "working" ? "doing" : need === "done" ? "done" : "review");

type Held = { card: Card; repo: string } | { row: BoardRow; from: Column };

/** What letting go in a column does; null where it cannot be let go. Only a
 *  person puts work in Done, and a change gets there by its review. */
function dropped(held: Held | null, to: Column): "place" | "start" | "ask" | "review" | "resolve" | "pick" | "again" | null {
  if (!held) return null;
  if ("card" in held) return to === "todo" ? "place" : to === "doing" ? "start" : null;
  const { row, from } = held;
  if (from !== "review") return null;
  if (row.versions.length) return to === "done" ? "pick" : to === "doing" ? "again" : null;
  if (to === "doing" && row.task.kind === "change") return "ask";
  if (to !== "done") return null;
  if (row.task.status === "needs_review") return "review";
  return row.need === "needs" ? "resolve" : null;
}

const SAYS = { place: "", start: "Start it", ask: "Say what to change", review: "Merge or open a pull request", resolve: "Done with it", pick: "Pick a version", again: "Send it back" };

/** The threads of *repos* by how far they are, after what is still to do. A card is written here, starts when it is dragged to *In progress*,
 *  and moves on by itself from there. */
export function Board({ rows, every, items, words, open, archive, repos, project }: {
  rows: BoardRow[];
  /** All of them, whatever is searched for. */
  every: BoardRow[];
  items: BoardItem[];
  words: string[];
  open: (row: BoardRow) => void;
  archive: (row: BoardRow) => void;
  /** Those whose board this is. */
  repos: RepoView[];
  /** The one project it is the board of: new cards are for it. */
  project?: string;
}) {
  const { projects, data, call, go, refreshNotes } = useStore();
  const workable = projects.filter((r) => !r.no_git);
  const several = projectsOnce(workable, "").length > 1;
  const cards = repos
    .filter((r) => !r.home)
    .flatMap((r) => {
      const d = data[r.path];
      // Of a project that is not open, those it had: opening one opens it.
      return ((d?.notes ? d.notes.cards : d?.waiting) ?? []).map((card) => ({ card, repo: r.path, repoName: r.name, up: !!d?.notes }));
    })
    .filter(({ card, repoName }) => {
      const hay = [card.text, repoName, agentName(card.agent)].join(" ").toLowerCase();
      return words.every((w) => hay.includes(w));
    });
  // On a project's own board every card is its.
  const named = !project && projects.length > 1;

  const [held, setHeld] = useState<Held | null>(null);
  /** The same from the first moment: WebKit asks a column at once whether it
   *  takes the card, before the board is drawn with it held, and a no ends it. */
  const holding = useRef<Held | null>(null);
  const [over, setOver] = useState<Column | null>(null);
  /** The card the held one would stand before; "" for the end. */
  const [before, setBefore] = useState("");
  const [editing, setEditing] = useState<{ repo: string; card?: Card } | null>(null);
  const [again, setAgain] = useState("");
  // As it is now: its versions can go on, or one be picked, meanwhile.
  const sentBack = every.find((r) => r.versions.length && keyOf(r) === again);
  const gone = !!again && !sentBack;
  // Put away meanwhile: it does not ask again once it is brought back.
  useEffect(() => {
    if (gone) setAgain("");
  }, [gone]);
  const starting = useRef(new Set<string>());

  const act = async (repo: string, method: "POST" | "PATCH", path: string, body?: object) => {
    const at = repoPath(data[repo], path);
    if (!at) return;
    try {
      await call(repo, method, at, body);
    } catch (e) {
      toast.error(message(e));
    }
    await refreshNotes(repo);
  };
  const start = async (repo: string, card: Card) => {
    if (starting.current.has(card.id)) return;
    starting.current.add(card.id);
    await act(repo, "POST", `/board/cards/${card.id}/start`);
    starting.current.delete(card.id);
  };
  const place = (repo: string, card: Card) => {
    const all = data[repo]?.notes?.cards ?? [];
    const others = all.filter((c) => c.id !== card.id);
    // The next card of the same project: each project keeps its own order.
    const from = cards.findIndex((c) => c.card.id === before);
    const next = from < 0 ? undefined : cards.slice(from).find((c) => c.repo === repo && c.card.id !== card.id);
    const index = next ? others.findIndex((c) => c.id === next.card.id) : others.length;
    if (all[index]?.id !== card.id) void act(repo, "POST", `/board/cards/${card.id}/move`, { index });
  };
  const resolve = (row: BoardRow) => {
    const annotations: Annotation[] = data[row.repo]?.notes?.annotations ?? [];
    const first = taskInput(row.task, annotations);
    if (first) void act(row.repo, "PATCH", `/annotations/${threadRoot(first, annotations).id}`, { status: "resolved" });
  };

  const drop = (to: Column) => {
    const held = holding.current;
    const does = dropped(held, to);
    if (held && "card" in held) {
      if (does === "place") place(held.repo, held.card);
      if (does === "start") void start(held.repo, held.card);
    } else if (held) {
      const { repo, task } = held.row;
      if (does === "pick") open(held.row);
      if (does === "again") setAgain(keyOf(held.row));
      if (does === "ask") go({ kind: "task", repo, task: task.id });
      if (does === "review") go({ kind: "review", repo, task: task.id });
      if (does === "resolve") resolve(held.row);
    }
    letGo();
  };
  const letGo = () => {
    holding.current = null;
    setHeld(null);
    setOver(null);
    setBefore("");
  };
  const drags = (what: Held, id: string) => ({
    draggable: true,
    onDragStart: (e: DragEvent) => {
      e.dataTransfer.effectAllowed = "move";
      e.dataTransfer.setData("application/x-codenib-card", id);
      holding.current = what;
      // Safari takes the picture of the card first, and only then the change.
      window.setTimeout(() => setHeld(holding.current));
    },
    onDragEnd: letGo,
  });

  return (
    <>
      {COLUMNS.map(({ key, label }) => {
        const mine = (
          key === "todo"
            ? []
            : [
                ...rows.filter((r) => columnOf(r) === key).map((row) => ({ row, at: Date.parse(row.task.created) || 0 })),
                ...items.filter((i) => columnOfItem(i) === key).map((item) => ({ item, at: item.at })),
              ]
        ).sort((a, b) => b.at - a.at);
        const does = dropped(held, key);
        const n = key === "todo" ? cards.length : mine.length;
        return (
          <section
            key={key}
            className={cn("board-col", does && "takes", does && over === key && "is-over")}
            aria-label={label}
            onDragOver={(e) => {
              if (!dropped(holding.current, key)) return;
              e.preventDefault();
              e.dataTransfer.dropEffect = "move";
              setOver(key);
              if (key === "todo") setBefore(cardBelow(e));
            }}
            onDragLeave={(e) => !e.currentTarget.contains(e.relatedTarget as Node | null) && setOver((was) => (was === key ? null : was))}
            onDrop={(e) => {
              if (!dropped(holding.current, key)) return;
              e.preventDefault();
              drop(key);
            }}
          >
            <h2 className="board-head">
              {label} <span className="inbox-n">{n}</span>
              {key === "todo" && workable.length > 0 && (
                <Button size="icon" variant="ghost" className="board-new" aria-label="New card" title="Write down something to do" onClick={() => setEditing({ repo: project ?? (several ? "" : workable[0].path) })}>
                  <Plus />
                </Button>
              )}
              {does && does !== "place" && <span className="board-does">{SAYS[does]}</span>}
            </h2>
            {key === "todo" &&
              cards.map(({ card, repo, repoName, up }) => (
                <Item
                  key={card.id}
                  id={card.id}
                  className={cn(over === "todo" && before === card.id && "is-before", held && "card" in held && held.card.id === card.id && "is-held")}
                  onOpen={() => setEditing({ repo, card })}
                  drags={up ? drags({ card, repo }, card.id) : undefined}
                  project={named && repoName}
                  title={card.text}
                  detail={[makersOf(card), card.mode === "plan" && "plans first"].filter(Boolean).join(" · ")}
                  end={
                    up && <Button
                      size="icon"
                      variant="ghost"
                      className="board-start"
                      aria-label={`Start: ${card.text.split("\n")[0].slice(0, 80)}`}
                      title={card.takes?.length ? `Start it: runs ${card.takes.length + 1} agents${card.compare?.agent ? ", then one that compares" : ""}` : "Start it"}
                      onClick={(e) => {
                        e.stopPropagation();
                        void start(repo, card);
                      }}
                    >
                      <Play />
                    </Button>
                  }
                >
                  {!!card.takes?.length && <span className="board-limit">Runs {card.takes.length + 1} agents, for you to pick one</span>}
                  {card.limits.only && <span className="board-limit">Only {card.limits.only.join(", ")}</span>}
                  {card.limits.command && <span className="board-limit">Has to pass {card.limits.command}</span>}
                </Item>
              ))}
            {mine.map((one) => {
              if ("item" in one) {
                const { item } = one;
                return (
                  <Item
                    key={item.id}
                    id={item.id}
                    onOpen={item.open}
                    kind={item.from === "versions" && <Kind from="versions">{item.kind}</Kind>}
                    source={item.from === "docs" || item.from === "github" ? item : undefined}
                    project={named && item.repoName}
                    mark={<StatusMark status={item.need} still={item.seen} />}
                    title={item.from === "github" ? item.title.trim().split("\n", 1)[0].replace(/`([^`]+)`/g, "$1") : item.title}
                    detail={[item.from !== "versions" && item.kind, item.detail].filter(Boolean).join(" · ")}
                    end={item.archive && <ArchiveIt title={item.title} onClick={item.archive} />}
                  />
                );
              }
              const { row } = one;
              const lone = !row.versions.length;
              const wrong = lone && key === "review" ? [beyondLimits(row.task), whatFailed(row.task)].filter((w) => !!w) : [];
              const unsure = lone && row.task.status === "needs_review" ? notVerified(row.task) : null;
              return (
                <Item
                  key={`${row.repo}:${row.task.id}`}
                  id={row.task.id}
                  className={cn(held && "row" in held && held.row.task.id === row.task.id && "is-held")}
                  onOpen={() => open(row)}
                  drags={key === "review" ? drags({ row, from: key }, row.task.id) : undefined}
                  kind={lone ? isChecking(row.task) && <Kind from="checks">Checking</Kind> : <Kind from="versions">{row.versions.length} versions</Kind>}
                  mark={<StatusMark status={row.need} />}
                  project={named && row.repoName}
                  title={row.title}
                  detail={(key !== "done" && row.what) || agentName(row.task.agent)}
                  end={
                    <>
                      {dropped({ row, from: key }, "done") === "resolve" && (
                        <Button size="icon" variant="ghost" className="board-start" aria-label={`Done: ${row.title}`} title="Done with this answer" onClick={() => resolve(row)}>
                          <Check />
                        </Button>
                      )}
                      <ArchiveIt title={row.title} stops={row.stops} onClick={() => archive(row)} />
                      {row.docs.length > 0 && (
                        <button type="button" className="board-docs" onClick={() => go({ kind: "docupdate", repo: row.repo, id: row.docs[0].id })}>
                          <Kind from="docs">
                            {row.docs.length} doc {row.docs.length === 1 ? "update" : "updates"}
                          </Kind>
                        </button>
                      )}
                    </>
                  }
                >
                  {unsure && (
                    <span className="board-unsure" title={unsure}>
                      <CircleDashed aria-hidden="true" />
                      Not verified
                    </span>
                  )}
                  {wrong.map((w) => (
                    <span key={w.words} className="board-wrong" title={w.detail}>
                      <AlertTriangle aria-hidden="true" />
                      {w.words[0].toUpperCase() + w.words.slice(1)}
                    </span>
                  ))}
                </Item>
              );
            })}
          </section>
        );
      })}
      {editing && (
        <CardDialog
          repo={editing.repo}
          card={editing.card}
          projects={workable}
          here={project ? repos.map((r) => r.path) : undefined}
          onClose={() => setEditing(null)}
        />
      )}
      {sentBack && <AgainDialog key={again} row={sentBack} onClose={() => setAgain("")} />}
    </>
  );
}

/** The card the pointer is above the middle of, by its id; "" for none. */
function cardBelow(e: DragEvent): string {
  for (const el of e.currentTarget.querySelectorAll<HTMLElement>("[data-card]")) {
    const { top, height } = el.getBoundingClientRect();
    if (e.clientY < top + height / 2) return el.dataset.card!;
  }
  return "";
}

const ICONS = { docs: FileText, github: Github, checks: ListChecks, versions: Layers };

/** What a card is, or what is done to it, where that is not plain from it. */
function Kind({ from, children }: { from: keyof typeof ICONS; children: ReactNode }) {
  const Icon = ICONS[from];
  return (
    <span className={`board-kind is-${from}`}>
      <Icon aria-hidden="true" />
      <span>{children}</span>
    </span>
  );
}

/** A div, as a button cannot be dragged by its words in every browser. */
function Item({ id, className, project, kind, source, title, detail, mark, end, drags, onOpen, children }: {
  id: string;
  className?: string;
  /** Whose it is, where the board shows several projects. */
  project?: string | false;
  kind?: ReactNode;
  /** Where one that is no thread is from: its sign stands in the corner. */
  source?: { from?: keyof typeof ICONS; kind: string };
  title: string;
  detail: string;
  mark?: ReactNode;
  end?: ReactNode;
  drags?: object;
  onOpen: () => void;
  children?: ReactNode;
}) {
  const onKeyDown = (e: KeyboardEvent) => {
    if (e.target !== e.currentTarget || (e.key !== "Enter" && e.key !== " ")) return;
    e.preventDefault();
    onOpen();
  };
  return (
    <div className={cn("board-card", className)} data-card={id} {...drags}>
      <div className="board-open" role="button" tabIndex={0} onClick={onOpen} onKeyDown={onKeyDown}>
        {(project || kind) && (
          <span className="board-top">
            {project && (
              <span className="board-project" title={project}>
                {project}
              </span>
            )}
            {kind}
          </span>
        )}
        <span className="board-title">
          {mark}
          <span>{title}</span>
        </span>
        <span className="board-detail">{detail.replace(/ · /g, "\u00a0· ")}</span>
        {children}
      </div>
      {source?.from && <Source from={source.from} kind={source.kind} />}
      {end}
    </div>
  );
}

function Source({ from, kind }: { from: keyof typeof ICONS; kind: string }) {
  const Icon = ICONS[from];
  return (
    <span className={`board-source is-${from}`} role="img" aria-label={kind} title={kind}>
      <Icon />
    </span>
  );
}

function ArchiveIt({ title, stops, onClick }: { title: string; stops?: boolean; onClick: () => void }) {
  return (
    <Button size="icon" variant="ghost" className="board-start board-archive" aria-label={`${stops ? "Stop and archive" : "Archive"}: ${title.slice(0, 80)}`} title={stops ? "Stop and archive it" : "Archive it"} onClick={onClick}>
      <Archive />
    </Button>
  );
}

/** Who does a card: "Claude Code and Codex", each named once. */
function makersOf(card: Card): string {
  return [...new Set([card, ...(card.takes ?? [])].map((m) => agentName(m.agent)))].join(", ");
}

const pathsIn = (text: string) => text.split(/[\n,]/).map((p) => p.trim()).filter(Boolean);

const makerOf = ({ agent, model, effort, mode }: Maker): Maker => ({ agent, model, effort, mode });

/** An agent with what the person last chose for it. */
const usual = (agent: WriterId): Maker => ({ agent, model: taskModel(agent), effort: taskEffort(agent), mode: taskMode(agent) });

function By({ repo, maker, onChange }: { repo: string; maker: Maker; onChange: (change: Partial<Maker>) => void }) {
  const settings: Settings = { ...maker, agent: maker.agent as WriterId, modes: true, set: onChange };
  return (
    <>
      <AgentPick repo={repo} agent={settings.agent} onPick={(agent) => onChange(usual(agent))} />
      <SettingPicks repo={repo} settings={settings} />
    </>
  );
}

/** Whether an agent compares the versions once all are done, and which. */
function ComparedBy({ repo, maker, on, onSwitch, onChange }: { repo: string; maker: Maker; on: boolean; onSwitch: (on: boolean) => void; onChange: (maker: Maker) => void }) {
  const agent = maker.agent as WriterId;
  const settings: Settings = { ...maker, agent, modes: false, set: (change) => onChange({ ...maker, ...change }) };
  return (
    <div className="card-compare" role="group" aria-label="Compare them">
      <label title="One more agent reads them against each other. You still pick">
        <Switch size="sm" checked={on} onCheckedChange={onSwitch} />
        Compare them when all are done
      </label>
      {on && (
        <div className="card-by">
          <AgentPick repo={repo} agent={agent} apart title="The agent that compares them" onPick={(id) => onChange(comparing(id))} />
          <SettingPicks repo={repo} settings={settings} />
        </div>
      )}
    </div>
  );
}

/** The card a row is of, whichever of its versions stands for it. */
const keyOf = (row: BoardRow) => `${row.repo} ${row.task.take?.card}`;

/** Send the versions of a card back to work: with words for them, or with none
 *  to do the task once more. Each goes on in its own conversation. */
function AgainDialog({ row: { repo, title, versions }, onClose }: { row: BoardRow; onClose: () => void }) {
  const { data, call, refreshNotes, refreshCheckouts } = useStore();
  const annotations = data[repo]?.notes?.annotations ?? [];
  const all = versions.map((task) => ({ task, can: goesOn(task, annotations) }));
  const [chosen, setTo] = useState(() => all.filter((v) => v.can).map((v) => v.task.id));
  const to = all.filter((v) => v.can && chosen.includes(v.task.id)).map((v) => v.task.id);
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const words = text.trim();
  const ready = to.length > 0 && !sending;
  // Closing takes nothing back of what is being sent.
  const close = () => !sending && onClose();
  const send = async () => {
    if (!ready) return;
    setSending(true);
    const unsent: string[] = [];
    for (const { task } of all.filter((v) => to.includes(v.task.id))) {
      try {
        await followUp(call, data[repo], repo, task, words || TRY_AGAIN);
      } catch (e) {
        unsent.push(task.id);
        toast.error(`Version ${task.take?.n}: ${message(e)}`);
      }
    }
    // First the dialog: its card moves on with what is asked for now.
    if (!unsent.length) onClose();
    await Promise.all([refreshNotes(repo), refreshCheckouts(repo)]);
    if (!unsent.length) return;
    // The words stay, for those that did not get them.
    setTo(unsent);
    setSending(false);
  };
  return (
    <Dialog open onOpenChange={(open) => !open && close()}>
      <DialogContent className="add-dialog card-dialog">
        <DialogHeader>
          <DialogTitle>Back to work</DialogTitle>
          <DialogDescription className="again-title" title={title}>
            {title}
          </DialogDescription>
        </DialogHeader>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void send();
          }}
        >
          <Textarea
            autoFocus
            value={text}
            placeholder="What to do next. Leave it empty to have the task done again."
            aria-label="What to do next"
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
                e.preventDefault();
                void send();
              }
            }}
          />
          <div className="again-to" role="group" aria-label="Which versions">
            {all.map(({ task, can }) => (
              <label key={task.id}>
                <Checkbox
                  checked={to.includes(task.id)}
                  disabled={!can || sending}
                  onCheckedChange={(on) => setTo((was) => (on ? [...was, task.id] : was.filter((id) => id !== task.id)))}
                />
                <span>
                  Version {task.take?.n}
                  <small>{[madeBy(task), can || !hasEnded(task) ? said(task, outcomeOf(task, annotations)).words : "Its conversation cannot go on"].join(" · ")}</small>
                </span>
              </label>
            ))}
          </div>
          <DialogFooter className="card-foot">
            <Button type="button" variant="ghost" disabled={sending} onClick={close}>
              Cancel
            </Button>
            <Button type="submit" disabled={!ready} title={to.length ? `Runs ${to.length} ${to.length === 1 ? "agent" : "agents"}` : "Choose a version first"}>
              {words ? "Send" : "Try again"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** Write a card, or rewrite one. *repo* is "" where the person says which
 *  project it is for: with several, none is taken for granted. */
function CardDialog({ repo: first, card, projects, here, onClose }: { repo: string; card?: Card; projects: RepoView[]; here?: string[]; onClose: () => void }) {
  const { data, call, open: openProject, refreshNotes, taskAgent } = useStore();
  const [repo, setRepo] = useState(first);
  const its = projects.find((p) => p.path === repo);
  const nameOf = (p: RepoView) => [p.name, placeName(p, projects.filter((o) => projectKey(o) === projectKey(p)))].filter(Boolean).join(" · ");
  const notes = data[repo]?.notes;
  // A card is kept, and started, by its project's own CodeNib.
  const up = !!notes?.cards;
  useEffect(() => {
    if (repo && !up) openProject(repo);
    // Once for each project chosen: one that fails is not tried again and again.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [repo]);
  const failed = its?.status === "failed" ? its.error || "CodeNib stopped" : data[repo]?.error;
  const waits =
    !its || up ? "" : failed ? `${its.name} did not open: ${failed}` : notes ? `The CodeNib of ${nameOf(its)} is older and has no cards. Update it first.` : `Opening ${its.name}…`;
  const [text, setText] = useState(card?.text ?? "");
  const [only, setOnly] = useState((card?.limits.only ?? []).join(", "));
  const [command, setCommand] = useState(card?.limits.command ?? "");
  /** Who makes each version, the first being the card's own. */
  const [makers, setMakers] = useState<Maker[]>(() => (card ? [card, ...(card.takes ?? [])].map(makerOf) : [usual(taskAgent)]));
  const [saving, setSaving] = useState(false);
  const put = (at: number, change: Partial<Maker>) => setMakers((was) => was.map((m, i) => (i === at ? { ...m, ...change } : m)));
  // A project whose CodeNib is older makes one version.
  const most = data[repo]?.notes?.takes ?? 1;
  const used = makers.slice(0, most);
  const several = used.length > 1;
  const asks = several && used.some((m) => !worksAlone(m.mode));
  // A card that had several keeps what it says; any other goes by the setting.
  const by = useCompareBy();
  const had = card?.takes?.length ? card.compare : undefined;
  const [compares, setCompares] = useState(() => (card?.takes?.length ? !!card.compare?.agent : by.on));
  const [chosen, setChosen] = useState<Maker | null>(() => (had?.agent ? makerOf(had as Maker) : null));
  const agentsHere = useAgentsAt(repo);
  const comparer = chosen ?? comparing(comparers(used.map((m) => m.agent), agentsHere, by)[0] ?? (used[0].agent as WriterId), by);
  const send = async (method: "POST" | "PUT" | "DELETE", start = false) => {
    const path = repoPath(data[repo], `/board/cards${card ? `/${card.id}` : ""}`);
    if (!path || saving) return;
    setSaving(true);
    try {
      const kept = await call<Card>(repo, method, path, method === "DELETE" ? undefined : { text, ...used[0], ...(most > 1 && { takes: used.slice(1), compare: several && compares ? comparer : null }), only: pathsIn(only), command });
      // It is written down by now: one that cannot start waits in To do.
      if (start) await call(repo, "POST", `${path}/${kept.id}/start`).catch((e) => toast.error(message(e)));
      await refreshNotes(repo);
      if (its && here && !here.includes(repo)) toast(`It is on the board of ${its.name}`);
      onClose();
    } catch (e) {
      toast.error(message(e));
      setSaving(false);
    }
  };
  const ready = !!text.trim() && up && !asks && !saving;
  /** What Return does: a new card starts, one that waits is only rewritten. */
  const save = () => void (ready && send(card ? "PUT" : "POST", !card));
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="add-dialog card-dialog">
        <DialogHeader>
          <DialogTitle>{card ? "Card" : "New card"}</DialogTitle>
          <DialogDescription>{card ? `It waits in To do${its && projects.length > 1 ? ` of ${its.name}` : ""} until you start it.` : "Start it now, or keep it in To do for later."}</DialogDescription>
        </DialogHeader>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            save();
          }}
        >
          <Textarea
            autoFocus
            value={text}
            placeholder="What is to be done"
            aria-label="What is to be done"
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
                e.preventDefault();
                save();
              }
            }}
          />
          <div className="card-by">
            {!card && projects.length > 1 && (
              <Pick icon={<FolderGit2 />} label={its ? nameOf(its) : "Choose a project"} title="The project it is for">
                {projects.map((p) => (
                  <Choice key={p.path} on={p.path === repo} label={nameOf(p)} onPick={() => setRepo(p.path)} />
                ))}
              </Pick>
            )}
            {most > 1 && (
              <Pick icon={<Layers />} label={several ? `${used.length} versions` : "1 version"} title="How many times it is done, for you to pick one">
                {Array.from({ length: most }, (_, i) => i + 1).map((n) => (
                  <Choice
                    key={n}
                    on={n === used.length}
                    label={n === 1 ? "1 version" : `${n} versions`}
                    detail={n === 1 ? undefined : `runs ${n} agents`}
                    onPick={() => setMakers((was) => Array.from({ length: n }, (_, i) => was[i] ?? was[0]))}
                  />
                ))}
              </Pick>
            )}
            {!several && <By repo={repo} maker={used[0]} onChange={(change) => put(0, change)} />}
          </div>
          {several && (
            <ol className="card-makers">
              {used.map((m, i) => (
                <li key={i} className="card-by" aria-label={`Version ${i + 1}`}>
                  <span className="card-n">{i + 1}</span>
                  <By repo={repo} maker={m} onChange={(change) => put(i, change)} />
                </li>
              ))}
            </ol>
          )}
          {several && <ComparedBy repo={repo} maker={comparer} on={compares} onSwitch={setCompares} onChange={setChosen} />}
          {waits && (
            <p className={cn("card-asks", !failed && !notes && "is-calm")} role="status">
              {waits}
            </p>
          )}
          {asks && (
            <p className="card-asks" role="status">
              Several versions need Auto or Bypass permissions: in another mode each of them would stop to ask you.
            </p>
          )}
          <label className="card-field">
            <span>May change only</span>
            <Input value={only} placeholder="Any file" onChange={(e) => setOnly(e.target.value)} spellCheck={false} />
            <small>Files or folders, with commas: src/auth, docs/*.md</small>
          </label>
          <label className="card-field">
            <span>Has to pass</span>
            <Input value={command} placeholder="The project's tests" onChange={(e) => setCommand(e.target.value)} spellCheck={false} />
            <small>
              {several && !command.trim()
                ? "Tells good versions from bad ones. Without it, only the project's tests do, if it has any."
                : "A command CodeNib runs in the change's worktree when the agent is done"}
            </small>
          </label>
          <DialogFooter className="card-foot">
            {card && (
              <Button type="button" variant="ghost" className="card-delete" disabled={saving || !up} onClick={() => void send("DELETE")}>
                Delete
              </Button>
            )}
            <Button type="button" variant="ghost" onClick={onClose}>
              Cancel
            </Button>
            {!card && (
              <Button type="button" variant="outline" disabled={!ready} onClick={() => void send("POST")}>
                Add to To do
              </Button>
            )}
            <Button type="submit" disabled={!ready} title={!its ? "Choose its project first" : card ? undefined : several ? `Runs ${used.length} agents${compares ? ", then one that compares" : ""}` : "Its agent starts now"}>
              {card ? "Save" : "Start"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
