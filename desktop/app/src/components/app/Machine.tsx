import { Laptop, LoaderCircle, Server } from "lucide-react";
import { useEffect, useState, type ReactNode, type RefObject } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import {
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { backend, message, type HostView, type RepoView, type WriterId } from "@/lib/backend";
import { agentsAt, machinesFor, THIS_MAC, type Machine } from "@/lib/machines";
import { agentName } from "@/lib/model";
import { comingProject, type Place } from "@/lib/newThreads";
import type { Placing } from "@/lib/placing";
import { useStore } from "@/lib/store";
import { Choice, Pick } from "./WhereBar";

/** A folder as the person would type it. */
const short = (path: string) => path.replace(/^\/(?:Users|home)\/[^/]+(?=\/|$)/, "~");
export const lastName = (repo: { name: string }) => repo.name.split("/").pop() ?? repo.name;

/** Where a project goes on a machine that does not have it, unless the person
 *  says otherwise: where this Mac puts the ones it clones. */
export const usualFolder = (repo: Pick<RepoView, "name" | "remote">) => `~/CodeNib/${repo.remote ?? lastName(repo)}`;

/** What a thread is about: the project it stands under, or the one that *to*
 *  names, which is in no folder that the app knows. */
export function aboutProject(here: RepoView, to: Place | undefined): RepoView {
  const name = comingProject(to);
  if (!to || name === null) return here;
  return { ...here, path: "", name, remote: to.slug ?? null, id: to.slug ? `github.com/${to.slug.toLowerCase()}` : null, clones: [], no_git: false, part_of: null };
}

/** Where the project comes from, as people call it; "" when only a copy of
 *  this one can be made, null when there is nothing to copy yet. */
function comesFrom(repo: RepoView): string | null {
  const id = repo.id ?? "";
  if (repo.no_git || id.startsWith("path:")) return null;
  if (!id) return repo.remote ? "GitHub" : "";
  if (/^(root|file):/.test(id)) return "";
  return id.startsWith("github.com/") ? "GitHub" : id.split("/")[0];
}

/** Why nothing can put the project on that machine, or null when something can. */
export function stuck(repo: RepoView, repos: RepoView[], alias: string): string | null {
  const name = lastName(repo);
  const from = comesFrom(repo);
  if (from) return null;
  if (from === null) return `${repo.no_git ? `Git does not keep ${name} yet` : `${name} has no commits yet`}, so there is nothing to put on another machine.`;
  const copies = [repo, ...repos.filter((r) => repo.id && r.id === repo.id)].flatMap((r) => [r.path, ...r.clones]);
  if (alias && copies.some((path) => path.startsWith("/"))) return null;
  return `${name} has no origin to clone it from${alias ? ", and this Mac has no copy to send" : ""}.`;
}

/** The machines a thread can run on, beside its project. */
export function MachinePick({ repo, to, onMachine, box, disabled }: { repo: string; to?: Place; onMachine: (machine: Machine) => void; box?: RefObject<HTMLElement | null>; disabled?: boolean }) {
  const { repos, hosts, refreshHosts, probeHost, refreshRepos } = useStore();
  const here = repos.find((r) => r.path === repo);
  if (!here) return null;
  const about = aboutProject(here, to);
  const machines = machinesFor(repos, hosts, about.path);
  if (to && !machines.some((m) => m.alias === to.alias)) machines.push({ alias: to.alias, name: to.alias });
  const others = hosts.filter((h) => !h.added && h.alias !== to?.alias && !machines.some((m) => m.alias === h.alias));
  const at = to ? to.alias : (here.alias ?? "");
  const detail = (m: Machine) => {
    const host = hosts.find((h) => h.alias === m.alias);
    if (host?.probed && !host.reachable) return "offline";
    if (m.folder) return <span className="mono">{short(m.folder)}</span>;
    return to?.fresh ? undefined : "not there yet";
  };
  return (
    <Pick
      icon={at ? <Server /> : <Laptop />}
      label={at || THIS_MAC}
      title="The machine it runs on"
      box={box}
      disabled={disabled}
      onOpen={() => {
        void refreshHosts();
        // It had nothing to put elsewhere when it was opened; it may by now.
        if (about.id?.startsWith("path:")) void backend.identify(repo).then(refreshRepos, () => undefined);
        for (const m of machines) if (m.alias && !hosts.find((h) => h.alias === m.alias)?.probed) void probeHost(m.alias);
      }}
    >
      <DropdownMenuLabel>Run {lastName(about)} on</DropdownMenuLabel>
      {machines.map((m) => (
        <Choice key={m.key ?? m.alias} on={to ? m.alias === to.alias && !m.key : m.key === repo} label={m.name} detail={detail(m)} onPick={() => onMachine(m)} />
      ))}
      <DropdownMenuSeparator />
      {others.length ? (
        <DropdownMenuSub>
          <DropdownMenuSubTrigger className="wb-more">Add a machine…</DropdownMenuSubTrigger>
          <DropdownMenuSubContent className="wb-menu wb-hosts">
            {others.map((h) => (
              <DropdownMenuItem key={h.alias} onSelect={() => onMachine({ alias: h.alias, name: h.alias })}>
                {h.alias}
              </DropdownMenuItem>
            ))}
          </DropdownMenuSubContent>
        </DropdownMenuSub>
      ) : (
        <p className="wb-hint">Other machines come from your ~/.ssh/config.</p>
      )}
    </Pick>
  );
}

/** A line under the box, with what can be done about it. */
function Note({ children, actions, status }: { children: ReactNode; actions?: ReactNode; status?: boolean }) {
  return (
    <div className="nt-folder nt-machine" role={status ? "status" : "note"}>
      {children}
      {actions && <div className="nt-actions">{actions}</div>}
    </div>
  );
}

/** What putting the project on the chosen machine takes, how far it is, and
 *  why it did not get there. *onMacFirst* gets it on this Mac, to copy it. */
export function MachineNote({
  project,
  to,
  placing,
  held,
  onFolder,
  onPlace,
  onMacFirst,
  onStop,
}: {
  project: RepoView;
  to: Place;
  placing?: Placing;
  held: boolean;
  onFolder: (folder: string) => void;
  onPlace: (copying?: boolean) => void;
  onMacFirst?: () => void;
  onStop: () => void;
}) {
  const { repos, hosts, probeHost, github } = useStore();
  const name = lastName(project);
  // What is on its way may first go to this Mac.
  const place = (placing ?? to).alias || THIS_MAC;
  const from = comesFrom(project);
  const host = hosts.find((h) => h.alias === to.alias);
  const waits = held && " What you wrote sends as soon as it is there.";

  // Asked when it is chosen, and again for a thread that still waits after the
  // app was closed or the machine was off.
  useEffect(() => {
    if (to.alias && !(host?.probed && host.reachable)) void probeHost(to.alias);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [to.alias, probeHost]);

  const never = to.fresh ? null : stuck(project, repos, to.alias);
  if (never)
    return (
      <Note>
        <p>{never}</p>
      </Note>
    );
  if (placing?.state === "going")
    return (
      <Note
        status
        actions={
          <Button variant="outline" size="sm" onClick={onStop}>
            Cancel
          </Button>
        }
      >
        <p className="nt-going">
          <LoaderCircle className="status-spin" />
          <span>
            {howFar(placing, name, to.fresh)}
            {waits}
          </span>
        </p>
      </Note>
    );

  const again = (copying?: boolean, label = "Try again") => (
    <Button variant="outline" size="sm" onClick={() => onPlace(copying)}>
      {label}
    </Button>
  );
  if (placing?.state === "refused") {
    const cannot = placing.why === "access" ? `${place} cannot read ${project.remote ?? name} on ${from || "its server"}.` : `${place} cannot reach ${from || "its server"}.`;
    if (placing.copy)
      return (
        <Note
          actions={
            <>
              <Button size="sm" onClick={() => onPlace(true)}>
                Copy it from this Mac
              </Button>
              {again()}
            </>
          }
        >
          <p>{cannot} This Mac has a copy: it can go there over SSH, with its history and your commits.</p>
          <p>{to.alias && from === "GitHub" ? "Your GitHub sign-in stays on this Mac." : "Edits you did not commit stay here."}</p>
        </Note>
      );
    // One of the person's own that is only on GitHub: their sign-in here can
    // read it, and the copy it gets goes on from here.
    const macFirst = onMacFirst && placing.alias && github?.signed_in;
    return (
      <Note
        actions={
          <>
            {macFirst && (
              <Button size="sm" onClick={onMacFirst}>
                Send it from this Mac
              </Button>
            )}
            {again()}
          </>
        }
      >
        <p>
          {cannot}{" "}
          {macFirst
            ? "This Mac can clone it with your sign-in and send that copy there over SSH."
            : placing.why === "network"
              ? "Check its connection."
              : placing.alias
                ? "Give that machine access of its own, for example with gh auth login there."
                : "Sign in under Accounts."}
        </p>
        {macFirst && <p>Your GitHub sign-in stays on this Mac.</p>}
      </Note>
    );
  }

  const copies = !from && !to.fresh;
  const folder = (go: ReactNode) => (
    <div className="nt-where">
      <label htmlFor="nt-folder-there">Folder</label>
      <Input
        id="nt-folder-there"
        className="mono"
        value={to.folder}
        spellCheck={false}
        autoComplete="off"
        onChange={(e) => onFolder(e.target.value)}
        onKeyDown={(e) => {
          if (e.key !== "Enter" || e.nativeEvent.isComposing) return;
          e.preventDefault();
          onPlace(copies);
        }}
      />
      {go}
    </div>
  );
  if (placing?.state === "failed")
    return (
      <Note>
        <p role="alert">{placing.error.replace(/([^.?!…])$/, "$1.")}</p>
        {folder(again(placing.copying))}
      </Note>
    );
  if (to.alias && !host?.probed)
    return (
      <Note status>
        <p className="nt-going">
          <LoaderCircle className="status-spin" />
          <span>Connecting to {to.alias}…</span>
        </p>
      </Note>
    );
  if (host && !(host.reachable && host.git))
    return (
      <Note
        actions={
          <Button variant="outline" size="sm" onClick={() => void probeHost(host.alias)}>
            Try again
          </Button>
        }
      >
        <p>{host.reachable ? `Git is not installed on ${place}. Install it there first.` : (host.error ?? `${place} did not answer.`)}</p>
      </Note>
    );
  const puts = to.fresh ? "creates it there" : from ? `clones it there from ${from}` : "copies it there from this Mac";
  const missing = host && (!host.version || host.outdated);
  const first = missing ? `${host.version ? "updates" : "installs"} CodeNib there, which takes a few minutes, and ${puts}` : `${puts} first`;
  if (to.fresh)
    return (
      <Note>
        <p>
          {name} is a new, empty project on {place}. Sending {first}.
        </p>
        {folder(again(false, missing ? "Prepare it now" : "Create now"))}
      </Note>
    );
  return (
    <Note>
      <p>
        {name} is not on {place} yet. Sending {first}
        {from ? `, with ${to.alias ? "that machine's own access" : "your sign-in here"}` : ""}.
      </p>
      {folder(again(copies, missing ? "Prepare it now" : from ? "Clone now" : "Copy now"))}
      <p>Already there? Type its folder, and that copy is used as it is.</p>
    </Note>
  );
}

/** How far a project is on its way to a machine. */
export function howFar(placing: Extract<Placing, { state: "going" }>, name: string, fresh?: boolean): string {
  const place = placing.alias || THIS_MAC;
  if (placing.step === "install") return `Installing CodeNib on ${place}. This takes a few minutes.`;
  if (fresh) return `Creating ${name} on ${place}…`;
  const doing = `${placing.copying ? "Copying" : "Cloning"} ${name} to ${place}`;
  if (placing.step === "unpack") return `${doing}: unpacking.`;
  return placing.percent === null ? `${doing}…` : `${doing}: ${placing.percent}%.`;
}

const troubled = (hosts: HostView[], alias: string, agent: WriterId) => {
  const found = alias ? agentsAt(null, hosts, alias)?.find((a) => a.id === agent) : undefined;
  return found && !(found.installed && found.signed_in) ? found : undefined;
};

/** The chosen agent cannot work on the machine the thread runs on, and what
 *  to do about it there. It looks again when the person comes back. */
export function HostAgentNote({ alias, agent }: { alias: string; agent: WriterId }) {
  const { hosts, probeHost } = useStore();
  const [checking, setChecking] = useState(false);
  const trouble = troubled(hosts, alias, agent);
  const off = !!trouble;
  useEffect(() => {
    if (!off) return;
    const look = () => void probeHost(alias);
    window.addEventListener("focus", look);
    return () => window.removeEventListener("focus", look);
  }, [off, alias, probeHost]);
  if (!trouble) return null;
  const check = () => {
    setChecking(true);
    void probeHost(alias).finally(() => setChecking(false));
  };
  return (
    <Note
      actions={
        <>
          {trouble.installed && (
            <Button variant="outline" size="sm" title="Opens Terminal" onClick={() => void backend.agentOnHost(alias, agent, "sign-in").catch((e) => toast.error(message(e)))}>
              Sign in on {alias}…
            </Button>
          )}
          <Button variant="outline" size="sm" disabled={checking} onClick={check}>
            {checking ? "Checking…" : "Check again"}
          </Button>
        </>
      }
    >
      <p>
        {agentName(agent)} is not {trouble.installed ? "signed in" : "installed"} on {alias}. Each machine has sign-ins of its own.
      </p>
    </Note>
  );
}
