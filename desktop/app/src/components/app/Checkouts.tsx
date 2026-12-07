// A repository's checkouts: its Wiki source, worktrees, task worktrees and
// other clones, here and on SSH hosts. The Wiki is built once, on the
// source; every other checkout shows how it differs from it.

import {
  BookOpen,
  Bot,
  FileText,
  Folder,
  FolderGit2,
  GitBranch,
  LoaderCircle,
  Plus,
  RefreshCw,
  Server,
  TerminalSquare,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import {
  ContextMenu,
  ContextMenuContent,
  ContextMenuItem,
  ContextMenuSeparator,
  ContextMenuTrigger,
} from "@/components/ui/context-menu";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { SidebarMenuSubButton, SidebarMenuSubItem } from "@/components/ui/sidebar";
import { backend, message, type CheckoutView, type HostFolder, type HostFolders, type HostView, type RepoView } from "@/lib/backend";
import { taskNeed, taskTitle, type Annotation, type Task } from "@/lib/model";
import { useStore, viewCheckout } from "@/lib/store";
import { CheckoutSessions } from "./History";
import { Picker } from "./Picker";
import { StatusMark } from "./StatusMark";

/** "feat/x", or the short commit when detached; a task worktree by its
 *  task's words when the notes are at hand. */
export function checkoutLabel(c: CheckoutView, notes?: { tasks: Task[]; annotations: Annotation[] }): string {
  if (c.error) return c.path.split("/").pop() || c.path;
  if (c.task && notes) {
    const task = notes.tasks.find((t) => t.id.toUpperCase() === c.task);
    if (task) {
      const title = taskTitle(task, notes.annotations);
      return title.length > 48 ? `${title.slice(0, 46)}…` : title;
    }
  }
  return c.branch ?? `detached ${c.head.slice(0, 7)}`;
}

function KindIcon({ c }: { c: CheckoutView }) {
  if (c.kind === "source") return <BookOpen />;
  if (c.kind === "task") return <Bot />;
  if (c.kind === "clone" && c.alias) return <Server />;
  return <GitBranch />;
}

function taskMark(c: CheckoutView, tasks: Task[], d: Parameters<typeof taskNeed>[1]) {
  const task = c.task ? tasks.find((t) => t.id.toUpperCase() === c.task) : undefined;
  return task ? <StatusMark status={taskNeed(task, d)} /> : null;
}

/** The checkouts under a repository in the sidebar. */
export function CheckoutList({ repo }: { repo: RepoView }) {
  const { checkouts, view, go, data, setNewWorktree, refreshCheckouts } = useStore();
  const list = checkouts[repo.path];
  const d = data[repo.path];
  const tasks = d?.notes?.tasks ?? [];
  const annotations = d?.notes?.annotations ?? [];
  const isHere = "repo" in view && view.repo === repo.path;
  const shown = viewCheckout(view);
  const page = view.kind === "page" && isHere ? view.page : "";

  if (!list || list.length <= 1) {
    // One checkout: nothing to choose between; offer a worktree.
    return (
      <li className="co-head">
        <span>{list?.[0] ? checkoutLabel(list[0]) : "Checkouts"}</span>
        {list?.[0]?.alias && <span className="co-host">{list[0].alias}</span>}
        <button
          type="button"
          className="co-add"
          title="New worktree"
          aria-label="New worktree"
          onClick={() => setNewWorktree({ repo: repo.path })}
        >
          <Plus />
        </button>
      </li>
    );
  }
  return (
    <>
      <li className="co-head">
        <span>Checkouts</span>
        <button
          type="button"
          className="co-add"
          title="New worktree"
          aria-label="New worktree"
          onClick={() => setNewWorktree({ repo: repo.path })}
        >
          <Plus />
        </button>
      </li>
      {list.map((c) => {
        const active = isHere && (c.kind === "source" ? !shown : shown === c.key);
        const open = () =>
          go(
            c.kind === "source"
              ? { kind: "page", repo: repo.path, page }
              : { kind: "page", repo: repo.path, page, checkout: c.key },
          );
        return (
          <SidebarMenuSubItem key={c.key}>
            <CheckoutMenu repo={repo} c={c} refresh={() => void refreshCheckouts(repo.path)}>
              <SidebarMenuSubButton
                isActive={active}
                onClick={open}
                className="co-row"
                data-kind={c.kind}
                data-offline={c.error ? "yes" : undefined}
                title={c.error ?? `${c.host}: ${c.path}`}
              >
                <KindIcon c={c} />
                <span className="co-name" data-task={c.task ? "yes" : undefined}>
                  {checkoutLabel(c, d?.notes)}
                </span>
                <span className="co-right">
                  {c.kind === "source" && <span className="co-tag">Wiki</span>}
                  {c.alias && <span className="co-host">{c.alias}</span>}
                  {c.dirty > 0 && (
                    <span className="co-dirty" title={`${c.dirty} files changed, not committed`}>
                      {c.dirty}
                    </span>
                  )}
                  {taskMark(c, tasks, annotations)}
                  {c.error && <StatusMark status="failed" />}
                </span>
              </SidebarMenuSubButton>
            </CheckoutMenu>
          </SidebarMenuSubItem>
        );
      })}
    </>
  );
}

function CheckoutMenu({
  repo,
  c,
  refresh,
  children,
}: {
  repo: RepoView;
  c: CheckoutView;
  refresh: () => void;
  children: React.ReactNode;
}) {
  const { go, refreshRepos, setup, hosts } = useStore();
  // herdr opens the checkout as a workspace, here or with --remote on its host.
  const herdr = c.alias ? hosts.find((h) => h.alias === c.alias)?.herdr : !!setup?.herdr;
  const run = (work: Promise<unknown>, done?: string) =>
    work.then(() => done && toast(done)).catch((e) => toast.error(message(e)));
  return (
    <ContextMenu>
      <ContextMenuTrigger asChild>{children}</ContextMenuTrigger>
      <ContextMenuContent>
        <ContextMenuItem onSelect={() => void run(backend.openTerminal(c.key))}>Open in Terminal</ContextMenuItem>
        {herdr && !c.error && (
          <ContextMenuItem
            onSelect={() =>
              void run(
                backend.openInHerdr(c.key, `${repo.name.split("/").pop()} · ${checkoutLabel(c)}`),
                "Opening it in herdr, in Terminal",
              )
            }
          >
            Open in herdr
          </ContextMenuItem>
        )}
        {!c.alias && (
          <ContextMenuItem onSelect={() => void run(backend.showInFinder(c.path))}>Show in Finder</ContextMenuItem>
        )}
        {c.kind !== "source" && !c.error && (
          <ContextMenuItem
            onSelect={() =>
              void backend
                .setWikiSource(repo.path, c.key)
                .then(async (r) => {
                  toast(
                    c.alias === repo.alias
                      ? `The Wiki is now built on ${checkoutLabel(c)}; its notes and tasks came along.`
                      : `The Wiki is now built on ${checkoutLabel(c)}. Notes stay on the other machine, in its .codenib/.`,
                  );
                  await refreshRepos();
                  go({ kind: "page", repo: r.path, page: "" });
                })
                .catch((e) => toast.error(message(e)))
            }
          >
            Build the Wiki here
          </ContextMenuItem>
        )}
        {(c.kind === "worktree" || c.kind === "task") && (
          <>
            <ContextMenuSeparator />
            <ContextMenuItem
              onSelect={() =>
                void backend
                  .removeWorktree(repo.path, c.key, false)
                  .then(() => {
                    toast(`Removed the worktree. The branch ${c.branch ?? ""} stays.`);
                    refresh();
                    go({ kind: "page", repo: repo.path, page: "" });
                  })
                  .catch((e) => {
                    const text = message(e);
                    toast.error(text, {
                      action: /modified|untracked|dirty|contains/i.test(text)
                        ? {
                            label: "Remove anyway",
                            onClick: () =>
                              void run(backend.removeWorktree(repo.path, c.key, true), "Removed, with its changes").then(
                                refresh,
                              ),
                          }
                        : undefined,
                    });
                  })
              }
            >
              Remove worktree
            </ContextMenuItem>
          </>
        )}
      </ContextMenuContent>
    </ContextMenu>
  );
}

/** Above a page shown for another checkout: what it changed, and where. */
export function CheckoutBanner({ repo, checkout, page }: { repo: string; checkout: string; page: string }) {
  const { checkouts, overlays, loadOverlay, go, view } = useStore();
  const c = checkouts[repo]?.find((x) => x.key === checkout);
  const state = overlays[checkout];
  const [fetching, setFetching] = useState(false);
  const label = c ? (c.task ? "This task's worktree" : checkoutLabel(c)) : checkout;
  const where = c?.alias ? ` on ${c.alias}` : "";
  const goPage = (id: string) =>
    go({ kind: view.kind === "map" || view.kind === "impact" ? view.kind : "page", repo, page: id, checkout });
  const actions = (
    <span className="cb-actions">
      <Button variant="ghost" size="sm" onClick={() => void backend.openTerminal(checkout).catch((e) => toast.error(message(e)))}>
        <TerminalSquare />
        Terminal
      </Button>
      <Button variant="ghost" size="sm" onClick={() => void loadOverlay(repo, checkout)} aria-label="Check again">
        <RefreshCw />
      </Button>
    </span>
  );
  if (!state || state.status === "loading")
    return (
      <div className="checkout-banner" role="status">
        <LoaderCircle className="status-spin" />
        <span>
          Reading what <strong>{label}</strong>
          {where} changed…
        </span>
      </div>
    );
  if (state.status === "need_fetch")
    return (
      <div className="checkout-banner is-warn" role="status">
        <span>
          The Wiki was built from <code>{state.base.slice(0, 8)}</code>, which <strong>{label}</strong>
          {where} has not fetched yet.
        </span>
        <span className="cb-actions">
          <Button
            size="sm"
            disabled={fetching}
            onClick={() => {
              setFetching(true);
              void backend
                .fetchCheckout(checkout)
                .then(() => loadOverlay(repo, checkout))
                .catch((e) => toast.error(message(e)))
                .finally(() => setFetching(false));
            }}
          >
            {fetching ? "Fetching…" : "Fetch"}
          </Button>
        </span>
      </div>
    );
  if (state.status === "error")
    return (
      <div className="checkout-banner is-warn" role="status">
        <span>
          Could not compare <strong>{label}</strong> with the Wiki: {state.error}
        </span>
        {actions}
      </div>
    );
  const { overlay, files, truncated } = state;
  const here = overlay.pages.find((p) => p.id === page);
  if (files === 0)
    return (
      <div className="checkout-banner" role="status">
        <div className="cb-main">
          <span>
            <strong>{label}</strong>
            {where} has no changes against the Wiki.
          </span>
          <CheckoutSessions repo={repo} checkout={checkout} files={[]} />
        </div>
        {actions}
      </div>
    );
  return (
    <div className="checkout-banner" role="status">
      <div className="cb-main">
        <span>
          <strong>{label}</strong>
          {where} changed {files} {files === 1 ? "file" : "files"}
          {overlay.pages.length > 0 ? (
            <>
              {" "}
              that {overlay.pages.length === 1 ? "one page explains" : `${overlay.pages.length} pages explain`}
              {here ? ", this one included" : ""}:
            </>
          ) : (
            <>; no page explains that code yet.</>
          )}
          {truncated && " (too large to place line by line; matched by file)"}
        </span>
        {overlay.pages.length > 0 && (
          <span className="cb-pages">
            {overlay.pages.slice(0, 8).map((p) => (
              <button
                key={p.id}
                type="button"
                className="cb-chip"
                data-doc={p.doc ? "yes" : undefined}
                data-here={p.id === page ? "yes" : undefined}
                onClick={() => goPage(p.id)}
                title={p.doc ? `A repository doc: ${p.files.join(", ")}` : p.files.join(", ")}
              >
                {p.doc && <FileText />}
                {p.title}
              </button>
            ))}
            {overlay.pages.length > 8 && <span className="cb-more">+{overlay.pages.length - 8}</span>}
          </span>
        )}
        {overlay.unplaced.length > 0 && (
          <details className="cb-unplaced">
            <summary>
              {overlay.unplaced.length} changed {overlay.unplaced.length === 1 ? "file" : "files"} no page cites
            </summary>
            <ul>
              {overlay.unplaced.slice(0, 40).map((f) => (
                <li key={f} className="mono">
                  {f}
                </li>
              ))}
            </ul>
          </details>
        )}
        <CheckoutSessions repo={repo} checkout={checkout} files={overlay.files} />
      </div>
      {actions}
    </div>
  );
}

/** Line ranges the shown checkout changed, for marking a page's paragraphs. */
export function useChangedRanges(repo: string): Record<string, [number, number][]> | null {
  const { overlays, view } = useStore();
  const checkout = viewCheckout(view);
  return useMemo(() => {
    if (!checkout || !("repo" in view) || view.repo !== repo) return null;
    const state = overlays[checkout];
    return state?.status === "ready" ? state.overlay.ranges : null;
  }, [overlays, checkout, view, repo]);
}

export function NewWorktreeDialog() {
  const { newWorktree, setNewWorktree, checkouts, repos, refreshCheckouts, go } = useStore();
  const repo = repos.find((r) => r.path === newWorktree?.repo);
  const clones = (checkouts[newWorktree?.repo ?? ""] ?? []).filter((c) => (c.kind === "source" || c.kind === "clone") && !c.error);
  const [branch, setBranch] = useState("");
  const [base, setBase] = useState("");
  const [clone, setClone] = useState<string>("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (newWorktree) {
      setBranch("");
      setBase("");
      setClone(newWorktree.clone ?? newWorktree.repo);
    }
  }, [newWorktree]);
  const valid = /^[A-Za-z0-9._/-]+$/.test(branch) && !branch.startsWith("-") && !branch.includes("..") && !branch.endsWith("/");
  const create = async () => {
    if (!newWorktree || !valid || busy) return;
    setBusy(true);
    try {
      const key = await backend.addWorktree(newWorktree.repo, clone || null, branch, base.trim() || null);
      await refreshCheckouts(newWorktree.repo);
      toast(`Made the worktree ${branch}.`);
      go({ kind: "page", repo: newWorktree.repo, page: "", checkout: key });
      setNewWorktree(null);
    } catch (error) {
      toast.error(message(error));
    } finally {
      setBusy(false);
    }
  };
  const where = clones.find((c) => c.key === clone);
  return (
    <Dialog open={newWorktree !== null} onOpenChange={(o) => !o && !busy && setNewWorktree(null)}>
      <DialogContent className="add-dialog">
        <DialogHeader>
          <DialogTitle>New worktree</DialogTitle>
          <DialogDescription>
            A second checkout of {repo?.name ?? "the repository"} on its own branch, in ~/CodeNib/worktrees
            {where?.alias ? ` on ${where.alias}` : ""}. The Wiki shows what it changes.
          </DialogDescription>
        </DialogHeader>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void create();
          }}
        >
          <label className="add-field" htmlFor="wt-branch">
            <span className="add-label">Branch</span>
            <Input
              id="wt-branch"
              autoFocus
              placeholder="feat/my-change"
              value={branch}
              onChange={(e) => setBranch(e.target.value.trim())}
              disabled={busy}
            />
            <span className="add-sub">A new branch, or an existing one to check out.</span>
          </label>
          <label className="add-field" htmlFor="wt-base">
            <span className="add-label">Start from</span>
            <Input
              id="wt-base"
              placeholder="The current commit"
              value={base}
              onChange={(e) => setBase(e.target.value)}
              disabled={busy}
            />
          </label>
          {clones.length > 1 && (
            <label className="add-field" htmlFor="wt-clone">
              <span className="add-label">In the clone</span>
              <Picker
                id="wt-clone"
                value={clone}
                onChange={setClone}
                options={clones.map((c) => ({ value: c.key, label: `${c.host} · ${c.path}` }))}
                placeholder="Choose a clone"
                disabled={busy}
              />
            </label>
          )}
          <DialogFooter>
            <Button type="button" variant="ghost" onClick={() => setNewWorktree(null)} disabled={busy}>
              Cancel
            </Button>
            <Button type="submit" disabled={!valid || busy}>
              {busy ? "Making…" : "Make worktree"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function hostState(h: HostView): { text: string; ok: boolean | null } {
  if (!h.probed) return { text: h.added ? "Not checked yet" : "In ~/.ssh/config", ok: null };
  if (!h.reachable) return { text: h.error ?? "Did not answer", ok: false };
  if (!h.version) return { text: `Reachable · CodeNib not installed${h.herdr ? " · herdr" : ""}`, ok: false };
  const agents = h.agents.filter((a) => a.installed && a.signed_in).map((a) => (a.id === "codex" ? "Codex" : "Claude Code"));
  return {
    text: `${h.version}${agents.length ? ` · ${agents.join(", ")} signed in` : " · no agent signed in"}${h.herdr ? " · herdr" : ""}`,
    ok: true,
  };
}

/** SSH hosts in the Accounts dialog: add, check, install CodeNib. */
export function HostsSection() {
  const { hosts, refreshHosts, probeHost } = useStore();
  const [checking, setChecking] = useState<string | null>(null);
  const [command, setCommand] = useState<Record<string, string>>({});
  useEffect(() => {
    void refreshHosts();
  }, [refreshHosts]);
  const added = hosts.filter((h) => h.added);
  const others = hosts.filter((h) => !h.added);
  useEffect(() => {
    for (const h of added) if (!h.probed) void probeHost(h.alias);
    // Probe each added host once, when the list first shows it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [added.map((h) => h.alias).join(",")]);
  const check = async (alias: string) => {
    setChecking(alias);
    await probeHost(alias);
    setChecking(null);
  };
  return (
    <section className="acct-row hosts-section" aria-label="Hosts">
      <div className="acct-head">
        <span className="acct-icon">
          <Server />
        </span>
        <div className="acct-title">
          <strong>Hosts</strong>
          <span className="acct-state" data-ok="unknown">
            Machines you reach with ssh, from ~/.ssh/config. CodeNib never asks for a password.
          </span>
        </div>
      </div>
      <div className="acct-body">
        {hosts.length === 0 && <p className="add-sub">No hosts in ~/.ssh/config.</p>}
        <ul className="host-list">
          {added.map((h) => {
            const state = hostState(h);
            return (
              <li key={h.alias} className="host-row" data-added={h.added ? "yes" : "no"}>
                <span className="sb-dot" data-ok={state.ok === null ? undefined : state.ok ? "yes" : "no"} />
                <span className="host-name mono">{h.alias}</span>
                <span className="host-state" title={state.text}>
                  {state.text}
                </span>
                <span className="host-actions">
                  {h.added && (
                    <Button size="sm" variant="ghost" disabled={checking === h.alias} onClick={() => void check(h.alias)}>
                      {checking === h.alias ? "Checking…" : "Check"}
                    </Button>
                  )}
                  {h.added && h.probed && h.reachable && !h.version && (
                    <Button
                      size="sm"
                      onClick={() =>
                        void backend
                          .installOnHost(h.alias)
                          .then(() => toast(`Installing CodeNib on ${h.alias} in Terminal. Check again when it finishes.`))
                          .catch((e) => toast.error(message(e)))
                      }
                    >
                      Install CodeNib
                    </Button>
                  )}
                  {h.added && (
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() =>
                        void backend
                          .removeHost(h.alias)
                          .then(() => refreshHosts())
                          .catch((e) => toast.error(message(e)))
                      }
                    >
                      Remove
                    </Button>
                  )}
                </span>
                {h.added && h.probed && h.reachable && !h.version && (
                  <form
                    className="host-command"
                    onSubmit={(e) => {
                      e.preventDefault();
                      void backend
                        .addHost(h.alias, command[h.alias] || null)
                        .then(() => check(h.alias))
                        .catch((err) => toast.error(message(err)));
                    }}
                  >
                    <Input
                      placeholder="Or the command that runs it there, e.g. ~/venv/bin/codenib"
                      value={command[h.alias] ?? h.codenib_command ?? ""}
                      onChange={(e) => setCommand((all) => ({ ...all, [h.alias]: e.target.value }))}
                    />
                    <Button size="sm" variant="outline" type="submit">
                      Use
                    </Button>
                  </form>
                )}
              </li>
            );
          })}
        </ul>
        {others.length > 0 && (
          <Picker
            value=""
            onChange={(alias) =>
              void backend
                .addHost(alias, null)
                .then(() => refreshHosts())
                .then(() => check(alias))
                .catch((e) => toast.error(message(e)))
            }
            options={others.map((h) => ({ value: h.alias, label: h.alias }))}
            placeholder={`Add a host from ~/.ssh/config (${others.length})`}
            search="Find a host"
            empty="No host by that name in ~/.ssh/config."
          />
        )}
      </div>
    </section>
  );
}

/** The add-repository dialog's side for a folder on a host. */
export function HostSide({
  host,
  setHost,
  path,
  setPath,
  disabled,
}: {
  host: string;
  setHost: (alias: string) => void;
  path: string;
  setPath: (path: string) => void;
  disabled: boolean;
}) {
  const { hosts, refreshHosts, probeHost } = useStore();
  useEffect(() => {
    void refreshHosts();
  }, [refreshHosts]);
  const chosen = hosts.find((h) => h.alias === host);
  useEffect(() => {
    if (host && chosen && !chosen.probed) void probeHost(host);
  }, [host, chosen, probeHost]);
  const state = chosen ? hostState(chosen) : null;
  return (
    <>
      <label className="add-field" htmlFor="host-alias">
        <span className="add-label">Host</span>
        <Picker
          id="host-alias"
          value={host}
          onChange={setHost}
          options={hosts.map((h) => ({ value: h.alias, label: h.alias }))}
          placeholder="Choose a host from ~/.ssh/config"
          search="Find a host"
          empty="No host by that name in ~/.ssh/config."
          disabled={disabled}
        />
        {state && (
          <span className="add-sub" data-ok={state.ok === null ? undefined : state.ok ? "yes" : "no"}>
            {chosen && !chosen.probed ? "Connecting…" : state.text}
          </span>
        )}
      </label>
      <HostFolderField
        host={host}
        reachable={!!chosen?.probed && chosen.reachable}
        path={path}
        setPath={setPath}
        disabled={disabled}
      />
    </>
  );
}

/** The last part of a path. */
function folderName(path: string): string {
  return path.split("/").filter(Boolean).pop() ?? path;
}

/**
 * A folder on a host: type a path, or pick from the host's folders that
 * complete it. It starts at the host's home folder; git checkouts are marked.
 */
function HostFolderField({
  host,
  reachable,
  path,
  setPath,
  disabled,
}: {
  host: string;
  reachable: boolean;
  path: string;
  setPath: (path: string) => void;
  disabled: boolean;
}) {
  const [found, setFound] = useState<HostFolders | null>(null);
  const [error, setError] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  // The host whose home folder was put in the field, once per host.
  const started = useRef("");
  // The parent passes a new setter on every render; asking again for each would never stop.
  const write = useRef(setPath);
  write.current = setPath;
  useEffect(() => {
    if (!host || !reachable) {
      setFound(null);
      return;
    }
    let live = true;
    const timer = setTimeout(
      () => {
        backend
          .hostFolders(host, path)
          .then((folders) => {
            if (!live) return;
            setFound(folders);
            setError("");
            setActive(0);
            if (!path && folders.home && started.current !== host) {
              started.current = host;
              write.current(`${folders.home}/`);
            }
          })
          .catch((e) => live && setError(message(e)));
      },
      path ? 150 : 0,
    );
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [host, reachable, path]);

  const folders = found?.folders ?? [];
  const shown = open && folders.length > 0;
  const typed = path.replace(/\/+$/, "");
  const exact = folders.find((f) => f.path === typed);
  const choose = (folder: HostFolder) => {
    // A checkout is the answer; another folder is a step on the way.
    setPath(folder.git ? folder.path : `${folder.path}/`);
    setOpen(!folder.git);
  };
  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      setOpen(true);
      if (folders.length) {
        const step = e.key === "ArrowDown" ? 1 : folders.length - 1;
        setActive((i) => (i + step) % folders.length);
      }
    } else if ((e.key === "Enter" || e.key === "Tab") && shown && folders[active]) {
      if (e.key === "Tab" && folders[active].path === typed) return;
      e.preventDefault();
      choose(folders[active]);
    }
  };

  let note = "An absolute path to a git checkout. CodeNib runs there and keeps running while this Mac sleeps.";
  let ok: "yes" | "no" | undefined;
  if (error) {
    note = `Could not list the folders on ${host}: ${error}`;
    ok = "no";
  } else if (exact?.git) {
    note = "A git checkout.";
    ok = "yes";
  } else if (exact) {
    note = "This folder is not a git checkout. Pick one marked git, or a folder inside it.";
    ok = "no";
  }
  return (
    <div className="add-field">
      <label className="add-label" htmlFor="host-path">
        Folder on the host
      </label>
      <div className="folder-field">
        <Input
          id="host-path"
          className="mono"
          placeholder={found?.home ? `${found.home}/code/repository` : "/home/me/code/repository"}
          value={path}
          onChange={(e) => {
            setPath(e.target.value.trim());
            setOpen(true);
          }}
          onFocus={() => setOpen(true)}
          onBlur={() => setOpen(false)}
          onKeyDown={onKeyDown}
          disabled={disabled}
          role="combobox"
          aria-autocomplete="list"
          aria-expanded={shown}
          aria-controls="host-path-folders"
          aria-activedescendant={shown ? `host-folder-${active}` : undefined}
        />
        {shown && (
          <ul className="folder-list" id="host-path-folders" role="listbox" aria-label="Folders">
            {folders.map((folder, i) => (
              <li
                key={folder.path}
                id={`host-folder-${i}`}
                role="option"
                aria-selected={i === active}
                className="folder-item"
                // Keep the focus in the field.
                onMouseDown={(e) => e.preventDefault()}
                onMouseEnter={() => setActive(i)}
                onClick={() => choose(folder)}
              >
                {folder.git ? <FolderGit2 aria-hidden /> : <Folder aria-hidden />}
                <span className="folder-name mono">{folderName(folder.path)}</span>
                {folder.git && <span className="folder-git">git</span>}
              </li>
            ))}
            {found?.more && <li className="folder-more">More folders: type more of the name.</li>}
          </ul>
        )}
      </div>
      <span className="add-sub" data-ok={ok}>
        {note}
      </span>
    </div>
  );
}
