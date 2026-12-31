// Finding a project by a line of typing: a folder, a GitHub address or a name
// among the person's own repositories. *Open a project* and the line under a
// new thread's box ask in the same way, and do different things with the answer.

import { ArrowLeft, Folder, FolderPlus, Github, LoaderCircle, Lock } from "lucide-react";
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { CommandGroup, CommandItem } from "@/components/ui/command";
import { Input } from "@/components/ui/input";
import { backend, message, type GitHubLookup, type GitHubRepository, type RepoView } from "@/lib/backend";
import { useStore } from "@/lib/store";
import { HostSide } from "./Checkouts";
import { IconButton } from "./IconButton";

function ago(iso: string | null): string {
  if (!iso) return "";
  const days = Math.floor((Date.now() - new Date(iso).getTime()) / 86_400_000);
  if (days < 1) return "today";
  if (days === 1) return "yesterday";
  if (days < 30) return `${days} days ago`;
  const months = Math.floor(days / 30);
  return months < 12 ? `${months} mo ago` : `${Math.floor(months / 12)} yr ago`;
}

/** The person's GitHub list as last fetched, per account: it shows at once
 *  (fetching takes seconds) and is refreshed behind. */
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

/** A folder as the person would type it. */
export const home = (path: string) => path.replace(/^\/Users\/[^/]+/, "~");
const ADDRESS = /^\s*(?:https?:\/\/(?:www\.)?github\.com\/|github\.com\/|git@github\.com:)?([\w.-]+\/[\w.-]+)/;
/** The owner/repo an address names, before GitHub has said how it writes it. */
export const slugIn = (address: string) => (ADDRESS.exec(address)?.[1] ?? address.trim()).replace(/\.git$/, "");

/** What the typed line names. *elsewhere*: another machine may be the one to
 *  get it, which can have access that this Mac has not. */
export function useFinder(input: string, elsewhere: boolean) {
  const { projects, github } = useStore();
  const [mine, setMine] = useState<GitHubRepository[] | null>(() => keptList(github?.login));
  const [listError, setListError] = useState("");
  const [found, setFound] = useState<GitHubLookup | null>(null);
  const [lookError, setLookError] = useState("");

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
  const slug = address ? slugIn(typed).toLowerCase() : "";
  /** A project in the app is meant, by a part of its name or by its address. */
  const names = (r: RepoView) => !words || `${r.name} ${r.path}`.toLowerCase().includes(words) || (!!slug && r.remote?.toLowerCase() === slug);
  const inApp = new Set(projects.map((r) => (r.remote ?? "").toLowerCase()));
  const listed = useMemo(() => (mine ?? []).filter((r) => !words || r.full_name.toLowerCase().includes(words)), [mine, words]);
  const theirs = listed
    .filter((r) => !inApp.has(r.full_name.toLowerCase()) && r.full_name !== found?.repository.full_name)
    .slice(0, words ? 8 : 5);
  // One that is in the app already stands among those.
  const asked = address && !inApp.has(slug);
  const open = asked && (!lookError || elsewhere);
  const signedIn = !!github?.signed_in;
  /** The name a new project gets from words that name none there is. */
  const fresh = words && !folder && !address && !theirs.length && (mine || !signedIn) && !projects.some(names) ? folderName(typed) : "";
  // Return opens the first row, whatever was typed: the list selects that one
  // by itself after each change, also when it is told of another.
  const first = (known: RepoView[]) =>
    folder ? "path" : known.length ? `repo ${known[0].path}` : open ? "found" : theirs.length ? `gh ${theirs[0].full_name}` : fresh ? "new" : "folder";
  return { typed, words, folder, asked, open, found, lookError, theirs, mine, listError, signedIn, names, fresh, first };
}
export type Found = ReturnType<typeof useFinder>;

/** What was typed, when it is a folder, an address or a name that nothing has.
 *  It stands above all but the projects in the app that the words fit. */
export function TypedRows({
  it,
  onFolder,
  onSlug,
  onNew,
  goes,
}: {
  it: Found;
  onFolder: () => void;
  onSlug: (slug: string) => void;
  onNew: (name: string) => void;
  /** What choosing a repository does, once GitHub knows it. */
  goes: (found: GitHubLookup) => string;
}) {
  const { folder, asked, open, found, lookError, typed, fresh } = it;
  // An organization with single sign-on says where to let the sign-in through.
  const sso = /https:\/\/github\.com\/orgs\/\S+\/sso\S*/.exec(lookError)?.[0];
  if (!folder && !asked && !fresh) return null;
  return (
    <CommandGroup>
      {folder && (
        <CommandItem value="path" onSelect={onFolder}>
          <Folder />
          <span className="op-name">Open {home(folder)}</span>
        </CommandItem>
      )}
      {fresh && (
        <CommandItem value="new" onSelect={() => onNew(fresh)}>
          <FolderPlus />
          <span className="op-name">Create {fresh}</span>
          <span className="op-what">a new, empty project</span>
        </CommandItem>
      )}
      {open && (
        <CommandItem value="found" onSelect={() => onSlug(found?.repository.full_name ?? slugIn(typed))}>
          {!found && !lookError ? <LoaderCircle className="status-spin" /> : found?.repository.private ? <Lock aria-label="Private" /> : <Github />}
          <span className="op-name">{found?.repository.full_name ?? slugIn(typed)}</span>
          <span className="op-what">{found ? goes(found) : lookError ? "not seen from this Mac" : "looking on GitHub…"}</span>
        </CommandItem>
      )}
      {asked && lookError && (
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
  );
}

/** The person's repositories on GitHub that are not in the app. */
export function GitHubRows({ it, onSlug }: { it: Found; onSlug: (slug: string) => void }) {
  const { signedIn, folder, theirs, mine, listError } = it;
  if (!signedIn || folder || (!theirs.length && mine)) return null;
  return (
    <CommandGroup heading="On GitHub">
      {theirs.map((r) => (
        <CommandItem key={r.full_name} value={`gh ${r.full_name}`} onSelect={() => onSlug(r.full_name)}>
          {r.private ? <Lock aria-label="Private" /> : <Github />}
          <span className="op-name">{r.full_name}</span>
          <span className="op-what">{ago(r.pushed_at)}</span>
        </CommandItem>
      ))}
      {!mine && <p className="op-note">{listError || "Reading your repositories…"}</p>}
    </CommandGroup>
  );
}

/** One step into the list, with the way back. */
export function Step({ title, onBack, children }: { title: string; onBack: () => void; children: ReactNode }) {
  return (
    <div className="op-host">
      <div className="op-back">
        <IconButton label="Back" onClick={onBack}>
          <ArrowLeft />
        </IconButton>
        <span>{title}</span>
      </div>
      {children}
    </div>
  );
}

/** A project that is in a folder on a host. *busy*: what is said while it is
 *  being opened. *first*: the machine chosen already. */
export function HostStep({ busy, first = "", onBack, onPath }: { busy?: string; first?: string; onBack: () => void; onPath: (path: string) => void }) {
  const [host, setHost] = useState(first);
  const [path, setPath] = useState("");
  const ready = !busy && !!host && path.startsWith("/");
  return (
    <Step title="A folder on another machine" onBack={onBack}>
      <form
        className="op-form"
        onSubmit={(e) => {
          e.preventDefault();
          if (ready) onPath(`${host}:${path.replace(/\/+$/, "") || "/"}`);
        }}
      >
        <HostSide host={host} setHost={setHost} path={path} setPath={setPath} disabled={!!busy} />
        <Button type="submit" className="op-go" disabled={!ready}>
          {busy || "Open"}
        </Button>
      </form>
    </Step>
  );
}

/** A project's name as its folder can have it. */
export const folderName = (name: string) =>
  name
    .trim()
    // eslint-disable-next-line no-control-regex
    .replace(/[/\\:\x00-\x1f]+/g, "-")
    .replace(/^[.~\s-]+|[\s-]+$/g, "");

/** What a project that is nowhere yet is called. */
export function NewProjectStep({ first, onBack, onName, says, action, disabled, children }: { first: string; onBack: () => void; onName: (name: string) => void; says: string; action: string; disabled?: boolean; children?: ReactNode }) {
  const [name, setName] = useState(first);
  const named = folderName(name);
  return (
    <Step title="Start from scratch" onBack={onBack}>
      <div className="add-field">
        <label className="add-label" htmlFor="new-project">
          Name
        </label>
        <Input
          id="new-project"
          autoFocus
          value={name}
          placeholder="notes-app"
          disabled={disabled}
          spellCheck={false}
          autoComplete="off"
          onChange={(e) => setName(e.target.value)}
          onKeyDown={(e) => {
            if (e.key !== "Enter" || e.nativeEvent.isComposing || !named) return;
            e.preventDefault();
            onName(named);
          }}
        />
        <span className="add-sub">{says}</span>
      </div>
      {children}
      <Button className="op-go" disabled={disabled || !named} onClick={() => onName(named)}>
        {action}
      </Button>
    </Step>
  );
}
