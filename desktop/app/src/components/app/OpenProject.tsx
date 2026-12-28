import { ArrowLeft, Folder, FolderOpen, Github, Laptop, LoaderCircle, Lock, Server } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Command, CommandGroup, CommandInput, CommandItem, CommandList } from "@/components/ui/command";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { backend, listen, message, type CloneProgress, type GitHubLookup, type GitHubRepository } from "@/lib/backend";
import { THIS_MAC } from "@/lib/machines";
import { forgetPlacing, stopPlacing, usePlaceProject, usePlacing } from "@/lib/placing";
import { useStore } from "@/lib/store";
import { HostSide } from "./Checkouts";
import { IconButton } from "./IconButton";
import { howFar } from "./Machine";
import { Choice, Pick } from "./WhereBar";

function ago(iso: string | null): string {
  if (!iso) return "";
  const days = Math.floor((Date.now() - new Date(iso).getTime()) / 86_400_000);
  if (days < 1) return "today";
  if (days === 1) return "yesterday";
  if (days < 30) return `${days} days ago`;
  const months = Math.floor(days / 30);
  return months < 12 ? `${months} mo ago` : `${Math.floor(months / 12)} yr ago`;
}

/** The person's GitHub list as last fetched, per account: the dialog shows
 *  it at once (fetching takes seconds) and refreshes it behind. */
const listKey = (login: string) => `codenib.github-list.${login}`;
function keptList(login: string | null | undefined): GitHubRepository[] | null {
  if (!login) return null;
  try {
    const kept = JSON.parse(window.localStorage.getItem(listKey(login)) ?? "null");
    return Array.isArray(kept) ? kept : null;
  } catch {
    return null;
  }
}
function keepList(login: string | null | undefined, list: GitHubRepository[]) {
  if (!login) return;
  try {
    window.localStorage.setItem(listKey(login), JSON.stringify(list.slice(0, 200)));
  } catch {
    // Storage full or refused: the list is fetched each time instead.
  }
}

const home = (path: string) => path.replace(/^\/Users\/[^/]+/, "~");
const ADDRESS = /^\s*(https?:\/\/(www\.)?github\.com\/|github\.com\/|git@github\.com:)?[\w.-]+\/[\w.-]+/;

/** One line that opens a project, wherever it is: a folder on this Mac, a
 *  repository on GitHub, or a checkout on another machine. What is chosen
 *  opens at once. Everything CodeNib prepares for it happens afterwards. */
export function OpenProject({ onOpened, onBusy }: { onOpened?: () => void; onBusy?: (busy: boolean) => void }) {
  const { adding, setAdding, addRepository, projects: repos, go, open, github, setAccountsOpen, hosts, refreshHosts, probeHost } = useStore();
  const [input, setInput] = useState(adding?.tab === "find" ? adding.input : "");
  const [host, setHost] = useState<{ host: string; path: string } | null>(null);
  const [busy, setBusyNow] = useState("");
  const setBusy = (line: string) => {
    setBusyNow(line);
    onBusy?.(!!line);
  };
  const [mine, setMine] = useState<GitHubRepository[] | null>(() => keptList(github?.login));
  const [listError, setListError] = useState("");
  const [found, setFound] = useState<GitHubLookup | null>(null);
  const [lookError, setLookError] = useState("");
  const here = useRef<HTMLDivElement>(null);
  const [selected, setSelected] = useState("");

  useEffect(() => {
    const timer = window.setTimeout(() => here.current?.querySelector<HTMLInputElement>("[cmdk-input]")?.focus(), 40);
    return () => window.clearTimeout(timer);
  }, [host]);

  useEffect(() => {
    if (!github?.signed_in) return;
    let live = true;
    const login = github.login;
    setMine((was) => was ?? keptList(login));
    backend
      .githubRepositories()
      .then((list) => {
        keepList(login, list);
        if (live) setMine(list);
      })
      .catch((error) => live && setListError(message(error)));
    return () => {
      live = false;
    };
  }, [github?.signed_in, github?.login]);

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

  const typed = input.trim();
  const folder = /^~?\//.test(typed) ? typed.replace(/(.)\/+$/, "$1") : "";
  const address = !folder && ADDRESS.test(typed);
  // A pasted address or owner/repo is looked up as the person types.
  useEffect(() => {
    setLookError("");
    setFound(null);
    if (!address) return;
    let live = true;
    const timer = window.setTimeout(() => {
      backend
        .githubLookup(typed)
        .then((it) => live && setFound(it))
        .catch((error) => live && setLookError(message(error)));
    }, 350);
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
  }, [typed, address]);

  const words = typed.toLowerCase();
  const known = repos.filter((r) => !words || `${r.name} ${r.path}`.toLowerCase().includes(words)).slice(0, 5);
  const inApp = new Set(repos.map((r) => (r.remote ?? "").toLowerCase()));
  const listed = useMemo(
    () => (mine ?? []).filter((r) => !words || r.full_name.toLowerCase().includes(words)),
    [mine, words],
  );
  const theirs = listed
    .filter((r) => !inApp.has(r.full_name.toLowerCase()) && r.full_name !== found?.repository.full_name)
    .slice(0, words ? 8 : 5);
  // An organization with single sign-on says where to let the sign-in through.
  const sso = /https:\/\/github\.com\/orgs\/\S+\/sso\S*/.exec(lookError)?.[0];

  // An address is what Return opens from the moment it is typed: before GitHub
  // has answered it was the Finder's panel, or a longer name that starts alike.
  const first = folder
    ? "path"
    : known.length
      ? `repo ${known[0].path}`
      : address && !lookError
        ? "found"
        : theirs.length
          ? `gh ${theirs[0].full_name}`
          : "folder";
  useEffect(() => setSelected(typed ? first : ""), [typed, first]);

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
  const [base, setBase] = useState("~/CodeNib");
  const [asked, setAsked] = useState("");
  const run = `open:${machine}:${asked}`;
  const placing = usePlacing(run);
  const placeProject = usePlaceProject();
  useEffect(() => void refreshHosts(), [refreshHosts]);
  const cloneThere = async (slug: string) => {
    if (busy) return;
    setAsked(slug);
    setBusy(`Getting ${slug}…`);
    const path = await placeProject(`open:${machine}:${slug}`, { slug }, { alias: machine, folder: `${base.trim().replace(/\/+$/, "")}/${slug}` });
    setBusy("");
    if (!path) return;
    go({ kind: "start", repo: path });
    setAdding(null);
    onOpened?.();
  };
  const clone = (name: string) => {
    forgetPlacing(run);
    if (machine) void cloneThere(name);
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

  if (host)
    return (
      <div className="open-project" ref={here}>
        <div className="op-host">
          <div className="op-back">
            <IconButton label="Back" onClick={() => setHost(null)}>
              <ArrowLeft />
            </IconButton>
            <span>On another machine</span>
          </div>
          <HostSide
            host={host.host}
            setHost={(alias) => setHost({ ...host, host: alias })}
            path={host.path}
            setPath={(path) => setHost({ ...host, path })}
            disabled={!!busy}
          />
          <Button
            className="op-go"
            disabled={!!busy || !host.host || !host.path.startsWith("/")}
            onClick={() =>
              void add(`Connecting to ${host.host}…`, () =>
                Promise.resolve(`${host.host}:${host.path.replace(/\/+$/, "") || "/"}`),
              )
            }
          >
            {busy ? "Connecting…" : "Open"}
          </Button>
        </div>
      </div>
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
          {(folder || address) && (
            <CommandGroup>
              {folder && (
                <CommandItem value="path" onSelect={() => void add("Opening…", () => Promise.resolve(folder))}>
                  <Folder />
                  <span className="op-name">Open {home(folder)}</span>
                </CommandItem>
              )}
              {address && !lookError && (
                <CommandItem value="found" onSelect={() => clone(found?.repository.full_name ?? typed)}>
                  {!found ? <LoaderCircle className="status-spin" /> : found.repository.private ? <Lock aria-label="Private" /> : <Github />}
                  <span className="op-name">{found?.repository.full_name ?? typed}</span>
                  <span className="op-what">
                    {!found
                      ? "looking on GitHub…"
                      : machine
                        ? `clones to ${machine}`
                        : `${found.present ? "already at" : "clones to"} ${home(found.destination)}`}
                  </span>
                </CommandItem>
              )}
              {lookError && (
                <p className="op-note" role="alert">
                  {sso ? lookError.replace(` at ${sso}`, ".") : lookError}{" "}
                  {sso && (
                    <button type="button" className="sb-link" onClick={() => void backend.openExternal(sso)}>
                      Authorize on github.com
                    </button>
                  )}
                </p>
              )}
            </CommandGroup>
          )}
          {known.length > 0 && !folder && (
            <CommandGroup heading="In CodeNib">
              {known.map((r) => (
                <CommandItem
                  key={r.path}
                  value={`repo ${r.path}`}
                  onSelect={() => {
                    open(r.path);
                    go({ kind: "start", repo: r.path });
                    setAdding(null);
                    onOpened?.();
                  }}
                >
                  <Folder />
                  <span className="op-name">{r.name}</span>
                  <span className="op-what">
                    <bdi>{home(r.path)}</bdi>
                  </span>
                </CommandItem>
              ))}
            </CommandGroup>
          )}
          {github?.signed_in && !folder && (theirs.length > 0 || !mine) && (
            <CommandGroup heading="On GitHub">
              {theirs.map((r) => (
                <CommandItem key={r.full_name} value={`gh ${r.full_name}`} onSelect={() => clone(r.full_name)}>
                  {r.private ? <Lock aria-label="Private" /> : <Github />}
                  <span className="op-name">{r.full_name}</span>
                  <span className="op-what">{ago(r.pushed_at)}</span>
                </CommandItem>
              ))}
              {!mine && <p className="op-note">{listError || "Reading your repositories…"}</p>}
            </CommandGroup>
          )}
          <CommandGroup heading={known.length || theirs.length ? "Somewhere else" : undefined}>
            <CommandItem value="folder" onSelect={() => void add("Opening…", () => backend.pickFolder())}>
              <FolderOpen />
              <span className="op-name">Choose a folder…</span>
              <span className="op-what">on this Mac</span>
            </CommandItem>
            <CommandItem value="host" onSelect={() => setHost({ host: "", path: "" })}>
              <Server />
              <span className="op-name">Another machine…</span>
              <span className="op-what">over your SSH</span>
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
      {refused && !busy && (
        <p className="op-busy" role="alert">
          <span className="op-why">{refused}</span>
        </p>
      )}
      {busy ? (
        <p className="op-busy" role="status">
          <LoaderCircle className="status-spin" />
          <span>{placing?.state === "going" ? howFar(placing, asked, machine) : busy}</span>
          {placing?.state === "going" && (
            <button type="button" className="sb-link" onClick={() => stopPlacing(run)}>
              Cancel
            </button>
          )}
        </p>
      ) : (
        !folder &&
        (github?.signed_in || address) &&
        hosts.length > 0 && (
          <div className="op-to" role="group" aria-label="Where a GitHub project goes">
            <span>GitHub projects go to</span>
            <Pick icon={machine ? <Server /> : <Laptop />} label={machine || THIS_MAC} title="The machine it is cloned to">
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
        )
      )}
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
