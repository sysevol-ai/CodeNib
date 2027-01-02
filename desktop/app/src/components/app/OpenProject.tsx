import { Folder, FolderOpen, FolderPlus, Github, Laptop, LoaderCircle, Server } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { Command, CommandGroup, CommandInput, CommandItem, CommandList } from "@/components/ui/command";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { backend, listen, message, type CloneProgress } from "@/lib/backend";
import { machinesFor, projectsOnce, THIS_MAC, type Once } from "@/lib/machines";
import { forgetPlacing, stopPlacing, usePlaceProject, usePlacing } from "@/lib/placing";
import { aimThread, newThread, ownThread } from "@/lib/newThreads";
import { useStore } from "@/lib/store";
import { howFar, lastName } from "./Machine";
import { GitHubRows, home, HostStep, NewProjectStep, TypedRows, useFinder } from "./ProjectFinder";
import { Choice, Pick } from "./WhereBar";

/** One line that opens a project, wherever it is: a folder on this Mac, a
 *  repository on GitHub, or a checkout on another machine, and the machine to
 *  open it on. What is chosen opens at once. Everything CodeNib prepares for it happens afterwards. */
export function OpenProject({ onOpened, onBusy }: { onOpened?: () => void; onBusy?: (busy: boolean) => void }) {
  const { adding, setAdding, addRepository, repos: everywhere, projects: repos, refreshRepos, view, go, open, github, setAccountsOpen, hosts, refreshHosts, probeHost } = useStore();
  const [input, setInput] = useState(adding?.tab === "find" ? adding.input : "");
  const [onHost, setOnHost] = useState(false);
  const [busy, setBusyNow] = useState("");
  const setBusy = (line: string) => {
    setBusyNow(line);
    onBusy?.(!!line);
  };
  /** A new project is being named, to begin with as what was typed. */
  const [naming, setNaming] = useState(false);
  const here = useRef<HTMLDivElement>(null);
  const [selected, setSelected] = useState("");

  useEffect(() => {
    const timer = window.setTimeout(() => here.current?.querySelector<HTMLInputElement>("[cmdk-input]")?.focus(), 40);
    return () => window.clearTimeout(timer);
  }, [onHost, naming]);

  useEffect(() => {
    let stop: (() => void) | undefined;
    let gone = false;
    void listen<CloneProgress>("codenib://clone", ({ line }) => setBusyNow((was) => (was ? line : was))).then((u) =>
      gone ? u() : (stop = u),
    );
    return () => {
      gone = true;
      stop?.();
    };
  }, []);

  const add = async (line: string, from: () => Promise<string | null>) => {
    if (busy) return;
    setBusy(line);
    try {
      const path = await from();
      if (!path) return;
      await addRepository(path);
      setAdding(null);
      onOpened?.();
    } catch (error) {
      toast.error(message(error));
    } finally {
      setBusy("");
    }
  };

  // The machine it opens on, "" being this Mac; null until the person says so,
  // when a project opens where it was last worked on. Then the folder that a
  // copy made there stands in.
  const [picked, setPicked] = useState<string | null>(null);
  const machine = picked ?? "";
  const it = useFinder(input, !!machine);
  const { typed, folder, theirs } = it;
  const known = projectsOnce(repos, "repo" in view ? view.repo : "")
    // Where the words fit another copy only, as its path does, that one is meant.
    .map((p) => (it.names(p.repo) ? p : { ...p, repo: p.all.find(it.names), all: [] }))
    .filter((p): p is Once => !!p.repo)
    .slice(0, 5);
  const first = it.first(known.map((p) => p.repo));
  useEffect(() => setSelected(typed ? first : ""), [typed, first]);
  const [base, setBase] = useState("~/CodeNib");
  const [asked, setAsked] = useState("");
  const run = `open:${machine}:${asked}`;
  const placing = usePlacing(run);
  const placeProject = usePlaceProject();
  useEffect(() => void refreshHosts(), [refreshHosts]);
  /** Where a new copy of *name* goes: *Open on* has the folder it is in. */
  const copyAt = (name: string) => `${machine ? base.trim().replace(/\/+$/, "") : "~/CodeNib"}/${name}`;
  /** One that is in CodeNib. A machine that does not have it yet gets it with
   *  the first thread sent there: its page says so. */
  const openKnown = async ({ repo, all }: Once) => {
    if (busy) return;
    let path = repo.path;
    // Words that fit one copy only mean that copy, whatever is chosen.
    if (picked !== null && all.length) {
      const there = machinesFor(everywhere, hosts, path).find((m) => m.alias === picked && m.key);
      if (there?.via) {
        setBusy(`Opening it on ${there.name}…`);
        try {
          await backend.openClone(there.via, there.key!);
          await refreshRepos();
        } catch (error) {
          toast.error(message(error));
          return;
        } finally {
          setBusy("");
        }
      }
      if (there) path = there.key!;
      const thread = newThread(path);
      // What went wrong on its way to another machine is not about this one.
      forgetPlacing(thread);
      aimThread(path, thread, there ? undefined : { alias: picked, folder: copyAt(repo.remote ?? lastName(repo)) });
    }
    open(path);
    ownThread(path);
    go({ kind: "start", repo: path });
    setAdding(null);
    onOpened?.();
  };
  /** A typed folder is one of the chosen machine's. */
  const typedFolder = async () => {
    if (!machine) return folder;
    if (!folder.startsWith("~")) return `${machine}:${folder}`;
    const { dir } = await backend.listHostFolders(machine, "~");
    return `${machine}:${dir.replace(/\/$/, "")}${folder.slice(1)}`;
  };
  // The one that the box waits for. Stopped, it may take minutes more to end on
  // the machine, as an install does: the box is free again at once.
  const waits = useRef(0);
  const stop = () => {
    waits.current++;
    stopPlacing(run);
    setBusy("");
  };
  /** The project *name* goes there: one of GitHub's, or a new one. */
  const putThere = async (name: string, what: { slug?: string; fresh?: boolean }) => {
    if (busy) return;
    const mine = ++waits.current;
    setAsked(name);
    setBusy(what.fresh ? `Creating ${name}…` : `Getting ${name}…`);
    const made = await placeProject(`open:${machine}:${name}`, what, { alias: machine, folder: copyAt(name) });
    if (mine !== waits.current) return;
    setBusy("");
    if (!made) return;
    go({ kind: "start", repo: made.path });
    setAdding(null);
    onOpened?.();
  };
  const clone = (name: string) => {
    forgetPlacing(run);
    if (machine) void putThere(name, { slug: name });
    else void add(`Getting ${name}…`, () => backend.cloneRepository(name));
  };
  const refused =
    placing?.state === "failed"
      ? placing.error
      : placing?.state === "refused"
        ? placing.why === "network"
          ? `${machine} cannot reach GitHub.`
          : `${machine} cannot read ${asked} on GitHub. Give that machine access of its own, or open the project on this Mac first and copy it there.`
        : "";

  const ended = refused && !busy && (
    <p className="op-busy" role="alert">
      <span className="op-why">{refused}</span>
    </p>
  );
  const going = busy && (
    <p className="op-busy" role="status">
      <LoaderCircle className="status-spin" />
      <span>{placing?.state === "going" ? howFar(placing, asked, naming) : busy}</span>
      {placing?.state === "going" && (
        <button type="button" className="sb-link" onClick={stop}>
          Cancel
        </button>
      )}
    </p>
  );
  const opensOn = (
    <div className="op-to" role="group" aria-label="The machine it opens on">
      <span>Open on</span>
      <Pick icon={machine ? <Server /> : <Laptop />} label={machine || THIS_MAC} title="The machine it opens on">
        {["", ...hosts.filter((h) => h.added).map((h) => h.alias), ...hosts.filter((h) => !h.added).map((h) => h.alias)].map((alias) => {
          const h = hosts.find((x) => x.alias === alias);
          return (
            <Choice
              key={alias}
              on={alias === machine}
              label={alias || THIS_MAC}
              detail={h?.probed && !h.reachable ? "offline" : undefined}
              onPick={() => {
                forgetPlacing(run);
                setPicked(alias);
                if (alias) void probeHost(alias);
              }}
            />
          );
        })}
        {!hosts.length && <p className="wb-hint">Other machines come from your ~/.ssh/config.</p>}
      </Pick>
      {machine ? (
        <label className="op-in">
          <span>new copies in</span>
          <Input className="mono" aria-label="Folder for new copies" value={base} spellCheck={false} autoComplete="off" onChange={(e) => setBase(e.target.value)} />
        </label>
      ) : (
        <span className="op-in">new copies in ~/CodeNib</span>
      )}
    </div>
  );

  if (onHost)
    return (
      <div className="open-project" ref={here}>
        <HostStep
          busy={busy && "Connecting…"}
          first={machine}
          onBack={() => setOnHost(false)}
          onPath={(path) => void add(`Connecting to ${path.split(":")[0]}…`, () => Promise.resolve(path))}
        />
      </div>
    );

  if (naming)
    return (
      <div className="open-project" ref={here} data-busy={busy ? "yes" : undefined}>
        <NewProjectStep
          first={it.fresh}
          says="A new, empty folder that git keeps. Nothing is published."
          action="Create"
          disabled={!!busy}
          onBack={() => {
            forgetPlacing(run);
            setNaming(false);
          }}
          onName={(name) => {
            forgetPlacing(run);
            void putThere(name, { fresh: true });
          }}
        />
        {ended}
        {going || opensOn}
      </div>
    );

  const listed = known.length > 0 && !folder;
  const typedRows = (
    <TypedRows
      it={it}
      onFolder={() => void add("Opening…", typedFolder)}
      onSlug={clone}
      onNew={() => setNaming(true)}
      goes={(found) => (machine ? `clones to ${machine}` : `${found.present ? "already at" : "clones to"} ${home(found.destination)}`)}
    />
  );
  return (
    <div className="open-project" ref={here} data-busy={busy ? "yes" : undefined}>
      <Command shouldFilter={false} value={selected} onValueChange={setSelected} loop>
        <CommandInput
          placeholder="Find a project, or paste a GitHub address or a path"
          aria-label="Find a project"
          value={input}
          onValueChange={setInput}
          disabled={!!busy}
          spellCheck={false}
          autoCapitalize="off"
          autoCorrect="off"
        />
        <CommandList>
          {!listed && typedRows}
          {listed && (
            <CommandGroup heading="In CodeNib">
              {known.map((project) => {
                const { repo: r, all, on } = project;
                const missing = picked !== null && all.length > 0 && !on.includes(machine || THIS_MAC);
                const says = missing ? `not on ${machine || THIS_MAC} yet` : all.length > 1 ? all.map((c) => c.host).join(", ") : "";
                return (
                <CommandItem
                  key={r.path}
                  value={`repo ${r.path}`}
                  onSelect={() => void openKnown(project)}
                >
                  <Folder />
                  <span className="op-name">{r.name}</span>
                  <span className="op-what">
                    <bdi className={says ? undefined : "mono"}>{says || home(r.path)}</bdi>
                  </span>
                </CommandItem>
                );
              })}
            </CommandGroup>
          )}
          {listed && typedRows}
          <GitHubRows it={it} onSlug={clone} />
          <CommandGroup heading={known.length || theirs.length ? "Somewhere else" : undefined}>
            <CommandItem value="folder" onSelect={() => (machine ? setOnHost(true) : void add("Opening…", () => backend.pickFolder()))}>
              <FolderOpen />
              <span className="op-name">Choose a folder…</span>
              <span className="op-what">on {machine || "this Mac"}</span>
            </CommandItem>
            {!machine && (
              <CommandItem value="host" onSelect={() => setOnHost(true)}>
                <Server />
                <span className="op-name">A folder on another machine…</span>
                <span className="op-what">over your SSH</span>
              </CommandItem>
            )}
            <CommandItem value="fresh" onSelect={() => setNaming(true)}>
              <FolderPlus />
              <span className="op-name">Start from scratch…</span>
              <span className="op-what">a new, empty project</span>
            </CommandItem>
            {github && !github.signed_in && (
              <CommandItem value="signin" onSelect={() => setAccountsOpen(true)}>
                <Github />
                <span className="op-name">Sign in to GitHub…</span>
                <span className="op-what">for private projects</span>
              </CommandItem>
            )}
          </CommandGroup>
        </CommandList>
      </Command>
      {ended}
      {going || opensOn}
    </div>
  );
}

/** The same line over whatever is on screen (⌘O). */
export function OpenProjectDialog() {
  const { adding, setAdding } = useStore();
  const [busy, setBusy] = useState(false);
  /** It closed on a project just opened: its box takes what is typed. */
  const opened = useRef(false);
  return (
    <Dialog open={adding !== null} onOpenChange={(o) => !o && !busy && setAdding(null)}>
      <DialogContent
        className="add-dialog open-dialog"
        showCloseButton={false}
        onCloseAutoFocus={(e) => {
          if (!opened.current) return;
          opened.current = false;
          e.preventDefault();
          window.dispatchEvent(new Event("codenib:focus-box"));
        }}
      >
        <DialogTitle className="sr-only">Open a project</DialogTitle>
        <DialogDescription className="sr-only">A folder on this Mac, a GitHub repository or a checkout over SSH</DialogDescription>
        <OpenProject onBusy={setBusy} onOpened={() => (opened.current = true)} />
      </DialogContent>
    </Dialog>
  );
}
