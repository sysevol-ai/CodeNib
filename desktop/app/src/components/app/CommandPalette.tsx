import {
  AlignVerticalJustifyCenter,
  ArrowLeft,
  TextSearch,
  Braces,
  ArrowRight,
  FileCode2,
  FileText,
  FolderGit2,
  Globe,
  History,
  Columns3,
  Keyboard,
  ListTree,
  MessageCircleQuestion,
  PanelLeft,
  MessageSquare,
  Plus,
  SquarePen,
  SquareTerminal,
  UserRound,
  Waypoints,
} from "lucide-react";
import { useEffect, useMemo, useState, type ReactNode } from "react";
import {
  CommandDialog,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
  CommandShortcut,
} from "@/components/ui/command";
import { Kbd } from "@/components/ui/kbd";
import { choosePython, isPython } from "@/lib/environment";
import { rankBy } from "@/lib/fileMatch";
import { askAgent, closeAgent, isAgentOpen, showAgent } from "@/lib/agent";
import { toggleSidebar } from "@/lib/panes";
import type { RepoView } from "@/lib/backend";
import { placeName, projectsOnce, THIS_MAC } from "@/lib/machines";
import { agentName, ago, laneNeed, lanesOf, recentThreads, taskNeed, taskTitle } from "@/lib/model";
import { WEB } from "@/lib/openFiles";
import { checkoutOf, usePlaceFiles, useShown, withPlace } from "@/lib/places";
import { ownThread } from "@/lib/newThreads";
import { repoPath, threadView, useStore } from "@/lib/store";
import { prefetchFile } from "@/lib/fileCache";
import { prefetchOnHover } from "@/lib/pageCache";
import { toggleTypewriter } from "@/lib/look";
import { Marked } from "./Marked";
import { StatusMark } from "./StatusMark";

interface Command {
  id: string;
  title: string;
  /** More words it is found by. */
  words?: string;
  icon: ReactNode;
  keys?: string[];
  run: () => void;
}

function Keys({ keys }: { keys?: string[] }) {
  if (!keys) return null;
  return (
    <CommandShortcut className="palette-keys">
      {keys.map((k) => (
        <Kbd key={k}>{k}</Kbd>
      ))}
    </CommandShortcut>
  );
}

/** ⌘K: pages, files, tasks and commands of the repository in view, ranked
 *  together as a file finder ranks; ⌘P opens it on files alone. On a page,
 *  what matches nothing can be asked of the agent instead. */
/** A line of the checkout holding the typed words, as /search-text answers it. */
type TextHit = { file: string; line: number; text: string; column: number };

/** A found line without its indent, the words marked where they start. */
function FoundLine({ hit, length }: { hit: TextHit; length: number }) {
  const indent = hit.text.length - hit.text.trimStart().length;
  const text = hit.text.slice(indent);
  const at = hit.column - indent;
  if (at < 0) return <>{text}</>;
  // Found far along a line, it starts a few words before: what was looked for
  // is not to be behind the "…" that ends the row.
  const from = at + length > 36 ? text.lastIndexOf(" ", Math.max(0, at - 12)) + 1 : 0;
  return (
    <>
      {from > 0 && "… "}
      {text.slice(from, at)}
      <mark className="match">{text.slice(at, at + length)}</mark>
      {text.slice(at + length)}
    </>
  );
}

/** A definition the symbol graph recorded, as /symbols answers it. */
type SymbolHit = { name: string; kind: string; file: string; line: number };

interface StepHit {
  task: string;
  seq: number;
  kind: string;
  snippet: string;
}

/** Where a thread is and when it was last touched. The age is a reading, as
 *  it is in the sidebar, so it has an element of its own. */
function Touched({ where, at }: { where: (string | false | null | undefined)[]; at: string }) {
  const place = where.filter(Boolean).join(" · ");
  const age = ago(at);
  return (
    <span className="palette-dir">
      {place}
      {place && age && " · "}
      {age && <span className="palette-age">{age}</span>}
    </span>
  );
}

export function CommandPalette() {
  const {
    palette,
    setPalette,
    view,
    repos,
    projects,
    askCodeNib,
    data,
    go,
    goBack,
    goForward,
    open,
    openAdd,
    openFromGitHub,
    setAccountsOpen,
    startTask,
    setShortcutsOpen,
    loadFiles,
    taskAgent,
    call,
  } = useStore();
  const [query, setQuery] = useState("");
  const here = "repo" in view ? view.repo : repos.find((r) => r.status === "ready")?.path;
  const d = here ? data[here] : undefined;
  const filesOnly = palette.mode === "files";
  const tasksOnly = palette.mode === "tasks";
  // One kind of thing is looked for: nothing else is searched or listed.
  const only = filesOnly || tasksOnly;
  // The outline of the file shown is its own palette (OutlinePalette).
  const isOpen = palette.open && palette.mode !== "outline";
  const onFile = view.kind === "files" && !!view.file;
  // Words that find nothing can go to the agent panel instead.
  const askOn = !only && (view.kind === "files" || view.kind === "page");
  const checkout = "checkout" in view ? view.checkout : undefined;
  const { at } = useShown(here ?? "", checkout);
  const files = usePlaceFiles(here, at);

  useEffect(() => {
    if (palette.open && here && !d?.files) void loadFiles(here);
  }, [palette.open, here, d?.files, loadFiles]);
  // Opened from the path bar: start from the folder clicked.
  useEffect(() => {
    if (!isOpen || !palette.query) return;
    setQuery(palette.query);
    // The caret after the folder, so typing narrows it instead of replacing it.
    const at = palette.query.length;
    const frame = window.requestAnimationFrame(() =>
      window.setTimeout(() => document.querySelector<HTMLInputElement>("[cmdk-input]")?.setSelectionRange(at, at), 0),
    );
    return () => window.cancelAnimationFrame(frame);
  }, [isOpen, palette.query]);

  const close = () => {
    setPalette({ open: false });
    setQuery("");
  };
  const run = (work: () => void) => () => {
    close();
    work();
  };

  const pages = useMemo(
    () => [
      ...(d?.tree?.docs ?? []).map((doc) => ({
        id: doc.id,
        title: doc.path === "README.md" ? "README" : doc.title,
      })),
    ],
    [d?.tree],
  );
  const paths = useMemo(() => (files ?? []).map((f) => f.path), [files]);
  const annotations = d?.notes?.annotations ?? [];
  const tasks = (d?.notes?.tasks ?? []).filter((t) => t.status !== "rejected");
  // The versions of one card are found once, and compared.
  const lanes = lanesOf(tasks);
  const everyTask = useMemo(
    () =>
      !tasksOnly
        ? []
        : repos
            .flatMap((r) => (data[r.path]?.notes ? recentThreads(data[r.path]!.notes!) : []).map((t) => ({ ...t, repo: r })))
            .sort((a, b) => b.at.localeCompare(a.at)),
    [tasksOnly, repos, data],
  );

  const q = query.trim();
  const commands: Command[] = [
    {
      id: "new-task",
      title: "New thread",
      words: "agent change ask start",
      icon: <SquarePen />,
      keys: ["⌘", "N"],
      run: () => startTask(here),
    },
    {
      id: "find-task",
      title: "Go to a task",
      words: "thread conversation find switch",
      icon: <MessageSquare />,
      keys: ["⌘", "T"],
      run: () => setPalette({ open: true, mode: "tasks" }),
    },
    {
      id: "inbox",
      title: "Board",
      words: "inbox tasks review",
      icon: <Columns3 />,
      keys: ["⌘", "I"],
      run: () => go({ kind: "inbox" }),
    },
    ...(onFile
      ? [
          {
            id: "outline",
            title: "Go to a symbol in this file",
            words: "outline function class method definition jump",
            icon: <ListTree />,
            keys: ["⌘", "J"],
            run: () => setPalette({ open: true, mode: "outline" }),
          },
        ]
      : []),
    {
      id: "back",
      title: "Back",
      icon: <ArrowLeft />,
      keys: ["⌘", "["],
      run: () => void goBack(),
    },
    {
      id: "forward",
      title: "Forward",
      icon: <ArrowRight />,
      keys: ["⌘", "]"],
      run: goForward,
    },
    {
      id: "sidebar",
      title: "Show or hide the sidebar",
      icon: <PanelLeft />,
      keys: ["⌘", "\\"],
      run: toggleSidebar,
    },
    {
      id: "task-pane",
      title: "Show or hide the task beside a file",
      words: "agent conversation pane panel",
      icon: <MessageSquare />,
      keys: ["⌥", "⌘", "\\"],
      run: () => (isAgentOpen() ? closeAgent() : showAgent()),
    },
    ...(here
      ? [
          {
            id: "web",
            title: "The project's web page",
            words: "browser preview localhost server site",
            icon: <Globe />,
            // A thread's page is served from its own worktree.
            run: () => {
              const its = view.kind === "task" ? tasks.find((t) => t.id === view.task)?.worktree : undefined;
              go({ kind: "files", repo: here, page: "", file: WEB, checkout: its ? checkoutOf(here, its) : checkout });
            },
          },
        ]
      : []),
    ...(here
      ? [
          {
            id: "replay",
            title: view.kind === "files" && view.file ? "Play back this file" : "Time machine: play back the project",
            words: "history commits replay timeline git evolution",
            icon: <History />,
            keys: ["⇧", "⌘", "H"],
            run: () => go({ kind: "replay", repo: here, ...(view.kind === "files" && view.file ? { file: view.file } : {}) }),
          },
        ]
      : []),
    ...(here && paths.some(isPython)
      ? [
          {
            id: "python",
            title: "Choose the Python for commands and tests…",
            words: "environment venv conda interpreter",
            icon: <SquareTerminal />,
            run: () => choosePython(here),
          },
        ]
      : []),
    {
      id: "typewriter",
      title: "Typewriter scrolling in the editor",
      words: "center centre cursor line middle scroll",
      icon: <AlignVerticalJustifyCenter />,
      run: toggleTypewriter,
    },
    {
      id: "shortcuts",
      title: "Keyboard shortcuts",
      icon: <Keyboard />,
      keys: ["⌘", "/"],
      run: () => setShortcutsOpen(true),
    },
    {
      id: "ask-codenib",
      title: "Ask CodeNib…",
      words: "agent orchestrate threads projects claude codex antigravity assistant",
      icon: <Waypoints />,
      run: () => void askCodeNib(),
    },
    {
      id: "add",
      title: "Open a project…",
      words: "folder open github clone host ssh",
      icon: <Plus />,
      keys: ["⌘", "O"],
      run: () => (query.includes("/") ? openFromGitHub(query) : openAdd()),
    },
    {
      id: "accounts",
      title: "Accounts…",
      words: "github claude codex antigravity agy gemini sign in",
      icon: <UserRound />,
      keys: ["⌘", ","],
      run: () => setAccountsOpen(true),
    },
    // Each project once. Its copy on another machine is meant by words that fit
    // no other, and while the usual one is in view.
    ...projectsOnce(projects, here ?? "").flatMap(({ repo, all }) => {
      const words = (r: RepoView) => `open project ${r.name} ${all.length > 1 ? r.host : ""} ${r.path}`;
      const fit = q ? rankBy(all, words, q) : [repo];
      return (repo.path !== here && fit.includes(repo) ? [repo] : fit.filter((r) => r.path !== here)).map((r) => ({
        id: `repo:${r.path}`,
        title: ["Open " + r.name, placeName(r, all) || (all.length > 1 && THIS_MAC)].filter(Boolean).join(" · "),
        words: words(r),
        icon: <FolderGit2 />,
        run: () => {
          open(r.path);
          ownThread(r.path);
          go({ kind: "start", repo: r.path });
        },
      }));
    }),
  ];

  const foundTasks = tasksOnly ? rankBy(everyTask, (t) => t.title, q, 60) : [];
  const fileHits = !tasksOnly && (q || filesOnly) ? rankBy(paths, (p) => p, q, filesOnly ? 60 : 8) : [];
  const pageHits = only ? [] : rankBy(pages, (p) => `${p.title} ${p.id}`, q, q ? 8 : 12);
  const taskHits = only ? [] : rankBy(lanes, (l) => taskTitle(l.task, annotations), q, q ? 5 : 6);
  const commandHits = only ? [] : rankBy(commands, (c) => `${c.title} ${c.words ?? ""}`, q, q ? 6 : 20);
  // The first result is highlighted as the query changes, and the list
  // starts at the top, so ↩ takes the best match. Before anything is typed
  // the tasks lead: going back to one is what the palette is opened for most.
  const first =
    [
      !q && taskHits[0] && `task ${taskHits[0].task.id}`,
      foundTasks[0] && `task ${foundTasks[0].id}`,
      pageHits[0] && `page ${pageHits[0].id}`,
      fileHits[0] && `file ${fileHits[0]}`,
      taskHits[0] && `task ${taskHits[0].task.id}`,
      commandHits[0] && `command ${commandHits[0].id}`,
      askOn && q && `ask ${query}`,
    ].find(Boolean) || "";
  // Words in what tasks' agents said, ran, read or edited, and in the
  // person's messages: asked of the service as the query settles.
  const [stepHits, setStepHits] = useState<StepHit[]>([]);
  const searchPath = here ? repoPath(d, "/task-search") : null;
  useEffect(() => {
    setStepHits([]);
    if (only || q.length < 3 || !searchPath || !here) return;
    let live = true;
    const timer = window.setTimeout(() => {
      call<{ hits: StepHit[] }>(here, "GET", `${searchPath}?q=${encodeURIComponent(q)}`)
        .then((r) => live && setStepHits(r.hits ?? []))
        .catch(() => undefined);
    }, 200);
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
  }, [q, only, searchPath, here, call]);
  // Definitions (functions, classes, methods) whose name matches, from the
  // symbol graph: as an editor's go-to-symbol, beside the files.
  const [symbolHits, setSymbolHits] = useState<SymbolHit[]>([]);
  const symbolPath = here ? repoPath(d, withPlace("/symbols", at)) : null;
  useEffect(() => {
    setSymbolHits([]);
    if (only || q.length < 2 || !symbolPath || !here) return;
    let live = true;
    const timer = window.setTimeout(() => {
      call<{ available: boolean; symbols: SymbolHit[] }>(
        here,
        "GET",
        `${symbolPath}${at ? "&" : "?"}q=${encodeURIComponent(q)}&limit=8`,
      )
        .then((r) => live && setSymbolHits(r.available ? (r.symbols ?? []) : []))
        .catch(() => undefined);
    }, 120);
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
  }, [q, only, symbolPath, here, call]);
  // Lines of the files that hold the words, as an editor's project search.
  const [textHits, setTextHits] = useState<TextHit[]>([]);
  const textPath = here ? repoPath(d, withPlace("/search-text", at)) : null;
  useEffect(() => {
    setTextHits([]);
    if (only || q.length < 3 || !textPath || !here) return;
    let live = true;
    const timer = window.setTimeout(() => {
      call<{ hits: TextHit[] }>(here, "GET", `${textPath}${at ? "&" : "?"}q=${encodeURIComponent(q)}&limit=30`)
        .then((r) => live && setTextHits(r.hits ?? []))
        .catch(() => undefined);
    }, 200);
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
  }, [q, only, textPath, here, call]);
  // More than one word is often a question about the code: the definitions it
  // is most likely about, from the ranked index the repository already has.
  const [relatedHits, setRelatedHits] = useState<SymbolHit[]>([]);
  const relatedPath = here ? repoPath(d, withPlace("/related-code", at)) : null;
  useEffect(() => {
    setRelatedHits([]);
    if (only || !/\S\s+\S/.test(q) || !relatedPath || !here) return;
    let live = true;
    const timer = window.setTimeout(() => {
      call<{ hits: SymbolHit[] }>(here, "GET", `${relatedPath}${at ? "&" : "?"}q=${encodeURIComponent(q)}`)
        .then((r) => live && setRelatedHits(r.hits ?? []))
        .catch(() => undefined);
    }, 120);
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
  }, [q, only, relatedPath, here, call]);
  const shownTasks = new Set(taskHits.flatMap((l) => [l.task, ...l.versions, ...(l.compare ? [l.compare] : [])]).map((t) => t.id));
  const steps = stepHits.filter((h) => !shownTasks.has(h.task) && tasks.some((t) => t.id === h.task)).slice(0, 6);

  const [selected, setSelected] = useState("");
  useEffect(() => {
    setSelected(first);
    document.querySelector(".palette [cmdk-list]")?.scrollTo({ top: 0 });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [query, palette.mode, palette.open]);
  const openFile = (file: string) => here && go({ kind: "files", repo: here, page: "", file, checkout });

  const tasksFound = taskHits.length > 0 && here && (
  <CommandGroup heading="Tasks">
    {taskHits.map(({ task: t, versions, compare }) => (
      <CommandItem
        key={t.id}
        value={`task ${t.id}`}
        onSelect={run(() => go(versions.length ? { kind: "versions", repo: here, card: t.take!.card! } : { kind: "task", repo: here, task: t.id }))}
      >
        <StatusMark status={laneNeed({ task: t, versions, compare }, annotations)} />
        <span className="palette-task">
          <Marked text={taskTitle(t, annotations)} query={q} />
        </span>
      </CommandItem>
    ))}
  </CommandGroup>
);
  const commandGroup = commandHits.length > 0 && (
    <CommandGroup heading="Commands">
      {commandHits.map((c) => (
        <CommandItem key={c.id} value={`command ${c.id}`} onSelect={run(c.run)}>
          {c.icon}
          {c.title}
          <Keys keys={c.keys} />
        </CommandItem>
      ))}
    </CommandGroup>
  );
  const askGroup = askOn && q && (
    <CommandGroup heading={`Ask ${agentName(taskAgent)}`}>
      <CommandItem
        value={`ask ${query}`}
        onSelect={() => {
          setPalette({ open: false });
          setQuery("");
          askAgent(query);
        }}
      >
        <MessageCircleQuestion />
        Ask: {query}
      </CommandItem>
    </CommandGroup>
  );
  const placeholder = tasksOnly
    ? "Go to a task"
    : filesOnly
      ? onFile
        ? "Go to a file, or @ for this file's symbols"
        : "Go to a file"
      : "Search tasks, pages, files, symbols, code and commands";

  return (
    <CommandDialog
      open={isOpen}
      onOpenChange={(o) => (o ? setPalette({ open: true }) : close())}
      title="Search and run"
      description="Jump to a page, file or task, run a command, or ask your agent"
      className="palette"
      showCloseButton={false}
      shouldFilter={false}
      selected={selected}
      onSelectedChange={setSelected}
    >
      <CommandInput
        placeholder={placeholder}
        value={query}
        // "@" alone is the file's symbols, as in other editors.
        onValueChange={(v) => (v === "@" && onFile ? (setQuery(""), setPalette({ open: true, mode: "outline" })) : setQuery(v))}
      />
      <CommandList>
        {q.length > 1 && !only && here && data[here]?.notes?.worktree?.state === "updating" && !data[here]?.notes?.worktree?.updated_at && (
          <p className="op-note">Still reading the project; more will show here soon.</p>
        )}
        <CommandEmpty>
          {askOn ? `Nothing matches. Ask ${agentName(taskAgent)} instead.` : "Nothing matches."}
        </CommandEmpty>
        {/* What Enter runs stands first: what the service finds comes later, and
            would push it down and out of the list. */}
        {first.startsWith("ask ") && askGroup}
        {first.startsWith("command ") && commandGroup}
        {!q && tasksFound}
        {foundTasks.length > 0 && (
          <CommandGroup heading="Tasks">
            {foundTasks.map((t) => (
              <CommandItem
                key={`${t.repo.path} ${t.id}`}
                value={`task ${t.id}`}
                onSelect={run(() => go(threadView(t.repo.path, t, t.id)))}
              >
                <StatusMark status={t.need} />
                <span className="palette-task">
                  <Marked text={t.title} query={q} />
                </span>
                <Touched where={[repos.length > 1 && t.repo.name, t.repo.alias]} at={t.at} />
              </CommandItem>
            ))}
          </CommandGroup>
        )}
        {pageHits.length > 0 && here && (
          <CommandGroup heading={`Docs in ${repos.find((r) => r.path === here)?.name ?? ""}`}>
            {pageHits.map((p) => (
              <CommandItem
                key={p.id}
                value={`page ${p.id}`}
                onSelect={run(() => go({ kind: "page", repo: here, page: p.id, checkout }))}
                onPointerEnter={() => prefetchOnHover(call, here, repoPath(d, `/wiki/${encodeURIComponent(p.id)}`))}
              >
                <FileText />
                <span>
                  <Marked text={p.title} query={q} />
                </span>
              </CommandItem>
            ))}
          </CommandGroup>
        )}
        {fileHits.length > 0 && (
          <CommandGroup heading="Files">
            {fileHits.map((path) => (
              <CommandItem
                key={path}
                value={`file ${path}`}
                onSelect={run(() => openFile(path))}
                onPointerEnter={checkout ? undefined : () => here && prefetchFile(call, here, d?.info?.id, path)}
              >
                <FileCode2 />
                <span>
                  <Marked text={path.split("/").pop() ?? path} query={q} />
                </span>
                <span className="palette-dir">{path.split("/").slice(0, -1).join("/")}</span>
              </CommandItem>
            ))}
          </CommandGroup>
        )}
        {symbolHits.length > 0 && here && (
          <CommandGroup heading="Symbols">
            {symbolHits.map((s) => (
              <CommandItem
                key={`${s.file}:${s.line}:${s.name}`}
                value={`symbol ${s.file}:${s.line}:${s.name}`}
                onSelect={run(() => go({ kind: "files", repo: here, page: "", file: s.file, line: s.line, checkout }))}
              >
                <Braces />
                <span className="palette-file">
                  <Marked text={s.name} query={q} />
                </span>
                <span className="palette-dir">
                  {s.kind} ·{" "}
                  <span className="mono">
                    {s.file}:{s.line}
                  </span>
                </span>
              </CommandItem>
            ))}
          </CommandGroup>
        )}
        {textHits.length > 0 && here && (
          <CommandGroup heading="In files">
            {textHits.map((h) => (
              <CommandItem
                key={`${h.file}:${h.line}`}
                value={`text ${h.file}:${h.line}`}
                onSelect={run(() => go({ kind: "files", repo: here, page: "", file: h.file, line: h.line, checkout }))}
              >
                <TextSearch />
                <span className="palette-line">
                  <FoundLine hit={h} length={q.length} />
                </span>
                <span className="palette-dir mono">
                  {h.file.split("/").pop()}:{h.line}
                </span>
              </CommandItem>
            ))}
          </CommandGroup>
        )}
        {relatedHits.length > 0 && here && (
          <CommandGroup heading="Related code">
            {relatedHits.map((s) => (
              <CommandItem
                key={`${s.file}:${s.line}:${s.name}`}
                value={`related ${s.file}:${s.line}:${s.name}`}
                onSelect={run(() => go({ kind: "files", repo: here, page: "", file: s.file, line: s.line, checkout }))}
              >
                {s.kind === "file" ? (
                  <>
                    <FileCode2 />
                    <span>{s.name}</span>
                    <span className="palette-dir">{s.file.split("/").slice(0, -1).join("/")}</span>
                  </>
                ) : (
                  <>
                    <Braces />
                    <span className="palette-file">{s.name}</span>
                    <span className="palette-dir mono">
                      {s.file}:{s.line}
                    </span>
                  </>
                )}
              </CommandItem>
            ))}
          </CommandGroup>
        )}
        {filesOnly && !files && <p className="palette-wait">Listing the files…</p>}
        {q && tasksFound}
        {steps.length > 0 && here && (
          <CommandGroup heading="In tasks' steps">
            {steps.map((h) => {
              const t = tasks.find((x) => x.id === h.task)!;
              return (
                <CommandItem
                  key={h.task}
                  value={`step ${h.task}`}
                  onSelect={run(() => go({ kind: "task", repo: here, task: h.task }))}
                >
                  <StatusMark status={taskNeed(t, annotations)} />
                  <span className="palette-step">
                    <span className="palette-task">{taskTitle(t, annotations)}</span>
                    <span className="palette-snippet">{h.snippet}</span>
                  </span>
                </CommandItem>
              );
            })}
          </CommandGroup>
        )}
        {!first.startsWith("command ") && commandGroup}
        {!first.startsWith("ask ") && askGroup}
      </CommandList>
    </CommandDialog>
  );
}
