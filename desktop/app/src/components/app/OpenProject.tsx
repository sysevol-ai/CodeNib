import { Folder, FolderOpen, FolderPlus, Github, Laptop, LoaderCircle, Server } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { Command, CommandGroup, CommandInput, CommandItem, CommandList } from "@/components/ui/command";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { backend, listen, message, type CloneProgress } from "@/lib/backend";
import { projectsOnce, THIS_MAC, type Once } from "@/lib/machines";
import { forgetPlacing, stopPlacing, usePlaceProject, usePlacing } from "@/lib/placing";
import { ownThread } from "@/lib/newThreads";
import { useStore } from "@/lib/store";
import { howFar } from "./Machine";
import { GitHubRows, home, HostStep, NewProjectStep, TypedRows, useFinder } from "./ProjectFinder";
import { Choice, Pick } from "./WhereBar";

/** One line that opens a project, wherever it is: a folder on this Mac, a
 *  repository on GitHub, or a checkout on another machine. What is chosen
 *  opens at once. Everything CodeNib prepares for it happens afterwards. */
export function OpenProject({ onOpened, onBusy }: { onOpened?: () => void; onBusy?: (busy: boolean) => void }) {
  const { adding, setAdding, addRepository, projects: repos, view, go, open, github, setAccountsOpen, hosts, refreshHosts, probeHost } = useStore();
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

  // The machine a GitHub project is cloned to, and the folder it stands in there.
  const [machine, setMachine] = useState("");
  const it = useFinder(input, !!machine);
  const { typed, folder, asked: address, theirs } = it;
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
  /** The project *name* goes there: one of GitHub's, or a new one. */
  const putThere = async (name: string, what: { slug?: string; fresh?: boolean }) => {
    if (busy) return;
    setAsked(name);
    setBusy(what.fresh ? `Creating ${name}…` : `Getting ${name}…`);
    const made = await placeProject(`open:${machine}:${name}`, what, { alias: machine, folder: `${machine ? base.trim().replace(/\/+$/, "") : "~/CodeNib"}/${name}` });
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
        <button type="button" className="sb-link" onClick={() => stopPlacing(run)}>
          Cancel
        </button>
      )}
    </p>
  );
  const goesTo = (what: string) => (
    <div className="op-to" role="group" aria-label={`Where ${what} goes`}>
      <span>{what}</span>
      <Pick icon={machine ? <Server /> : <Laptop />} label={machine || THIS_MAC} title="The machine it goes to">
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
                setMachine(alias);
                if (alias) void probeHost(alias);
              }}
            />
          );
        })}
      </Pick>
      {machine ? (
        <label className="op-in">
          <span>in</span>
          <Input className="mono" aria-label="Folder" value={base} spellCheck={false} autoComplete="off" onChange={(e) => setBase(e.target.value)} />
        </label>
      ) : (
        <span className="op-in">in ~/CodeNib</span>
      )}
    </div>
  );

  if (onHost)
    return (
      <div className="open-project" ref={here}>
        <HostStep
          busy={busy && "Connecting…"}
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
        {going || goesTo("It goes to")}
      </div>
    );

  const listed = known.length > 0 && !folder;
  const typedRows = (
    <TypedRows
      it={it}
      onFolder={() => void add("Opening…", () => Promise.resolve(folder))}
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
              {known.map(({ repo: r, all }) => (
                <CommandItem
                  key={r.path}
                  value={`repo ${r.path}`}
                  onSelect={() => {
                    open(r.path);
                    ownThread(r.path);
                    go({ kind: "start", repo: r.path });
                    setAdding(null);
                    onOpened?.();
                  }}
                >
                  <Folder />
                  <span className="op-name">{r.name}</span>
                  <span className="op-what">
                    <bdi>{all.length > 1 ? all.map((c) => c.host).join(", ") : home(r.path)}</bdi>
                  </span>
                </CommandItem>
              ))}
            </CommandGroup>
          )}
          {listed && typedRows}
          <GitHubRows it={it} onSlug={clone} />
          <CommandGroup heading={known.length || theirs.length ? "Somewhere else" : undefined}>
            <CommandItem value="folder" onSelect={() => void add("Opening…", () => backend.pickFolder())}>
              <FolderOpen />
              <span className="op-name">Choose a folder…</span>
              <span className="op-what">on this Mac</span>
            </CommandItem>
            <CommandItem value="host" onSelect={() => setOnHost(true)}>
              <Server />
              <span className="op-name">Another machine…</span>
              <span className="op-what">over your SSH</span>
            </CommandItem>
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
      {going || (!folder && (github?.signed_in || address) && hosts.length > 0 && goesTo("GitHub projects go to"))}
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
