import { FolderOpen, Github, LoaderCircle, Lock, Search, Server } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import {
  backend,
  listen,
  message,
  type CloneProgress,
  type GitHubLookup,
  type GitHubRepository,
} from "@/lib/backend";
import { ADD_TAB_KEY, useStore } from "@/lib/store";
import { HostSide } from "./Checkouts";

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

function GitHubSide({
  input,
  setInput,
  picked,
  setPicked,
}: {
  input: string;
  setInput: (value: string) => void;
  picked: GitHubLookup | null;
  setPicked: (lookup: GitHubLookup | null) => void;
}) {
  const { github, setAccountsOpen } = useStore();
  const [mine, setMine] = useState<GitHubRepository[] | null>(() => keptList(github?.login));
  const [listError, setListError] = useState("");
  const [looking, setLooking] = useState(false);
  const [lookError, setLookError] = useState("");
  const box = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const timer = window.setTimeout(() => box.current?.focus(), 40);
    return () => window.clearTimeout(timer);
  }, []);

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

  // A pasted address or owner/repo is looked up as the person types.
  const looksLikeRepo = /^\s*(https?:\/\/(www\.)?github\.com\/|github\.com\/|git@github\.com:)?[\w.-]+\/[\w.-]+/.test(input);
  useEffect(() => {
    setLookError("");
    if (!looksLikeRepo) {
      setPicked(null);
      return;
    }
    let live = true;
    setLooking(true);
    const timer = window.setTimeout(() => {
      backend
        .githubLookup(input)
        .then((found) => live && setPicked(found))
        .catch((error) => {
          if (!live) return;
          setPicked(null);
          setLookError(message(error));
        })
        .finally(() => live && setLooking(false));
    }, 350);
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
  }, [input, looksLikeRepo, setPicked]);

  // An organization with single sign-on says where to let the sign-in through.
  const sso = /https:\/\/github\.com\/orgs\/\S+\/sso\S*/.exec(lookError)?.[0];
  const needle = input.trim().toLowerCase();
  const shown = useMemo(
    () => (mine ?? []).filter((r) => !needle || r.full_name.toLowerCase().includes(needle)).slice(0, 8),
    [mine, needle],
  );

  return (
    <div className="add-field">
      <span className="add-label">Repository</span>
      <div className="gh-search">
        <Search className="gh-search-icon" />
        <Input
          ref={box}
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder="owner/repo or https://github.com/owner/repo"
          aria-label="GitHub repository"
          spellCheck={false}
          autoCapitalize="off"
          autoCorrect="off"
        />
        {looking && <LoaderCircle className="status-spin gh-search-busy" />}
      </div>
      {lookError && (
        <p className="add-warn" role="alert">
          {sso ? lookError.replace(` at ${sso}`, ".") : lookError}{" "}
          {sso && (
            <button type="button" className="sb-link" onClick={() => void backend.openExternal(sso)}>
              Authorize on github.com
            </button>
          )}
        </p>
      )}
      {picked && (
        <div className="gh-picked">
          <div className="gh-picked-name">
            {picked.repository.private && <Lock aria-label="Private" />}
            <strong>{picked.repository.full_name}</strong>
          </div>
          {picked.repository.description && <p className="add-sub">{picked.repository.description}</p>}
          <p className="add-sub mono">
            {picked.present ? "Already on this Mac: " : "Clones to "}
            {picked.destination.replace(/^\/Users\/[^/]+/, "~")}
          </p>
        </div>
      )}
      {!picked && github?.signed_in && (
        <ul
          className="gh-list"
          aria-label="Your repositories"
          data-waiting={mine === null && !listError ? "yes" : undefined}
        >
          {mine === null && !listError && <li className="add-sub">Loading your repositories…</li>}
          {listError && mine === null && <li className="add-warn">{listError}</li>}
          {shown.map((repo) => (
            <li key={repo.full_name}>
              <button type="button" className="gh-row" onClick={() => setInput(repo.full_name)}>
                <span className="gh-row-name">
                  {repo.private && <Lock aria-label="Private" />}
                  {repo.full_name}
                </span>
                <span className="gh-row-meta">
                  {[repo.language, ago(repo.pushed_at)].filter(Boolean).join(" · ")}
                </span>
              </button>
            </li>
          ))}
          {mine?.length === 0 && <li className="add-sub">No repositories on this account yet.</li>}
        </ul>
      )}
      {!github?.signed_in && (
        <p className="add-sub">
          Public repositories open without signing in.{" "}
          <button type="button" className="sb-link" onClick={() => setAccountsOpen(true)}>
            Sign in to GitHub
          </button>{" "}
          to open private ones and pick from your list.
        </p>
      )}
    </div>
  );
}

export function AddRepoDialog() {
  const { adding, setAdding, addRepository } = useStore();
  const [analysis, setAnalysis] = useState(true);
  const [busy, setBusy] = useState(false);
  const [cloneLine, setCloneLine] = useState("");
  const [picked, setPicked] = useState<GitHubLookup | null>(null);
  /** It closed on a repository just added: its box takes what is typed. */
  const added = useRef(false);
  const tab = adding?.tab ?? "folder";
  useEffect(() => {
    if (adding) window.localStorage.setItem(ADD_TAB_KEY, adding.tab);
  }, [adding]);

  useEffect(() => {
    if (!adding) {
      setPicked(null);
      setCloneLine("");
    }
  }, [adding]);

  useEffect(() => {
    let stop: (() => void) | undefined;
    let gone = false;
    void listen<CloneProgress>("codenib://clone", ({ line }) => setCloneLine(line)).then((u) =>
      gone ? u() : (stop = u),
    );
    return () => {
      gone = true;
      stop?.();
    };
  }, []);

  const canAdd =
    tab === "folder"
      ? !!(adding?.tab === "folder" && adding.folder)
      : tab === "host"
        ? !!(adding?.tab === "host" && adding.host && adding.path.startsWith("/"))
        : !!picked;

  const add = async () => {
    if (!adding || busy) return;
    setBusy(true);
    try {
      let folder: string | null =
        adding.tab === "folder" ? adding.folder : adding.tab === "host" ? `${adding.host}:${adding.path.replace(/\/+$/, "") || "/"}` : null;
      if (adding.tab === "github") {
        if (!picked) return;
        setCloneLine(picked.present ? "Using the copy on this Mac" : "Cloning…");
        folder = await backend.cloneRepository(picked.repository.full_name);
      }
      if (!folder) return;
      await addRepository(folder, analysis, null);
      added.current = true;
      setAdding(null);
    } catch (error) {
      toast.error(message(error));
    } finally {
      setBusy(false);
      setCloneLine("");
    }
  };

  return (
    <Dialog open={adding !== null} onOpenChange={(o) => !o && !busy && setAdding(null)}>
      <DialogContent
        className="add-dialog"
        onCloseAutoFocus={(e) => {
          if (!added.current) return;
          added.current = false;
          e.preventDefault();
          window.dispatchEvent(new Event("codenib:focus-box"));
        }}
      >
        <DialogHeader>
          <DialogTitle>Add a repository</DialogTitle>
          <DialogDescription>
            {tab === "folder"
              ? "CodeNib reads it on this Mac. The code stays where it is."
              : tab === "host"
                ? "CodeNib runs next to the code on the host, over your own ssh. The code stays there."
                : "CodeNib clones it to ~/CodeNib on this Mac, then reads it there."}
          </DialogDescription>
        </DialogHeader>
        <div className="segmented add-tabs" role="tablist" aria-label="Where the repository is">
          <button
            type="button"
            role="tab"
            className="segment"
            aria-selected={tab === "folder"}
            data-active={tab === "folder" ? "yes" : "no"}
            onClick={() => setAdding({ tab: "folder", folder: adding?.tab === "folder" ? adding.folder : null })}
            disabled={busy}
          >
            <FolderOpen />
            Folder on this Mac
          </button>
          <button
            type="button"
            role="tab"
            className="segment"
            aria-selected={tab === "github"}
            data-active={tab === "github" ? "yes" : "no"}
            onClick={() => setAdding({ tab: "github", input: adding?.tab === "github" ? adding.input : "" })}
            disabled={busy}
          >
            <Github />
            GitHub
          </button>
          <button
            type="button"
            role="tab"
            className="segment"
            aria-selected={tab === "host"}
            data-active={tab === "host" ? "yes" : "no"}
            onClick={() =>
              setAdding({
                tab: "host",
                host: adding?.tab === "host" ? adding.host : "",
                path: adding?.tab === "host" ? adding.path : "",
              })
            }
            disabled={busy}
          >
            <Server />
            On a host
          </button>
        </div>
        {adding?.tab === "folder" && (
          <div className="add-field">
            <span className="add-label">Folder</span>
            <div className="add-folder">
              <span className="mono" title={adding.folder ?? undefined}>
                <bdi>{adding.folder?.replace(/^\/Users\/[^/]+/, "~") ?? "No folder chosen"}</bdi>
              </span>
              <Button
                variant="outline"
                size="sm"
                onClick={() =>
                  backend
                    .pickFolder()
                    .then((f) => f && setAdding({ tab: "folder", folder: f }))
                    .catch((e) => toast.error(message(e)))
                }
                disabled={busy}
              >
                <FolderOpen />
                Choose
              </Button>
            </div>
          </div>
        )}
        {adding?.tab === "host" && (
          <HostSide
            host={adding.host}
            setHost={(host) => setAdding({ tab: "host", host, path: adding.path })}
            path={adding.path}
            setPath={(path) => setAdding({ tab: "host", host: adding.host, path })}
            disabled={busy}
          />
        )}
        {adding?.tab === "github" && (
          <GitHubSide
            input={adding.input}
            setInput={(input) => setAdding({ tab: "github", input })}
            picked={picked}
            setPicked={setPicked}
          />
        )}
        <label className="add-option">
          <Checkbox checked disabled />
          <span>
            <strong>Start from README and docs</strong>
            <span className="add-sub">Ready in seconds. Always on.</span>
          </span>
        </label>
        <label className="add-option">
          <Switch checked={analysis} onCheckedChange={setAnalysis} />
          <span>
            <strong>Build analysis tools</strong>
            <span className="add-sub">Index and symbol graph. A few minutes, no model.</span>
          </span>
        </label>
        <DialogFooter>
          {busy && cloneLine && (
            <span className="add-progress mono" aria-live="polite">
              {cloneLine}
            </span>
          )}
          <Button variant="ghost" onClick={() => setAdding(null)} disabled={busy}>
            Cancel
          </Button>
          <Button onClick={() => void add()} disabled={busy || !canAdd}>
            {busy
              ? tab === "github"
                ? "Cloning…"
                : tab === "host"
                  ? "Connecting…"
                  : "Adding…"
              : tab === "github"
                ? "Clone and open"
                : "Add repository"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
