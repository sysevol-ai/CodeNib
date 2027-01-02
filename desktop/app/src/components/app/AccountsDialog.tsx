import { ArrowLeftRight, BarChart3, Copy, ExternalLink, Github, LoaderCircle, RotateCw } from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { backend, message, type AgentStatus, hostOf, type DeviceCode, type GitHubStatus, type UsageStatus } from "@/lib/backend";
import { useStore } from "@/lib/store";
import { comparing, setCompareBy, useCompareBy } from "@/lib/compareBy";
import { agentName } from "@/lib/model";
import { today, usageEnabled } from "@/lib/usage";
import { Row } from "./AccountRow";
import { AgentLogo } from "./AgentLogo";
import { HostsSection } from "./Checkouts";
import { SettingPicks } from "./ModelPick";
import { Choice, Pick } from "./WhereBar";

const SOURCE: Record<string, string> = {
  codenib: "saved in your keychain by CodeNib",
  "github-cli": "from the GitHub CLI (gh)",
  environment: "from GITHUB_TOKEN",
  git: "from git's saved sign-in for github.com",
};

const TOKEN_URL =
  "https://github.com/settings/tokens/new?scopes=repo,read:user&description=CodeNib%20for%20Mac";

function GitHubRow() {
  const { github, setGithub } = useStore();
  const [token, setToken] = useState("");
  const [pasting, setPasting] = useState(false);
  const [busy, setBusy] = useState(false);
  const [device, setDevice] = useState<DeviceCode | null>(null);

  const done = (status: GitHubStatus) => {
    setGithub(status);
    setToken("");
    setPasting(false);
    setDevice(null);
    if (status.signed_in) toast(`Signed in to GitHub as ${status.login}`);
  };

  const useToken = async () => {
    setBusy(true);
    try {
      done(await backend.githubUseToken(token));
    } catch (error) {
      toast.error(message(error));
    } finally {
      setBusy(false);
    }
  };

  const deviceSignIn = async () => {
    setBusy(true);
    try {
      const code = await backend.githubDeviceStart();
      setDevice(code);
      done(await backend.githubDeviceWait(code));
    } catch (error) {
      const text = message(error);
      if (text !== "cancelled") toast.error(text);
      setDevice(null);
    } finally {
      setBusy(false);
    }
  };

  const signOut = async () => {
    try {
      setGithub(await backend.githubSignOut());
    } catch (error) {
      toast.error(message(error));
    }
  };

  const state = !github
    ? "Checking…"
    : github.signed_in
      ? `Signed in as ${github.login}${github.source ? ` · ${SOURCE[github.source] ?? github.source}` : ""}`
      : github.problem
        ? github.problem
        : "Not signed in. Public repositories still open.";

  return (
    <Row
      icon={<Github />}
      name="GitHub"
      state={state}
      ok={github ? github.signed_in : null}
      action={
        github?.signed_in && github.source === "codenib" ? (
          <Button variant="outline" size="sm" onClick={() => void signOut()}>
            Sign out
          </Button>
        ) : github && !github.signed_in && !device && github.device_sign_in ? (
          <Button size="sm" onClick={() => void deviceSignIn()} disabled={busy}>
            Sign in
          </Button>
        ) : github && !github.signed_in && !device && !pasting ? (
          <Button
            size="sm"
            onClick={() => {
              setPasting(true);
              void backend.openExternal(TOKEN_URL);
            }}
          >
            Use a token
          </Button>
        ) : null
      }
    >
      {github?.signed_in && github.source !== "codenib" && (
        <p className="add-sub">
          CodeNib uses the sign-in you already have. Change it where it lives, or paste a token to use another
          account.{" "}
          <button type="button" className="sb-link" onClick={() => setPasting(true)}>
            Use a token instead
          </button>
        </p>
      )}
      {device && (
        <div className="acct-device" role="status">
          <span className="add-sub">Enter this code on github.com, in the page that just opened:</span>
          <div className="acct-code">
            <code>{device.user_code}</code>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => void navigator.clipboard.writeText(device.user_code).then(() => toast("Code copied"))}
            >
              <Copy />
              Copy
            </Button>
          </div>
          <span className="add-sub acct-wait">
            <LoaderCircle className="status-spin" /> Waiting for GitHub…
            <Button variant="ghost" size="sm" onClick={() => void backend.githubDeviceCancel()}>
              Cancel
            </Button>
          </span>
        </div>
      )}
      {github?.device_sign_in && !github.signed_in && !device && !pasting && (
        <p className="add-sub">
          Opens github.com to confirm.{" "}
          <button type="button" className="sb-link" onClick={() => setPasting(true)}>
            Use a token instead
          </button>
        </p>
      )}
      {github && !github.signed_in && !github.device_sign_in && !device && !pasting && (
        <p className="add-sub">
          This build has no browser sign-in yet. A token takes a minute: github.com opens with the right scope already
          chosen. If you use the GitHub CLI, its sign-in is found by itself.
        </p>
      )}
      {pasting && (
        <div className="acct-token">
          <span className="add-sub">
            Create a token with the <code>repo</code> scope{" "}
            <button type="button" className="sb-link" onClick={() => void backend.openExternal(TOKEN_URL)}>
              on github.com <ExternalLink />
            </button>
            , then paste it here. For an organization with single sign-on, press “Configure SSO” beside the new token and
            authorize it. It is saved in your macOS keychain, never in a file.
          </span>
          <div className="field-row">
            <Input
              type="password"
              value={token}
              onChange={(e) => setToken(e.target.value)}
              placeholder="ghp_… or github_pat_…"
              aria-label="GitHub token"
              autoComplete="off"
              spellCheck={false}
              onKeyDown={(e) => e.key === "Enter" && token.trim() && void useToken()}
            />
            <Button size="sm" onClick={() => void useToken()} disabled={busy || !token.trim()}>
              {busy ? "Checking…" : "Save"}
            </Button>
            <Button variant="ghost" size="sm" onClick={() => setPasting(false)} disabled={busy}>
              Cancel
            </Button>
          </div>
        </div>
      )}
    </Row>
  );
}

function AgentRow({ agent }: { agent: AgentStatus }) {
  const state = !agent.installed
    ? "Not installed"
    : agent.signed_in
      ? `Signed in${agent.detail ? ` · ${agent.detail}` : ""}`
      : "Installed, not signed in";
  const run = (action: () => Promise<void>, hint: string) =>
    action()
      .then(() => toast(hint))
      .catch((error) => toast.error(message(error)));
  return (
    <Row
      icon={<AgentLogo id={agent.id} />}
      name={agent.name}
      state={state}
      ok={agent.installed && agent.signed_in}
      action={
        !agent.installed ? (
          <Button
            variant="outline"
            size="sm"
            title={`Runs in Terminal: ${agent.install}`}
            onClick={() =>
              void run(() => backend.agentInstall(agent.id), `Installing ${agent.name} in Terminal. Come back when it finishes.`)
            }
          >
            Install
          </Button>
        ) : !agent.signed_in ? (
          <Button
            variant="outline"
            size="sm"
            title="Opens Terminal"
            onClick={() =>
              void run(() => backend.agentSignIn(agent.id), `Sign in to ${agent.name} in Terminal, then come back.`)
            }
          >
            Sign in
          </Button>
        ) : null
      }
    >
      {!agent.installed && (
        <p className="add-sub">
          Runs in Terminal.{" "}
          <button type="button" className="sb-link" onClick={() => void backend.openExternal(agent.docs)}>
            Setup guide <ExternalLink />
          </button>
        </p>
      )}
      {!agent.installed && <code className="acct-cmd">{agent.install}</code>}
    </Row>
  );
}

/** What a new card with several versions starts with: whether an agent
 *  compares them, and which. */
function CompareRow() {
  const { agents, data, repos } = useStore();
  const by = useCompareBy();
  // The models are asked of a project that is open, whichever it is.
  const repo = repos.find((r) => !hostOf(r.path) && data[r.path]?.notes)?.path ?? "";
  const { agent, model, effort } = by;
  const pick = (id: typeof agent) => {
    const { model, effort } = id ? comparing(id, { ...by, agent: "" }) : { model: "", effort: "" };
    setCompareBy({ agent: id, model, effort });
  };
  return (
    <Row
      icon={<ArrowLeftRight />}
      name="Compare versions"
      state={by.on ? "When all versions of a card are done" : "Only when you ask for it"}
      ok={null}
      action={<Switch checked={by.on} aria-label="Compare the versions of a card when all are done" onCheckedChange={(on) => setCompareBy({ on })} />}
    >
      <div className="card-by">
        <Pick icon={agent ? <AgentLogo id={agent} /> : <ArrowLeftRight />} label={agent ? agentName(agent) : "An agent that made none of them"} title="The agent that compares them">
          <Choice on={!agent} icon={<ArrowLeftRight />} label="An agent that made none of them" onPick={() => pick("")} />
          {(agents ?? []).map((a) => (
            <Choice
              key={a.id}
              on={agent === a.id}
              icon={<AgentLogo id={a.id} />}
              label={a.name}
              detail={!a.installed ? "not installed" : a.signed_in ? undefined : "not signed in"}
              onPick={() => pick(a.id)}
            />
          ))}
        </Pick>
        {agent && <SettingPicks repo={repo} settings={{ agent, model, effort, mode: "", modes: false, set: ({ model: m = model, effort: e = effort }) => setCompareBy({ model: m, effort: e }) }} />}
      </div>
      <p className="add-sub">For new cards with several versions. Each card can choose another, or none.</p>
    </Row>
  );
}

/** The opt-in usage log: off until turned on; the person shares it themselves. */
function UsageRow({ open }: { open: boolean }) {
  const [status, setStatus] = useState<UsageStatus | null>(null);
  useEffect(() => {
    if (open) void backend.usageStatus().then(setStatus, () => setStatus(null));
  }, [open]);
  if (!status) return null;
  const apply = (next: Promise<UsageStatus>) =>
    next
      .then((s) => {
        setStatus(s);
        usageEnabled(s.enabled);
      })
      .catch((error) => toast.error(message(error)));
  const days = status.days === 1 ? "1 day" : `${status.days} days`;
  return (
    <Row
      icon={<BarChart3 />}
      name="Usage log"
      state={status.enabled ? `On since ${status.since ?? "today"} · ${days} recorded` : "Off. Kept only on this Mac."}
      ok={null}
      action={
        <Switch
          checked={status.enabled}
          aria-label="Keep a usage log on this Mac"
          onCheckedChange={(on) => void apply(backend.usageSet(on, today()))}
        />
      }
    >
      <p className="add-sub">
        Counts per day which views you open and how many notes, questions and changes you send. It holds no project
        names, paths, code or text, and is never sent: for a CodeNib study, you share the file yourself.
      </p>
      {(status.enabled || status.days > 0) && (
        <div className="acct-actions">
          <Button variant="outline" size="sm" onClick={() => void backend.usageReveal().catch((e) => toast.error(message(e)))}>
            Show in Finder
          </Button>
          <Button variant="ghost" size="sm" onClick={() => void apply(backend.usageClear())}>
            Delete the log
          </Button>
        </div>
      )}
    </Row>
  );
}

export function AccountsDialog() {
  const { accountsOpen, setAccountsOpen, agents, refreshAccounts } = useStore();
  const [checking, setChecking] = useState(false);
  const recheck = async () => {
    setChecking(true);
    await refreshAccounts();
    setChecking(false);
  };
  // Signing in happens in Terminal or the browser; check again on opening.
  useEffect(() => {
    if (accountsOpen) void refreshAccounts();
  }, [accountsOpen, refreshAccounts]);

  return (
    <Dialog open={accountsOpen} onOpenChange={setAccountsOpen}>
      <DialogContent className="add-dialog accounts-dialog" onOpenAutoFocus={(e) => e.preventDefault()}>
        <DialogHeader>
          <DialogTitle className="acct-top">
            Accounts
            <Button
              variant="ghost"
              size="icon-xs"
              title="Check again"
              aria-label="Check again"
              onClick={() => void recheck()}
              disabled={checking}
            >
              <RotateCw className={checking ? "status-spin" : undefined} />
            </Button>
          </DialogTitle>
          <DialogDescription>Your own sign-ins. CodeNib never sees your agents' credentials.</DialogDescription>
        </DialogHeader>
        <div className="acct-rows">
          <GitHubRow />
          {(agents ?? []).map((agent) => (
            <AgentRow key={agent.id} agent={agent} />
          ))}
          {agents === null && <p className="add-sub">Checking your agents…</p>}
          <HostsSection />
          <CompareRow />
          <UsageRow open={accountsOpen} />
        </div>
      </DialogContent>
    </Dialog>
  );
}
