// A repository's checkouts: its Wiki source, worktrees, task worktrees and
// other clones, here and on SSH hosts. The Wiki is built once, on the
// source; every other checkout shows how it differs from it.

import { BookOpen, Bot, ChevronDown, GitBranch, Info, LoaderCircle, Plus, RefreshCw, RotateCw, Server, TerminalSquare, X } from "lucide-react";
import { Fragment, useEffect, useMemo, useState } from "react";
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
import { Command, CommandEmpty, CommandInput, CommandItem, CommandList } from "@/components/ui/command";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { SidebarMenuSubButton, SidebarMenuSubItem } from "@/components/ui/sidebar";
import { goesOn } from "@/hooks/use-box";
import { backend, message, type CheckoutView, type HostView, type RepoView } from "@/lib/backend";
import { branchKey, branchOf, placeOf, useShown } from "@/lib/places";
import { agentName, ago, isDocPage, taskNeed, taskTitle, type Annotation, type Task } from "@/lib/model";
import { repoPath, useStore, viewCheckout } from "@/lib/store";
import { Row } from "./AccountRow";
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
  const d = data[repo.path];
  const tasks = d?.notes?.tasks ?? [];
  // A task's worktree is listed with its thread, where it opens with its steps.
  const list = checkouts[repo.path]?.filter((c) => !c.task || !tasks.some((t) => t.id.toUpperCase() === c.task));
  const annotations = d?.notes?.annotations ?? [];
  const isHere = "repo" in view && view.repo === repo.path;
  const shown = viewCheckout(view);
  const page = view.kind === "page" && isHere ? view.page : "";
  const shownBranch = isHere ? branchOf(shown) : null;
  // The same file or page, in another checkout: comparing the two is why
  // one is chosen.
  const show = (checkout?: string) =>
    go(
      isHere && view.kind === "files"
        ? { ...view, checkout, line: undefined }
        : { kind: "page", repo: repo.path, page, checkout },
    );
  const buttons = (
    <span className="co-adds">
      <BranchPicker repo={repo} onPick={(b) => show(b.worktree === null ? branchKey(b.name) : b.worktree)} />
      <button
        type="button"
        className="co-add"
        title="New worktree"
        aria-label="New worktree"
        onClick={() => setNewWorktree({ repo: repo.path })}
      >
        <Plus />
      </button>
    </span>
  );

  if ((!list || list.length <= 1) && shownBranch === null) {
    // One checkout: nothing to choose between; offer a worktree.
    return (
      <li className="co-head">
        <span>{list?.[0] ? checkoutLabel(list[0]) : "Checkouts"}</span>
        {list?.[0]?.alias && <span className="co-host">{list[0].alias}</span>}
        {buttons}
      </li>
    );
  }
  return (
    <>
      <li className="co-head">
        <span>Checkouts</span>
        {buttons}
      </li>
      {(list ?? []).map((c) => {
        const active = isHere && (c.kind === "source" ? !shown : shown === c.key);
        const open = () => show(c.kind === "source" ? undefined : c.key);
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
      {shownBranch !== null && (
        <SidebarMenuSubItem>
          <SidebarMenuSubButton isActive className="co-row" data-kind="branch" title="Read from git; no worktree is made">
            <GitBranch />
            <span className="co-name">{shownBranch}</span>
            <span className="co-right">
              <span className="co-tag">Read-only</span>
            </span>
          </SidebarMenuSubButton>
        </SidebarMenuSubItem>
      )}
    </>
  );
}

interface Branch {
  name: string;
  commit: string;
  date: string;
  subject: string;
  worktree: string;
}

/** Choose a branch to look at. One that a worktree has checked out opens
 *  that worktree; any other is read from git, and nothing is checked out. */
function BranchPicker({
  repo,
  onPick,
}: {
  repo: RepoView;
  onPick: (branch: { name: string; worktree: string | null | undefined }) => void;
}) {
  const { data, call, checkouts } = useStore();
  const [open, setOpen] = useState(false);
  const [branches, setBranches] = useState<Branch[] | null>(null);
  const [error, setError] = useState("");
  const path = repoPath(data[repo.path], "/branches");
  useEffect(() => {
    if (!open || !path) return;
    let live = true;
    setError("");
    call<{ branches: Branch[] }>(repo.path, "GET", path)
      .then((r) => live && setBranches(r.branches))
      .catch((e) => live && setError(message(e)));
    return () => {
      live = false;
    };
  }, [open, path, repo.path, call]);
  const list = checkouts[repo.path] ?? [];
  // The checkout, by the key the window knows it by, that has the branch.
  const checkedOut = (b: Branch) => {
    if (!b.worktree) return null;
    const c = list.find((x) => x.branch === b.name && !x.error && placeOf(repo.path, x.key, list) !== null);
    return c ? (c.kind === "source" ? undefined : c.key) : null;
  };
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <button type="button" className="co-add" title="Look at a branch" aria-label="Look at a branch">
          <GitBranch />
        </button>
      </PopoverTrigger>
      <PopoverContent className="picker-menu branch-menu" align="start">
        <Command>
          <CommandInput placeholder="Find a branch" />
          <CommandList>
            <CommandEmpty>{error || (branches ? "No branch matches." : "Listing the branches…")}</CommandEmpty>
            {(branches ?? []).map((b) => {
              const worktree = checkedOut(b);
              return (
                <CommandItem
                  key={b.name}
                  value={b.name}
                  title={b.subject}
                  onSelect={() => {
                    setOpen(false);
                    onPick({ name: b.name, worktree });
                  }}
                >
                  <span className="picker-label mono">{b.name}</span>
                  <span className="branch-age">
                    {worktree === undefined ? "Wiki" : worktree ? "Worktree" : ago(b.date)}
                  </span>
                </CommandItem>
              );
            })}
          </CommandList>
        </Command>
      </PopoverContent>
    </Popover>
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
  const { go, view, refreshRepos, setup, hosts } = useStore();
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
                    // Only what was read from it has to go.
                    if (viewCheckout(view) === c.key) go({ kind: "page", repo: repo.path, page: "" });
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

/** The line under the title bar, over a file or a page shown for another
 *  checkout or a branch: one sentence, and what can be done about it. */
function Strip({
  icon,
  children,
  why,
  actions,
  more,
  open: first = false,
}: {
  icon: React.ReactNode;
  children: React.ReactNode;
  /** The whole story, when pointed at. */
  why?: string;
  actions?: React.ReactNode;
  /** Kept folded under the line. */
  more?: React.ReactNode;
  open?: boolean;
}) {
  const [open, setOpen] = useState(first);
  return (
    <div className="checkout-banner" role="status">
      <div className="cb-line">
        {icon}
        <span className="cb-text" title={why}>
          {children}
        </span>
        <span className="cb-actions">
          {actions}
          {more && (
            <Button
              variant="ghost"
              size="icon-xs"
              aria-expanded={open}
              aria-label={open ? "Less" : "More"}
              title={open ? "Less" : "Its files and sessions"}
              onClick={() => setOpen(!open)}
            >
              <ChevronDown className={open ? "is-open" : undefined} />
            </Button>
          )}
        </span>
      </div>
      {more && open && <div className="cb-main">{more}</div>}
    </div>
  );
}

/** What a checkout or a branch changed, and whether its files can be read. */
export function CheckoutBanner({
  repo,
  checkout,
  page,
  open,
}: {
  repo: string;
  checkout: string;
  page: string;
  /** Asked for by name, it opens with its files and sessions. */
  open?: boolean;
}) {
  const { setNewWorktree } = useStore();
  const branch = branchOf(checkout);
  const { unread } = useShown(repo, checkout);
  if (branch !== null) {
    // "origin/x" becomes a local branch x that starts from it.
    const remote = /^(origin|upstream)\/(.+)$/.exec(branch);
    return (
      <Strip
        icon={<GitBranch />}
        why="It is read from git. Nothing is checked out, so its files are read-only."
        actions={
          <Button
            variant="ghost"
            size="sm"
            onClick={() => setNewWorktree({ repo, branch: remote?.[2] ?? branch, base: remote ? branch : undefined })}
          >
            Make a worktree
          </Button>
        }
      >
        <strong>{branch}</strong> is read-only
      </Strip>
    );
  }
  return <ChangesBanner key={checkout} repo={repo} checkout={checkout} page={page} open={open} unread={unread} />;
}

function ChangesBanner({
  repo,
  checkout,
  page,
  open,
  unread,
}: {
  repo: string;
  checkout: string;
  page: string;
  open?: boolean;
  /** A separate clone, whose files are not at hand: the Wiki's are shown. */
  unread: boolean;
}) {
  const { checkouts, overlays, loadOverlay, go } = useStore();
  const c = checkouts[repo]?.find((x) => x.key === checkout);
  const state = overlays[checkout];
  const [fetching, setFetching] = useState(false);
  const label = c ? (c.task ? "This task's worktree" : checkoutLabel(c)) : checkout;
  const where = c?.alias ? ` on ${c.alias}` : "";
  const mine = unread ? "Showing the Wiki's files, not this clone's" : "";
  const own = unread
    ? "CodeNib cannot read this separate clone's files from here. To read them, right-click the clone and choose Build the Wiki here."
    : "";
  const terminal = (
    <Button
      variant="ghost"
      size="icon-xs"
      aria-label="Open in Terminal"
      title="Open in Terminal"
      onClick={() => void backend.openTerminal(checkout).catch((e) => toast.error(message(e)))}
    >
      <TerminalSquare />
    </Button>
  );
  const again = (
    <Button
      variant="ghost"
      size="icon-xs"
      aria-label="Check again"
      title="Check again"
      onClick={() => void loadOverlay(repo, checkout)}
    >
      <RefreshCw />
    </Button>
  );
  if (!state || state.status === "loading")
    return (
      <Strip icon={unread ? <Info /> : <LoaderCircle className="status-spin" />} why={own || undefined}>
        {mine || (
          <>
            Reading what <strong>{label}</strong>
            {where} changed…
          </>
        )}
      </Strip>
    );
  if (state.status === "need_fetch")
    return (
      <Strip
        icon={<Info />}
        why={[own, `${label}${where} has not fetched ${state.base.slice(0, 8)}, the commit the Wiki was built from.`]
          .filter(Boolean)
          .join(" ")}
        actions={
          <Button
            variant="ghost"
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
        }
      >
        {mine || (
          <>
            <strong>{label}</strong>
            {where} is behind the Wiki
          </>
        )}
      </Strip>
    );
  if (state.status === "error")
    return (
      <Strip icon={<Info />} why={[own, state.error].filter(Boolean).join(" ")} actions={again}>
        Could not compare <strong>{label}</strong> with the Wiki: {state.error}
      </Strip>
    );
  const { overlay, files, truncated } = state;
  const docs = overlay.pages.filter((p) => isDocPage(p.id));
  return (
    <Strip
      icon={unread ? <Info /> : <GitBranch />}
      why={[own, truncated ? "The change is too large to place line by line; it is matched by file." : ""]
        .filter(Boolean)
        .join(" ") || undefined}
      open={open}
      actions={
        <>
          {terminal}
          {again}
        </>
      }
      more={
        files > 0 || !unread ? (
          <>
            {overlay.files.length > 0 && (
              <ul className="cb-files" ref={goesOn}>
                {overlay.files.slice(0, 40).map((f) => (
                  <li key={f} className="mono">
                    {f}
                  </li>
                ))}
              </ul>
            )}
            <CheckoutSessions repo={repo} checkout={checkout} files={overlay.files} />
          </>
        ) : undefined
      }
    >
      {mine ? (
        `${mine} · `
      ) : (
        <>
          <strong>{label}</strong>
          {where} ·{" "}
        </>
      )}
      {files === 0 ? "no changes" : `${files} ${files === 1 ? "file" : "files"} changed`}
      {docs.length > 0 && (
        <span className="cb-pages">
          {" · in "}
          {docs.slice(0, 4).map((p, i) => (
            <Fragment key={p.id}>
              {i > 0 && ", "}
              <button
                type="button"
                className="cb-chip"
                data-here={p.id === page ? "yes" : undefined}
                onClick={() => go({ kind: "page", repo, page: p.id, checkout })}
                title={`Links to ${p.files.join(", ")}`}
              >
                {p.title}
              </button>
            </Fragment>
          ))}
          {docs.length > 4 && ` and ${docs.length - 4} more`}
        </span>
      )}
    </Strip>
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
      setBranch(newWorktree.branch ?? "");
      setBase(newWorktree.base ?? "");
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
            A second checkout of {repo?.name ?? "the project"} on its own branch, in ~/CodeNib/worktrees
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

/** What is known of a machine, and whether it is ready: it is not ("no") when it
 *  does not answer, and it needs something from the person first ("look") when
 *  CodeNib there is missing or old. */
function hostState(h: HostView): { text: string; ok?: "yes" | "look" | "no" } {
  if (!h.probed) return { text: h.added ? "Not checked yet" : "Not added" };
  if (!h.reachable) return { text: h.error ?? "Did not answer", ok: "no" };
  if (!h.version) return { text: `Reachable · CodeNib not installed${h.herdr ? " · herdr" : ""}`, ok: "look" };
  if (h.outdated) return { text: `${h.version} · needs an update`, ok: "look" };
  const agents = h.agents.filter((a) => a.installed && a.signed_in).map((a) => agentName(a.id));
  const stale = h.agents.filter((a) => a.problem).map((a) => `${agentName(a.id)} needs an update`);
  return {
    text: `${h.version}${agents.length ? ` · ${agents.join(", ")} signed in` : " · no agent signed in"}${stale.map((t) => ` · ${t}`).join("")}${h.herdr ? " · herdr" : ""}`,
    ok: "yes",
  };
}

/** What is said of a machine in its own row, which has its name already: the
 *  sentence goes on from the name instead of saying it again. */
function afterName(name: string, text: string): string {
  if (text.startsWith(`${name} `)) return text.slice(name.length + 1);
  return text.startsWith(`${name}'s `) ? `Its ${text.slice(name.length + 3)}` : text;
}

/** SSH hosts in the Accounts dialog: add, check, install CodeNib. */
export function HostsSection() {
  const { hosts, refreshHosts, probeHost, updateHost } = useStore();
  const [checking, setChecking] = useState<string | null>(null);
  const [command, setCommand] = useState<Record<string, string>>({});
  const [showAll, setShowAll] = useState(false);
  useEffect(() => {
    void refreshHosts();
  }, [refreshHosts]);
  const added = hosts.filter((h) => h.added);
  // ~/.ssh/config can name dozens of machines: list the added ones, and the
  // rest only when asked (all of them when none is added yet, up to a few).
  const others = hosts.filter((h) => !h.added);
  const folded = !showAll && others.length > 3;
  const shownHosts = folded ? [...added, ...(added.length ? [] : others.slice(0, 3))] : hosts;
  const hidden = hosts.length - shownHosts.length;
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
    <Row
      icon={<Server />}
      name="Hosts"
      className="hosts-section"
      state="Machines in ~/.ssh/config. CodeNib never asks for a password."
      ok={null}
    >
        {hosts.length === 0 && <p className="add-sub">No hosts in ~/.ssh/config.</p>}
        <ul className="host-list">
          {shownHosts.map((h) => {
            const state = hostState(h);
            return (
              <li key={h.alias} className="host-row" data-added={h.added ? "yes" : "no"}>
                <span className="sb-dot" data-ok={state.ok} />
                <span className="host-what">
                  <span className="host-name">{h.alias}</span>
                  <span className="host-state">{afterName(h.alias, state.text)}</span>
                </span>
                <span className="host-actions">
                  {!h.added && (
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() =>
                        void backend
                          .addHost(h.alias, null)
                          .then(() => refreshHosts())
                          .then(() => check(h.alias))
                          .catch((e) => toast.error(message(e)))
                      }
                    >
                      Add
                    </Button>
                  )}
                  {h.added && h.probed && h.reachable && (!h.version || h.outdated) && (
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={checking === h.alias}
                      title={
                        h.outdated
                          ? `Install this app's CodeNib on ${h.alias} and start its projects there again`
                          : `Install this app's CodeNib on ${h.alias}`
                      }
                      onClick={() => {
                        setChecking(h.alias);
                        void updateHost(h.alias)
                          .then((failed) => {
                            if (failed) toast.error(`CodeNib did not install on ${h.alias}`, { description: failed });
                          })
                          .catch((e) => toast.error(message(e)))
                          .finally(() => setChecking(null));
                      }}
                    >
                      {checking === h.alias
                        ? h.outdated
                          ? "Updating…"
                          : "Installing…"
                        : h.outdated
                          ? "Update CodeNib"
                          : "Install CodeNib"}
                    </Button>
                  )}
                  {h.added && (
                    <Button
                      size="icon-sm"
                      variant="ghost"
                      title={`Check ${h.alias} again`}
                      aria-label={`Check ${h.alias} again`}
                      disabled={checking === h.alias}
                      onClick={() => void check(h.alias)}
                    >
                      <RotateCw className={checking === h.alias ? "status-spin" : undefined} />
                    </Button>
                  )}
                  {h.added && (
                    <Button
                      size="icon-sm"
                      variant="ghost"
                      title={`Remove ${h.alias}`}
                      aria-label={`Remove ${h.alias}`}
                      onClick={() =>
                        void backend
                          .removeHost(h.alias)
                          .then(() => refreshHosts())
                          .catch((e) => toast.error(message(e)))
                      }
                    >
                      <X />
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
        {hidden > 0 && (
          <Button size="sm" variant="ghost" className="host-more" onClick={() => setShowAll(true)}>
            Show {hidden} more from ~/.ssh/config
          </Button>
        )}
        {showAll && others.length > 3 && (
          <Button size="sm" variant="ghost" className="host-more" onClick={() => setShowAll(false)}>
            Show fewer
          </Button>
        )}
    </Row>
  );
}

/** The add-repository dialog's side for a folder on a host. */
/** Where a typed host path splits: the folder to list, and the start of the
 *  name being typed in it. "~/co" lists "~" for "co"; "" lists home. */
export function pathParts(path: string): { dir: string; stem: string } {
  const cut = path.lastIndexOf("/");
  if (cut < 0) return { dir: "", stem: path === "~" ? "" : path };
  return { dir: path.slice(0, cut) || "/", stem: path.slice(cut + 1) };
}

export function HostSide({
  host,
  setHost,
  path,
  setPath,
  disabled,
  onBare,
}: {
  host: string;
  setHost: (alias: string) => void;
  path: string;
  setPath: (path: string) => void;
  disabled: boolean;
  /** Told whether the folder is seen to be no checkout: nothing opens there. */
  onBare: (bare: boolean) => void;
}) {
  const { hosts, refreshHosts, probeHost, updateHost } = useStore();
  useEffect(() => {
    void refreshHosts();
  }, [refreshHosts]);
  const chosen = hosts.find((h) => h.alias === host);
  useEffect(() => {
    if (host && chosen && !chosen.probed) void probeHost(host);
  }, [host, chosen, probeHost]);
  const state = chosen ? hostState(chosen) : null;
  const [installing, setInstalling] = useState(false);
  const [installLog, setInstallLog] = useState("");

  const install = async () => {
    setInstalling(true);
    setInstallLog("");
    try {
      const failed = await updateHost(host);
      if (failed) setInstallLog(failed);
    } catch (e) {
      setInstallLog(message(e));
    } finally {
      setInstalling(false);
    }
  };

  // Path completion: list the folder being typed in, as an editor's remote
  // Open Folder does. Listings are kept per folder while the dialog is open.
  const [listings, setListings] = useState<Record<string, { dir: string; entries: [string, boolean][] } | "error">>({});
  /** The list is there from the first look at the field on. Taken away when the
   *  field is left, it would move the key to open from under the pointer. */
  const [looked, setLooked] = useState(false);
  const [pick, setPick] = useState(0);
  const { dir, stem } = pathParts(path);
  const key = `${host}\u0000${dir}`;
  const listing = listings[key];
  useEffect(() => {
    if (!host || !looked || !chosen?.reachable || listing) return;
    const timer = window.setTimeout(() => {
      backend
        .listHostFolders(host, dir)
        .then((found) => setListings((was) => ({ ...was, [key]: found })))
        .catch(() => setListings((was) => ({ ...was, [key]: "error" })));
    }, 150);
    return () => window.clearTimeout(timer);
  }, [host, dir, key, looked, chosen?.reachable, listing]);
  const matches =
    listing && listing !== "error"
      ? listing.entries
          .filter(([name]) => name.toLowerCase().startsWith(stem.toLowerCase()))
          .filter(([name]) => stem.startsWith(".") || !name.startsWith("."))
          .slice(0, 12)
      : [];
  useEffect(() => setPick(0), [dir, stem]);
  const complete = (name: string) => {
    if (listing && listing !== "error") setPath(`${listing.dir.replace(/\/$/, "")}/${name}/`);
  };
  const exact = listing && listing !== "error" ? listing.entries.find(([name]) => name === stem) : undefined;
  // A path ending in "/" lists that folder itself: a checkout holds .git.
  const inside = path.endsWith("/") && listing && listing !== "error" ? listing.entries.some(([n]) => n === ".git") : null;
  const bare = (!!exact && !exact[1]) || inside === false;
  useEffect(() => onBare(bare), [bare, onBare]);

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
          <span className="add-sub" data-ok={state.ok}>
            {chosen && !chosen.probed ? "Connecting…" : state.text}
            {chosen?.probed && chosen.reachable && (!chosen.version || chosen.outdated) && (
              <>
                {" · "}
                <button type="button" className="sb-link" onClick={() => void install()} disabled={installing || disabled}>
                  {installing ? (
                    <>
                      <LoaderCircle className="spin" /> {chosen.outdated ? "Updating" : "Installing"} on {host}… (a few minutes)
                    </>
                  ) : chosen.outdated ? (
                    `Update it on ${host}`
                  ) : (
                    `Install it on ${host}`
                  )}
                </button>
              </>
            )}
          </span>
        )}
        {installLog && (
          <>
            <span className="add-sub" data-ok="no">
              CodeNib did not install on {host}. What it said last:
            </span>
            {/* Why it stopped is at its end. */}
            <pre className="add-log" ref={(log) => log?.scrollTo(0, log.scrollHeight)}>
              {installLog}
            </pre>
          </>
        )}
      </label>
      <div className="add-field">
        <label className="add-label" htmlFor="host-path">
          Folder on the host
        </label>
        <Input
          id="host-path"
          className="mono"
          placeholder={host ? "Type a path, or pick from the list" : "/home/me/code/project"}
          value={path}
          autoComplete="off"
          spellCheck={false}
          onChange={(e) => setPath(e.target.value.trim())}
          onFocus={() => setLooked(true)}
          onKeyDown={(e) => {
            if (!matches.length || inside) return;
            if (e.key === "ArrowDown") {
              e.preventDefault();
              setPick((p) => (p + 1) % matches.length);
            } else if (e.key === "ArrowUp") {
              e.preventDefault();
              setPick((p) => (p - 1 + matches.length) % matches.length);
            } else if (e.key === "Tab" || (e.key === "Enter" && stem)) {
              e.preventDefault();
              complete(matches[pick][0]);
            }
          }}
          disabled={disabled}
        />
        {/* In a checkout there is nothing more to pick. */}
        {looked && host && !inside && matches.length > 0 && (
          <ul className="add-suggest" role="listbox">
            {matches.map(([name, git], index) => (
              <li
                key={name}
                role="option"
                aria-selected={index === pick}
                data-active={index === pick ? "yes" : "no"}
                onMouseMove={() => index !== pick && setPick(index)}
                onMouseDown={(e) => {
                  e.preventDefault();
                  complete(name);
                }}
              >
                <span className="mono">{name}/</span>
                {git && <span className="add-git">git</span>}
              </li>
            ))}
          </ul>
        )}
        <span className="add-sub">
          {listing === "error"
            ? `${dir || "~"} is not a folder on ${host}.`
            : bare
              ? "Not a git checkout: pick a folder marked git."
              : inside || exact?.[1]
                ? "A git checkout."
                : "An absolute path to a git checkout. CodeNib runs there and keeps running while this Mac sleeps."}
        </span>
      </div>
    </>
  );
}
