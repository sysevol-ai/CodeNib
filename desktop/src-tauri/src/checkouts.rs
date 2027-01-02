//! The window's view of repositories as repositories: every checkout of one
//! (worktrees, task worktrees, clones on SSH hosts), the hosts themselves, and
//! the Wiki service of a repository whose Wiki source is on a host.
//!
//! A Wiki source on a host runs `codenib wiki` there, detached from the SSH
//! session so it keeps working while this Mac sleeps. The app reads the
//! service's address and session key from its log over SSH and forwards a
//! local port to the service's API through one `ssh -N -L` per repository.
//! The window still only calls `api`, which neither knows nor cares.

use std::path::PathBuf;
use std::process::{Child, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::thread;
use std::time::{Duration, Instant, SystemTime};

use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Emitter, Manager};

use crate::placing;
use crate::workbench::{self, Exec, Host, Location};
use crate::{
    accounts, announce, find_repo, free_port, search_path, session_key, RepoConfig, State, Status,
};

/// How long a host's Wiki may take to answer its first time: indexing a
/// large repository from scratch.
const REMOTE_START: Duration = Duration::from_secs(45 * 60);

/// The API level of the CodeNib this app carries (`codenib/_api.py`). A
/// host whose `codenib --api-level` prints less, or nothing (CodeNib from
/// before the flag), lacks endpoints the window calls: the Hosts list says so
/// and offers to update it. Raise both together.
pub const CODENIB_API: u32 = 12;

/// A host the person added, as it is saved between launches.
#[derive(Clone, Serialize, Deserialize)]
pub struct HostConfig {
    pub alias: String,
    /// The command that runs CodeNib on the host, when not `codenib`.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub codenib: Option<String>,
}

pub fn exec() -> Exec {
    let home = std::env::var("HOME").unwrap_or_else(|_| "/tmp".to_owned());
    // Short on purpose: macOS limits socket paths to 104 bytes.
    Exec::new(search_path(), PathBuf::from(home).join(".codenib/ssh"))
}

fn hosts_file(app: &AppHandle) -> Option<PathBuf> {
    crate::config_dir(app).map(|folder| folder.join("hosts.json"))
}

pub fn load_hosts(app: &AppHandle) -> Vec<HostConfig> {
    hosts_file(app)
        .and_then(|file| std::fs::read(file).ok())
        .and_then(|bytes| serde_json::from_slice(&bytes).ok())
        .unwrap_or_default()
}

fn save_hosts(app: &AppHandle, hosts: &[HostConfig]) {
    if let Some(file) = hosts_file(app) {
        if let Some(folder) = file.parent() {
            let _ = std::fs::create_dir_all(folder);
        }
        if let Ok(bytes) = serde_json::to_vec_pretty(hosts) {
            let _ = std::fs::write(file, bytes);
        }
    }
}

fn codenib_program(app: &AppHandle, alias: &str) -> String {
    app.state::<State>()
        .hosts
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .iter()
        .find(|h| h.alias == alias)
        .and_then(|h| h.codenib.clone())
        .filter(|program| !program.trim().is_empty())
        .unwrap_or_else(|| "codenib".to_owned())
}

pub fn location(key: &str) -> Result<Location, String> {
    workbench::parse_key(key)
        .ok_or_else(|| format!("{key} is not a folder on this Mac or on a host"))
}

async fn blocking<T: Send + 'static>(
    work: impl FnOnce() -> Result<T, String> + Send + 'static,
) -> Result<T, String> {
    tauri::async_runtime::spawn_blocking(work)
        .await
        .map_err(|e| e.to_string())?
}

// ---- Checkouts ----------------------------------------------------------------

/// One checkout of a repository, as the sidebar lists it.
#[derive(Clone, Serialize)]
pub struct CheckoutView {
    pub key: String,
    /// "This Mac" or the host's alias.
    pub host: String,
    pub alias: Option<String>,
    pub path: String,
    pub branch: Option<String>,
    pub head: String,
    /// "source" (the Wiki is built here), "worktree", "task" or "clone".
    pub kind: &'static str,
    /// The task a task worktree belongs to.
    pub task: Option<String>,
    /// Files with uncommitted changes.
    pub dirty: usize,
    /// The clone this checkout is a worktree of.
    pub clone: String,
    /// Why this clone could not be read (its host is offline, say).
    pub error: Option<String>,
}

pub fn list(config: &RepoConfig) -> Vec<CheckoutView> {
    let exec = exec();
    let mut clones = vec![config.path.clone()];
    clones.extend(
        config
            .clones
            .iter()
            .filter(|c| !workbench::same_checkout(c, &config.path))
            .cloned(),
    );
    let mut views: Vec<CheckoutView> = Vec::new();
    let mut seen: Vec<String> = Vec::new();
    for clone in clones {
        let Some(at) = workbench::parse_key(&clone) else {
            continue;
        };
        match workbench::worktrees(&exec, &at) {
            Ok(trees) => {
                for (index, tree) in trees.iter().enumerate() {
                    if tree.bare || tree.prunable {
                        continue;
                    }
                    let listed = workbench::key(&at.host, &tree.path);
                    if seen.iter().any(|k| workbench::same_checkout(k, &listed)) {
                        continue;
                    }
                    seen.push(listed.clone());
                    // The Wiki source keeps the key it was saved under, which
                    // the window knows it by, though git may spell it resolved.
                    let source = workbench::same_checkout(&listed, &config.path);
                    let key = if source { config.path.clone() } else { listed };
                    let task = workbench::task_of(tree.branch.as_deref());
                    let kind = if source {
                        "source"
                    } else if task.is_some() {
                        "task"
                    } else if index == 0 {
                        "clone"
                    } else {
                        "worktree"
                    };
                    views.push(CheckoutView {
                        dirty: workbench::dirty_count(&exec, &at.host, &tree.path).unwrap_or(0),
                        key,
                        host: at.host.label(),
                        alias: at.host.alias().map(str::to_owned),
                        path: tree.path.clone(),
                        branch: tree.branch.clone(),
                        head: tree.head.chars().take(12).collect(),
                        kind,
                        task,
                        clone: clone.clone(),
                        error: None,
                    });
                }
            }
            Err(error) => views.push(CheckoutView {
                key: clone.clone(),
                host: at.host.label(),
                alias: at.host.alias().map(str::to_owned),
                path: at.path.clone(),
                branch: None,
                head: String::new(),
                kind: if clone == config.path {
                    "source"
                } else {
                    "clone"
                },
                task: None,
                dirty: 0,
                clone: clone.clone(),
                error: Some(match &at.host {
                    Host::Ssh(alias) => plain_ssh(alias, &error),
                    _ => error,
                }),
            }),
        }
    }
    // The Wiki source first, then by host, then the clone's own checkout,
    // worktrees, task worktrees.
    let rank = |v: &CheckoutView| match v.kind {
        "source" => 0,
        "clone" => 1,
        "worktree" => 2,
        _ => 3,
    };
    views.sort_by(|a, b| {
        (rank(a) != 0)
            .cmp(&(rank(b) != 0))
            .then_with(|| a.alias.cmp(&b.alias))
            .then_with(|| a.clone.cmp(&b.clone))
            .then_with(|| rank(a).cmp(&rank(b)))
            .then_with(|| a.branch.cmp(&b.branch))
    });
    views
}

/// Every checkout of the repository whose Wiki source is `repo`.
#[tauri::command]
pub async fn checkouts(app: AppHandle, repo: String) -> Result<Vec<CheckoutView>, String> {
    let config = find_repo(&app, &repo)?;
    blocking(move || Ok(list(&config))).await
}

/// How a checkout differs from the commit the Wiki was built from.
#[tauri::command]
pub async fn checkout_changes(
    checkout: String,
    base: String,
) -> Result<workbench::Changes, String> {
    let at = location(&checkout)?;
    blocking(move || workbench::changes(&exec(), &at.host, &at.path, &base)).await
}

/// Fetch a checkout's remote, so the Wiki's commit is known there.
#[tauri::command]
pub async fn fetch_checkout(checkout: String) -> Result<(), String> {
    let at = location(&checkout)?;
    blocking(move || {
        let mut exec = exec();
        exec.timeout = Duration::from_secs(180);
        exec.git(&at.host, &at.path, &["fetch", "--quiet", "--all"])
            .map(|_| ())
    })
    .await
}

/// A new worktree of the repository on a new or existing branch; its key.
#[tauri::command]
pub async fn add_worktree(
    app: AppHandle,
    repo: String,
    clone: Option<String>,
    branch: String,
    base: Option<String>,
) -> Result<String, String> {
    let config = find_repo(&app, &repo)?;
    let clone = clone.unwrap_or_else(|| config.path.clone());
    if clone != config.path && !config.clones.contains(&clone) {
        return Err(format!("{clone} is not a clone of this repository"));
    }
    let name = config.remote.clone().unwrap_or_else(|| {
        crate::repo_name(&location(&config.path).map(|l| l.path).unwrap_or_default())
    });
    let at = location(&clone)?;
    let key = blocking(move || {
        let exec = exec();
        let home = workbench::home(&exec, &at.host)?;
        let destination = workbench::worktree_destination(&home, &name, &branch);
        workbench::add_worktree(&exec, &at, &destination, &branch, base.as_deref())?;
        Ok(workbench::key(&at.host, &destination))
    })
    .await?;
    let _ = app.emit("codenib://checkouts", &repo);
    Ok(key)
}

/// Remove a worktree; its branch stays.
#[tauri::command]
pub async fn remove_worktree(
    app: AppHandle,
    repo: String,
    checkout: String,
    force: bool,
) -> Result<(), String> {
    let config = find_repo(&app, &repo)?;
    if workbench::same_checkout(&checkout, &config.path) {
        return Err("This is where the Wiki is built; choose another Wiki source first".to_owned());
    }
    let found = list(&config)
        .into_iter()
        .find(|c| workbench::same_checkout(&c.key, &checkout))
        .ok_or("That worktree is not part of this project")?;
    let clone = location(&found.clone)?;
    let path = found.path.clone();
    blocking(move || workbench::remove_worktree(&exec(), &clone, &path, force)).await?;
    let _ = app.emit("codenib://checkouts", &repo);
    Ok(())
}

/// Open a checkout in herdr, in Terminal: a herdr workspace rooted at it,
/// here or, through `herdr --remote`, on its host.
#[tauri::command]
pub fn open_in_herdr(checkout: String, label: String) -> Result<(), String> {
    let at = location(&checkout)?;
    let label: String = label.chars().filter(|c| !c.is_control()).take(80).collect();
    accounts::run_in_terminal(&format!(
        "export PATH={}; {}",
        workbench::quote(&search_path()),
        workbench::herdr_line(&at.host, &at.path, &label)
    ))
}

/// Open Terminal in a checkout: here, or on its host over SSH.
#[tauri::command]
pub fn open_terminal(checkout: String) -> Result<(), String> {
    let at = location(&checkout)?;
    match &at.host {
        Host::Local => std::process::Command::new("open")
            .args(["-a", "Terminal", &at.path])
            .spawn()
            .map(|_| ())
            .map_err(|error| error.to_string()),
        Host::Ssh(alias) => accounts::run_in_terminal(&format!(
            "ssh -t {} {}",
            workbench::quote(alias),
            workbench::quote(&format!(
                "cd {} && exec \"$SHELL\" -l",
                workbench::quote(&at.path)
            ))
        )),
    }
}

// ---- Hosts --------------------------------------------------------------------

#[derive(Clone, Serialize)]
pub struct HostAgent {
    pub id: &'static str,
    pub installed: bool,
    pub signed_in: bool,
    pub detail: Option<String>,
    /// Why its sign-in could not be read (a version too old to report it),
    /// said instead of "Not signed in".
    pub problem: Option<String>,
    /// What `--version` printed.
    pub version: Option<String>,
}

#[derive(Clone, Serialize)]
pub struct HostView {
    pub alias: String,
    /// Added to CodeNib (else only named in ~/.ssh/config).
    pub added: bool,
    pub codenib_command: Option<String>,
    /// Set once probed.
    pub probed: bool,
    pub reachable: bool,
    pub error: Option<String>,
    /// What `codenib --version` printed there.
    pub version: Option<String>,
    /// What `codenib --api-level` printed there; none before the flag.
    pub api: Option<u32>,
    /// CodeNib is installed there but older than this app's
    /// ([`CODENIB_API`]): files, outlines and history fail with "Not Found".
    pub outdated: bool,
    pub git: bool,
    pub agents: Vec<HostAgent>,
    /// herdr is installed there, so a checkout can open in it.
    pub herdr: bool,
}

impl HostView {
    fn new(alias: &str, config: Option<&HostConfig>) -> Self {
        HostView {
            alias: alias.to_owned(),
            added: config.is_some(),
            codenib_command: config.and_then(|c| c.codenib.clone()),
            probed: false,
            reachable: false,
            error: None,
            version: None,
            api: None,
            outdated: false,
            git: false,
            agents: Vec::new(),
            herdr: false,
        }
    }
}

/// The hosts added to CodeNib, then the others `~/.ssh/config` names.
#[tauri::command]
pub fn hosts(app: AppHandle) -> Vec<HostView> {
    let saved = app
        .state::<State>()
        .hosts
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .clone();
    let mut views: Vec<HostView> = saved
        .iter()
        .map(|h| HostView::new(&h.alias, Some(h)))
        .collect();
    if let Ok(home) = std::env::var("HOME") {
        for alias in workbench::ssh_hosts(std::path::Path::new(&home)) {
            if !views.iter().any(|v| v.alias == alias) {
                views.push(HostView::new(&alias, None));
            }
        }
    }
    views
}

/// Split the probe's output into its marked sections.
fn section<'a>(text: &'a str, name: &str) -> Option<&'a str> {
    let start = format!("#cn:{name}\n");
    let at = text.find(&start)? + start.len();
    let rest = &text[at..];
    Some(rest.find("#cn:").map_or(rest, |end| &rest[..end]))
}

pub fn read_probe(
    alias: &str,
    config: Option<&HostConfig>,
    ok: bool,
    out: &str,
    err: &str,
) -> HostView {
    let mut view = HostView::new(alias, config);
    view.probed = true;
    view.reachable = out.contains("#cn:hello");
    if !view.reachable {
        view.error = err
            .lines()
            .map(str::trim)
            .find(|l| !l.is_empty())
            .map(|l| plain_ssh(alias, l))
            .or_else(|| (!ok).then(|| "The host did not answer".to_owned()));
        return view;
    }
    view.git = section(out, "git").is_some_and(|s| !s.trim().is_empty());
    view.herdr = section(out, "herdr").is_some_and(|s| !s.trim().is_empty());
    view.version = section(out, "codenib")
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(|s| s.lines().last().unwrap_or(s).trim().to_owned());
    view.api = section(out, "codenib-api").and_then(|s| s.trim().parse().ok());
    view.outdated = view.version.is_some() && view.api.unwrap_or(0) < CODENIB_API;
    let claude = section(out, "claude");
    let claude_version = section(out, "claude-version")
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(|s| s.lines().next().unwrap_or(s).trim().to_owned());
    let (signed_in, detail) = claude.map(accounts::claude_detail).unwrap_or((false, None));
    // Before `auth status --json` existed, the option is refused: the sign-in
    // cannot be read, which is not the same as signed out.
    let problem = claude
        .filter(|text| !signed_in && text.contains("unknown option"))
        .map(|_| {
            format!(
                "{} is too old to report its sign-in; update it",
                claude_version.as_deref().unwrap_or("This version")
            )
        });
    view.agents.push(HostAgent {
        id: "claude-code",
        installed: claude.is_some(),
        signed_in,
        detail,
        problem,
        version: claude_version,
    });
    let codex = section(out, "codex");
    let codex_ok = section(out, "codex-ok").is_some();
    let (signed_in, detail) = codex
        .map(|text| accounts::codex_detail(codex_ok, text, text))
        .unwrap_or((false, None));
    view.agents.push(HostAgent {
        id: "codex",
        installed: codex.is_some(),
        signed_in,
        detail,
        problem: None,
        version: None,
    });
    let agy = section(out, "agy");
    let agy_ok = section(out, "agy-ok").is_some();
    let (signed_in, detail) = agy
        .map(|text| accounts::antigravity_detail(agy_ok, text))
        .unwrap_or((false, None));
    view.agents.push(HostAgent {
        id: "antigravity",
        installed: agy.is_some(),
        signed_in,
        detail,
        problem: None,
        version: None,
    });
    view
}

fn probe_script(program: &str) -> String {
    format!(
        "echo '#cn:hello'; \
echo '#cn:git'; command -v git; \
echo '#cn:herdr'; command -v herdr; \
if command -v {p} >/dev/null 2>&1; then echo '#cn:codenib'; {p} --version 2>/dev/null; echo '#cn:codenib-api'; {p} --api-level 2>/dev/null; fi; \
if command -v claude >/dev/null 2>&1; then echo '#cn:claude'; claude auth status --json 2>&1 </dev/null; echo '#cn:claude-version'; claude --version 2>/dev/null </dev/null; fi; \
if command -v codex >/dev/null 2>&1; then echo '#cn:codex'; if codex login status 2>&1; then echo '#cn:codex-ok'; fi; fi; \
if command -v agy >/dev/null 2>&1; then echo '#cn:agy'; if agy login --status 2>&1 </dev/null; then echo '#cn:agy-ok'; fi; fi; \
echo '#cn:end'",
        p = program
    )
}

/// The folders on a host that complete what was typed in a folder field.
#[tauri::command]
pub async fn host_folders(alias: String, typed: String) -> Result<workbench::Folders, String> {
    if !workbench::valid_alias(&alias) {
        return Err(format!("{alias} is not a host name"));
    }
    if typed.len() > 4096 || typed.contains(['\0', '\n', '\r']) {
        return Err("That is not a folder path.".to_owned());
    }
    blocking(move || workbench::host_folders(&exec(), &alias, &typed)).await
}

/// Connect to a host and see what it has: git, CodeNib, the agents.
#[tauri::command]
pub async fn probe_host(app: AppHandle, alias: String) -> Result<HostView, String> {
    if !workbench::valid_alias(&alias) {
        return Err(format!("{alias} is not a host name"));
    }
    let config = app
        .state::<State>()
        .hosts
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .iter()
        .find(|h| h.alias == alias)
        .cloned();
    let program = codenib_program(&app, &alias);
    blocking(move || {
        let exec = exec();
        let ran = workbench::finish(
            exec.remote_script(&alias, &probe_script(&program)),
            Duration::from_secs(40),
        )?;
        Ok(read_probe(
            &alias,
            config.as_ref(),
            ran.ok,
            &ran.out,
            &ran.err,
        ))
    })
    .await
}

#[tauri::command]
pub fn add_host(
    app: AppHandle,
    alias: String,
    codenib: Option<String>,
) -> Result<Vec<HostView>, String> {
    if !workbench::valid_alias(&alias) {
        return Err(format!("{alias} is not a host name"));
    }
    {
        let state = app.state::<State>();
        let mut hosts = state.hosts.lock().map_err(|_| "app state is unavailable")?;
        hosts.retain(|h| h.alias != alias);
        hosts.push(HostConfig {
            alias,
            codenib: codenib.filter(|c| !c.trim().is_empty()),
        });
        save_hosts(&app, &hosts);
    }
    Ok(hosts(app))
}

#[tauri::command]
pub fn remove_host(app: AppHandle, alias: String) -> Result<Vec<HostView>, String> {
    let used = app
        .state::<State>()
        .repos
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .iter()
        .any(|r| {
            std::iter::once(&r.path).chain(r.clones.iter()).any(|k| {
                workbench::parse_key(k).is_some_and(|l| l.host.alias() == Some(alias.as_str()))
            })
        });
    if used {
        return Err(format!(
            "Projects on {alias} are still in CodeNib; remove them first"
        ));
    }
    {
        let state = app.state::<State>();
        let mut hosts = state.hosts.lock().map_err(|_| "app state is unavailable")?;
        hosts.retain(|h| h.alias != alias);
        save_hosts(&app, &hosts);
    }
    Ok(hosts(app))
}

/// Open Terminal on the command that installs CodeNib on a host.
#[tauri::command]
pub fn install_on_host(alias: String) -> Result<(), String> {
    if !workbench::valid_alias(&alias) {
        return Err(format!("{alias} is not a host name"));
    }
    // With the graph extra, as this app bundles it: a repository added with
    // A project starts `codenib wiki --preset graph`, which needs igraph.
    let install =
        "if command -v uv >/dev/null 2>&1; then uv tool install --upgrade 'codenib[graph]'; \
elif command -v pipx >/dev/null 2>&1; then pipx install --force 'codenib[graph]'; \
else python3 -m pip install --user --upgrade 'codenib[graph]'; fi";
    accounts::run_in_terminal(&format!(
        "ssh -t {} {}",
        workbench::quote(&alias),
        workbench::quote(install)
    ))
}

/// The command that installs CodeNib for the person on a host: uv, else
/// pipx, else pip for the user, with the graph extra the app's presets need.
/// Refuses a Python older than 3.11 in plain words.
const INSTALL_SCRIPT: &str = "set -e; \
if command -v uv >/dev/null 2>&1; then uv tool install --upgrade 'codenib[graph]'; \
elif command -v pipx >/dev/null 2>&1; then pipx install --force 'codenib[graph]'; \
else \
  python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null \
    || { echo 'CodeNib needs Python 3.11 or newer, or uv, on this host' >&2; exit 3; }; \
  python3 -m pip install --user --upgrade 'codenib[graph]'; \
fi; \
echo '#cn:installed'; codenib --version";

#[derive(Clone, Serialize)]
pub struct HostInstall {
    pub ok: bool,
    /// The last lines the install printed, for a failure.
    pub log: String,
    /// It installed the CodeNib this app carries (else the one on PyPI).
    pub from_app: bool,
}

/// The source package of the CodeNib this app carries, which
/// `bundle-python.sh` puts beside the bundled Python. None in a development
/// run, which installs from PyPI instead.
fn app_source(app: &AppHandle) -> Option<PathBuf> {
    let dir = app
        .path()
        .resource_dir()
        .ok()?
        .join("python/codenib-source");
    std::fs::read_dir(dir)
        .ok()?
        .flatten()
        .map(|e| e.path())
        .find(|p| {
            p.file_name()
                .and_then(|n| n.to_str())
                .is_some_and(|n| n.starts_with("codenib-") && n.ends_with(".tar.gz"))
        })
}

/// Where a source package lands on a host: a folder named by its contents,
/// so a later build never reuses an earlier one's file, and the package's own
/// name, which installers read the version from.
fn source_on_host(name: &str, bytes: &[u8]) -> String {
    use std::hash::{Hash, Hasher};
    let mut hasher = std::collections::hash_map::DefaultHasher::new();
    bytes.hash(&mut hasher);
    format!(".codenib/install/{:016x}/{name}", hasher.finish())
}

/// Receive a file on stdin at `$HOME/<at>`, whole or not at all.
fn receive_script(at: &str) -> String {
    let at = workbench::quote(at);
    format!(
        "set -e; f=\"$HOME\"/{at}; mkdir -p \"$(dirname \"$f\")\"; \
cat > \"$f.part\"; mv \"$f.part\" \"$f\"; echo '#cn:received'"
    )
}

/// Install the source package at `$HOME/<at>` for `program`, the command
/// that runs CodeNib on the host. For plain `codenib` that is uv, pipx or
/// pip, as `INSTALL_SCRIPT` installs PyPI's; a command the person set (a
/// virtual environment's `bin/codenib`) is updated with the Python beside it.
/// The package's version may equal the installed one's, so each installer is
/// told to install it again. Ends with what `program` now reports, which the
/// caller checks: an update that left `program` behind is no update.
fn install_source_script(at: &str, program: &str) -> String {
    let at = workbench::quote(at);
    let install = if program == "codenib" {
        "if command -v uv >/dev/null 2>&1; then uv tool install --force --reinstall-package codenib --python '>=3.11' \"$spec\"; \
elif command -v pipx >/dev/null 2>&1; then pipx install --force \"$spec\"; \
else \
  python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null \
    || { echo 'CodeNib needs Python 3.11 or newer, or uv, on this host' >&2; exit 3; }; \
  python3 -m pip install --user --force-reinstall --no-deps \"$f\"; \
  python3 -m pip install --user \"$spec\"; \
fi; "
            .to_owned()
    } else {
        format!(
            "p=\"$(command -v {program})\" || {{ echo 'CodeNib is set to run as {program}, which is not there' >&2; exit 5; }}; \
py=\"$(dirname \"$p\")/python\"; \
[ -x \"$py\" ] || {{ echo 'CodeNib is set to run as {program}; update it there, or clear that command to use codenib' >&2; exit 5; }}; \
\"$py\" -m pip install --force-reinstall --no-deps \"$f\"; \
\"$py\" -m pip install \"$spec\"; "
        )
    };
    format!(
        "set -e; f=\"$HOME\"/{at}; spec=\"codenib[graph] @ file://$f\"; {install}\
echo '#cn:installed'; {program} --version; echo '#cn:codenib-api'; {program} --api-level"
    )
}

/// The install worked and left `program` at this app's API level.
fn installed(ran: &workbench::Ran) -> bool {
    ran.ok
        && ran.out.contains("#cn:installed")
        && section(&ran.out, "codenib-api")
            .and_then(|s| s.trim().parse::<u32>().ok())
            .is_some_and(|api| api >= CODENIB_API)
}

fn last_lines(ran: &workbench::Ran) -> String {
    let all = format!("{}\n{}", ran.out, ran.err);
    let lines: Vec<&str> = all.lines().filter(|l| !l.trim().is_empty()).collect();
    lines[lines.len().saturating_sub(12)..].join("\n")
}

/// Install or update CodeNib on a host in the background, as an editor
/// installs its server: no Terminal, a few minutes at most. The app sends the
/// CodeNib it carries, so the host serves every endpoint this window calls
/// (PyPI can be behind it); a development run installs from PyPI.
#[tauri::command]
pub async fn install_codenib_on_host(app: AppHandle, alias: String) -> Result<HostInstall, String> {
    if !workbench::valid_alias(&alias) {
        return Err(format!("{alias} is not a host name"));
    }
    let source = app_source(&app);
    let program = codenib_program(&app, &alias);
    blocking(move || install_codenib(&exec(), &alias, &program, source.as_deref())).await
}

/// Send `source` (else install from PyPI) and install it on `alias`.
pub fn install_codenib(
    exec: &Exec,
    alias: &str,
    program: &str,
    source: Option<&std::path::Path>,
) -> Result<HostInstall, String> {
    let Some(source) = source else {
        let ran = workbench::finish(
            exec.remote_script(alias, INSTALL_SCRIPT),
            Duration::from_secs(900),
        )?;
        return Ok(HostInstall {
            ok: ran.ok && ran.out.contains("#cn:installed"),
            log: last_lines(&ran),
            from_app: false,
        });
    };
    let bytes =
        std::fs::read(source).map_err(|e| format!("could not read {}: {e}", source.display()))?;
    let name = source
        .file_name()
        .and_then(|n| n.to_str())
        .unwrap_or("codenib.tar.gz");
    let at = source_on_host(name, &bytes);
    let file = std::fs::File::open(source)
        .map_err(|e| format!("could not read {}: {e}", source.display()))?;
    let sent = workbench::finish_with_input(
        exec.remote_script(alias, &receive_script(&at)),
        Duration::from_secs(300),
        Stdio::from(file),
    )?;
    if !(sent.ok && sent.out.contains("#cn:received")) {
        return Ok(HostInstall {
            ok: false,
            log: format!(
                "CodeNib could not be sent to {alias}\n{}",
                last_lines(&sent)
            ),
            from_app: true,
        });
    }
    let ran = workbench::finish(
        exec.remote_script(alias, &install_source_script(&at, program)),
        Duration::from_secs(900),
    )?;
    Ok(HostInstall {
        ok: installed(&ran),
        log: last_lines(&ran),
        from_app: true,
    })
}

#[derive(Clone, Serialize)]
pub struct HostFolder {
    /// The folder listed, absolute.
    pub dir: String,
    /// Its subfolders: (name, is a git checkout).
    pub entries: Vec<(String, bool)>,
}

/// The subfolders of a folder on a host, to complete a path as it is typed.
/// An empty `dir` lists the home folder; `~` is expanded there.
#[tauri::command]
pub async fn list_host_folders(alias: String, dir: String) -> Result<HostFolder, String> {
    if !workbench::valid_alias(&alias) {
        return Err(format!("{alias} is not a host name"));
    }
    if dir.contains('\n') || dir.contains('\0') {
        return Err("not a folder name".to_owned());
    }
    blocking(move || {
        let ran = workbench::finish(
            exec().remote_script(&alias, &list_folders_script(&dir)),
            Duration::from_secs(20),
        )?;
        read_folders(&ran.out).ok_or_else(|| format!("{dir} is not a folder on {alias}"))
    })
    .await
}

fn list_folders_script(dir: &str) -> String {
    let target = match dir.strip_prefix('~') {
        _ if dir.is_empty() || dir == "~" => "\"$HOME\"".to_owned(),
        Some(rest) => format!("\"$HOME\"{}", workbench::quote(rest)),
        None => workbench::quote(dir),
    };
    format!(
        "cd -- {target} 2>/dev/null || exit 4; echo \"#cn:dir $(pwd)\"; \
for f in * .[!.]*; do [ -d \"$f\" ] || continue; \
if [ -e \"$f/.git\" ]; then echo \"g $f\"; else echo \"d $f\"; fi; done | head -n 400"
    )
}

pub fn read_folders(out: &str) -> Option<HostFolder> {
    let mut lines = out.lines();
    let dir = lines.find_map(|l| l.strip_prefix("#cn:dir "))?.to_owned();
    let entries = lines
        .filter_map(|l| {
            let (kind, name) = l.split_once(' ')?;
            (kind == "g" || kind == "d").then(|| (name.to_owned(), kind == "g"))
        })
        .collect();
    Some(HostFolder { dir, entries })
}

/// Open Terminal on a host to sign an agent in or update it: a fixed set of
/// commands, never one the page names.
#[tauri::command]
pub fn agent_on_host(alias: String, agent: String, action: String) -> Result<(), String> {
    if !workbench::valid_alias(&alias) {
        return Err(format!("{alias} is not a host name"));
    }
    let line = match (agent.as_str(), action.as_str()) {
        // Claude Code signs in from its own prompt: /login prints a link.
        ("claude-code", "sign-in") => "echo 'Type /login, then follow the link.'; claude",
        ("claude-code", "update") => "claude update",
        ("codex", "sign-in") => "codex login --device-auth || codex login",
        ("codex", "update") => "npm install -g @openai/codex@latest",
        ("antigravity", "sign-in") => "agy login --no-browser",
        ("antigravity", "update") => "agy update",
        _ => return Err(format!("nothing to do for {agent} {action}")),
    };
    accounts::run_in_terminal(&format!(
        "ssh -t {} {}",
        workbench::quote(&alias),
        workbench::quote(&format!("{}{line}", workbench::USER_PATH))
    ))
}

// ---- Putting a project on a machine -----------------------------------------------

#[derive(Clone, Serialize)]
struct PlaceProgress {
    run: String,
    #[serde(flatten)]
    progress: placing::Progress,
}

/// How putting a project on a machine ended. With neither a project nor a
/// refusal, the person stopped it.
#[derive(Serialize)]
pub struct PlacedView {
    /// The project as it is open there now.
    project: Option<crate::RepoView>,
    /// Why the machine could not get it by itself: "access" or "network".
    refused: Option<&'static str>,
    /// This Mac has a copy that it can send instead.
    copy: bool,
}

/// One time a project is put on a machine, for the window to stop by its name.
pub struct Placing {
    name: String,
    target: String,
    stop: Arc<AtomicBool>,
}

/// Keeps it in the list while it goes on.
struct Run {
    app: AppHandle,
    stop: Arc<AtomicBool>,
}

impl Run {
    /// Start one for `target`; the flag stops it.
    fn start(
        app: &AppHandle,
        name: &str,
        target: String,
    ) -> Result<(Self, Arc<AtomicBool>), String> {
        let state = app.state::<State>();
        let mut runs = state
            .placing
            .lock()
            .map_err(|_| "app state is unavailable")?;
        // One that was stopped may still clear up there. It puts nothing in
        // the folder any more, so it is not in the way.
        let busy = |run: &Placing| run.target == target && !run.stop.load(Ordering::Relaxed);
        if runs.iter().any(busy) {
            return Err("It is on its way there already".to_owned());
        }
        let stop = Arc::new(AtomicBool::new(false));
        runs.push(Placing {
            name: name.to_owned(),
            target,
            stop: stop.clone(),
        });
        let run = Run {
            app: app.clone(),
            stop: stop.clone(),
        };
        Ok((run, stop))
    }
}

impl Drop for Run {
    fn drop(&mut self) {
        if let Ok(mut runs) = self.app.state::<State>().placing.lock() {
            runs.retain(|run| !Arc::ptr_eq(&run.stop, &self.stop));
        }
    }
}

/// The projects saved here that are this one, whichever checkout they are.
fn same_project(app: &AppHandle, id: &str) -> Vec<RepoConfig> {
    app.state::<State>()
        .repos
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .iter()
        .filter(|repo| repo.id.as_deref() == Some(id))
        .cloned()
        .collect()
}

/// Put a project on a machine that does not have it, and open it there. The
/// machine clones it into `folder` with its own access or, with `copy`, gets
/// the copy that is on this Mac. A folder that holds the project already is
/// used as it is. No `alias` means this Mac. `fresh` asks for a new, empty
/// project in place of one that is somewhere.
#[tauri::command]
#[allow(clippy::too_many_arguments)]
pub async fn place_project(
    app: AppHandle,
    run: String,
    alias: Option<String>,
    folder: String,
    repo: Option<String>,
    slug: Option<String>,
    copy: bool,
    fresh: bool,
) -> Result<PlacedView, String> {
    let host = match alias {
        Some(alias) if !workbench::valid_alias(&alias) => {
            return Err(format!("{alias} is not a host name"))
        }
        Some(alias) => Host::Ssh(alias),
        None => Host::Local,
    };
    let known = repo.map(|path| find_repo(&app, &path)).transpose()?;
    let slug = slug
        .map(|input| {
            crate::github::parse_slug(&input)
                .ok_or("Enter a GitHub repository as owner/repo or its github.com address")
        })
        .transpose()?;
    let (id, from) = match (&known, slug) {
        (Some(known), _) => {
            let at = location(&known.path)?;
            let id = match known.id.clone() {
                Some(id) => id,
                None => {
                    let at = at.clone();
                    blocking(move || Ok(workbench::identity(&exec(), &at))).await?
                }
            };
            (id, Some(at))
        }
        (None, Some(slug)) => (format!("github.com/{}", slug.to_ascii_lowercase()), None),
        // It is no other project: a folder that holds one is not taken for it.
        (None, None) if fresh => (String::new(), None),
        (None, None) => return Err("There is no project to put there".to_owned()),
    };
    if id.starts_with("path:") {
        return Err(format!(
            "It has no commit yet, so there is nothing to put on {}. Commit something first",
            host.label()
        ));
    }
    // Only a host can be sent a copy, and only the one this Mac has.
    let here = (host != Host::Local)
        .then(|| {
            known
                .clone()
                .into_iter()
                .chain(same_project(&app, &id))
                .flat_map(|repo| std::iter::once(repo.path).chain(repo.clones))
                .find(|key| std::path::Path::new(key).join(".git").exists())
        })
        .flatten();
    let has_copy = here.is_some();
    let (guard, stop) = Run::start(&app, &run, format!("{}:{}", host.label(), folder.trim()))?;
    let token = (host == Host::Local && id.starts_with("github.com/"))
        .then(|| app.state::<State>().github.token(&search_path()))
        .flatten()
        .map(|(token, _)| token);
    let events = app.clone();
    let (wanted, project) = (host.clone(), id.clone());
    let placed = blocking(move || {
        let exec = exec();
        let folder = match placing::look(&exec, &wanted, &folder, &project)? {
            placing::Spot::Taken(path) => return Ok(placing::Placed::There(path)),
            placing::Spot::Free(folder) => folder,
        };
        let mut progress = |progress| {
            let run = run.clone();
            let _ = events.emit("codenib://placing", PlaceProgress { run, progress });
        };
        if project.is_empty() {
            return placing::begin(&exec, &wanted, &folder, &stop, &mut progress);
        }
        let origin = from.and_then(|at| workbench::origin(&exec, &at));
        let urls = placing::sources(&project, origin.as_deref());
        if copy || urls.is_empty() {
            let here = here.ok_or("This Mac has no copy of it to send")?;
            return placing::copy(&exec, &here, &wanted, &folder, &stop, &mut progress);
        }
        let env = token.map(|t| crate::github::sign_in(&t).to_vec());
        let env = env.unwrap_or_default();
        placing::clone(&exec, &wanted, &urls, &folder, &env, &stop, &mut progress)
    })
    .await
    .map_err(|error| match &host {
        Host::Ssh(alias) => plain_ssh(alias, &error),
        Host::Local => error,
    })?;
    drop(guard);
    let ended = |project, refused| PlacedView {
        project,
        refused,
        copy: has_copy,
    };
    let path = match placed {
        placing::Placed::There(path) => path,
        placing::Placed::NoAccess => return Ok(ended(None, Some("access"))),
        placing::Placed::NoNetwork => return Ok(ended(None, Some("network"))),
        placing::Placed::Stopped => return Ok(ended(None, None)),
    };
    // By the name it is saved under, where it is open or known already.
    let made = workbench::key(&host, &path);
    let key = same_project(&app, &id)
        .into_iter()
        .flat_map(|repo| std::iter::once(repo.path).chain(repo.clones))
        .find(|key| workbench::same_checkout(key, &made))
        .unwrap_or(made);
    remember_host(&app, &host);
    let main = known.or_else(|| same_project(&app, &id).into_iter().next());
    let project = match main {
        Some(main) => {
            remember_clone(&app, &main.path, &key);
            let _ = app.emit("codenib://checkouts", &main.path);
            crate::open_clone(app, main.path, key).await?
        }
        None => crate::add_repository(app, key, None).await?.project,
    };
    Ok(ended(Some(project), None))
}

/// Stop putting a project on a machine. What was made there is removed.
#[tauri::command]
pub fn stop_placing(app: AppHandle, run: String) {
    if let Ok(runs) = app.state::<State>().placing.lock() {
        for one in runs.iter().filter(|one| one.name == run) {
            one.stop.store(true, Ordering::Relaxed);
        }
    }
}

/// A host that has a project of the person's is one they use.
fn remember_host(app: &AppHandle, host: &Host) {
    let Some(alias) = host.alias() else { return };
    let state = app.state::<State>();
    let mut hosts = state.hosts.lock().unwrap_or_else(|e| e.into_inner());
    if hosts.iter().any(|h| h.alias == alias) {
        return;
    }
    hosts.push(HostConfig {
        alias: alias.to_owned(),
        codenib: None,
    });
    save_hosts(app, &hosts);
}

fn remember_clone(app: &AppHandle, project: &str, key: &str) {
    let state = app.state::<State>();
    let mut repos = state.repos.lock().unwrap_or_else(|e| e.into_inner());
    let Some(saved) = repos.iter_mut().find(|repo| repo.path == project) else {
        return;
    };
    if workbench::same_checkout(&saved.path, key) || saved.clones.iter().any(|clone| clone == key) {
        return;
    }
    saved.clones.push(key.to_owned());
    crate::save_repos(app, &repos);
}

// ---- A Wiki whose source is on a host --------------------------------------------

/// SSH's own failure line, said in plain words for the person: which host,
/// what went wrong, and what to try. Lines it does not know pass through.
pub fn plain_ssh(alias: &str, error: &str) -> String {
    let low = error.to_lowercase();
    let check = format!("Check that `ssh {alias}` works in Terminal.");
    let said = if low.contains("connection closed by")
        || low.contains("kex_exchange_identification")
        || low.contains("connection reset")
        || low.contains("broken pipe")
    {
        format!("{alias} is unreachable: the connection was closed before signing in (a jump host or firewall refusing it, or the network dropping).")
    } else if low.contains("connection refused") {
        format!("{alias} is unreachable: it (or its jump host) refused the connection.")
    } else if low.contains("could not resolve hostname")
        || low.contains("name or service not known")
    {
        format!(
            "{alias} is unreachable: its host name could not be found (offline, or off the VPN?)."
        )
    } else if low.contains("timed out")
        || low.contains("no route to host")
        || low.contains("network is unreachable")
    {
        format!("{alias} is unreachable: it did not answer in time.")
    } else if low.contains("permission denied") {
        format!("{alias} refused the sign-in: its SSH key was not accepted.")
    } else if low.contains("host key verification failed")
        || low.contains("remote host identification has changed")
    {
        format!("{alias}'s host key does not match the one this Mac knows.")
    } else {
        return error.to_owned();
    };
    format!("{said} {check}")
}

fn set_failed(app: &AppHandle, key: &str, error: String) {
    let error = match workbench::parse_key(key).map(|at| at.host) {
        Some(Host::Ssh(alias)) => plain_ssh(&alias, &error),
        _ => error,
    };
    {
        let state = app.state::<State>();
        let mut backends = state.backends.lock().unwrap_or_else(|e| e.into_inner());
        if let Some(backend) = backends.get_mut(key) {
            backend.status = Status::Failed;
            backend.error = error;
            if let Some(mut tunnel) = backend.tunnel.take() {
                let _ = tunnel.kill();
                let _ = tunnel.wait();
            }
        }
    }
    announce(app, key);
}

/// The service is still the one this start began, not one stopped since.
fn current(app: &AppHandle, key: &str, generation: u64) -> bool {
    app.state::<State>()
        .backends
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .get(key)
        .is_some_and(|b| b.generation == generation && b.status == Status::Starting)
}

/// Start (or find running) the Wiki on the host, then forward a local port
/// to its API. Runs on its own thread; the status events tell the window.
pub fn start_remote(app: &AppHandle, config: &RepoConfig, generation: u64) {
    let app = app.clone();
    let config = config.clone();
    thread::spawn(move || {
        let key = config.path.clone();
        let Some(at) = workbench::parse_key(&key) else {
            return;
        };
        let Host::Ssh(alias) = at.host.clone() else {
            return;
        };
        let exec = exec();
        let mut extra = vec!["--preset".to_owned(), "graph".to_owned()];
        if let Some(writer) = config.writer() {
            extra.extend(["--writer".to_owned(), writer.to_owned()]);
        }
        let program = codenib_program(&app, &alias);
        let started = workbench::finish(
            exec.remote_script(&alias, &workbench::start_script(&program, &at.path, &extra)),
            Duration::from_secs(60),
        );
        match started {
            Ok(ran) if ran.ok => {}
            Ok(ran) => {
                let why = ran
                    .err
                    .lines()
                    .find(|l| !l.trim().is_empty())
                    .unwrap_or("")
                    .trim()
                    .to_owned();
                return set_failed(
                    &app,
                    &key,
                    if why.is_empty() {
                        format!("CodeNib did not start on {alias} (exit {})", ran.out.trim())
                    } else {
                        format!("CodeNib did not start on {alias}: {why}")
                    },
                );
            }
            Err(error) => {
                return set_failed(&app, &key, format!("{alias} did not answer: {error}"))
            }
        }
        let deadline = Instant::now() + REMOTE_START;
        let mut last_line = String::new();
        let (ready, api_port) = loop {
            if !current(&app, &key, generation) {
                return;
            }
            if Instant::now() > deadline {
                return set_failed(
                    &app,
                    &key,
                    format!("CodeNib on {alias} took too long to open this project"),
                );
            }
            let status = workbench::finish(
                exec.remote_script(&alias, &workbench::status_script(&at.path)),
                Duration::from_secs(30),
            )
            .map(|ran| workbench::parse_status(&ran.out, crate::READY));
            match status {
                Ok(service) => {
                    if let (Some(ready), Some(port)) = (service.ready.clone(), service.api_port) {
                        if service.running {
                            break (ready, port);
                        }
                    }
                    if let Some(line) = service.tail.last() {
                        if *line != last_line {
                            last_line = line.clone();
                            crate::progress(&app, &key, line);
                        }
                    }
                    if !service.running {
                        let tail: Vec<String> =
                            service.tail.iter().rev().take(4).rev().cloned().collect();
                        return set_failed(
                            &app,
                            &key,
                            format!("CodeNib stopped on {alias}: {}", tail.join(" · ")),
                        );
                    }
                }
                Err(error) => crate::progress(&app, &key, &format!("Waiting for {alias}: {error}")),
            }
            thread::sleep(Duration::from_millis(1500));
        };
        let Some(session) = session_key(&ready).map(str::to_owned) else {
            return set_failed(
                &app,
                &key,
                format!("CodeNib on {alias} gave no session key"),
            );
        };
        let local = match free_port() {
            Ok(port) => port,
            Err(error) => return set_failed(&app, &key, error),
        };
        let child = match open_tunnel(&exec, &alias, local, api_port) {
            Ok(child) => child,
            Err(error) => {
                return set_failed(&app, &key, format!("could not reach {alias}: {error}"))
            }
        };
        {
            let state = app.state::<State>();
            let mut backends = state.backends.lock().unwrap_or_else(|e| e.into_inner());
            match backends.get_mut(&key) {
                Some(backend)
                    if backend.generation == generation && backend.status == Status::Starting =>
                {
                    backend.api_port = local;
                    backend.session = session;
                    backend.tunnel = Some(child);
                    backend.error.clear();
                    backend.status = Status::Ready;
                }
                _ => {
                    let mut child = child;
                    let _ = child.kill();
                    let _ = child.wait();
                    return;
                }
            }
        }
        announce(&app, &key);
        watch_tunnel(app, key, alias, generation, api_port);
    });
}

/// How long a dropped connection is tried again before the window says so and
/// leaves it to the person. The service keeps running on its host meanwhile.
const RECONNECT_FOR: Duration = Duration::from_secs(30 * 60);

/// The wait before the next try: soon at first, then every half minute.
fn next_try(tries: u32) -> Duration {
    Duration::from_secs(1 << tries.min(5)).min(Duration::from_secs(30))
}

/// Act on this service, if it is still the one this start opened.
fn with_backend<T>(
    app: &AppHandle,
    key: &str,
    generation: u64,
    act: impl FnOnce(&mut crate::Backend) -> T,
) -> Option<T> {
    let state = app.state::<State>();
    let mut backends = state.backends.lock().unwrap_or_else(|e| e.into_inner());
    backends
        .get_mut(key)
        .filter(|b| b.generation == generation && b.status == Status::Ready)
        .map(act)
}

/// How long this Mac slept since the two clocks were read: only the one on the
/// wall goes on meanwhile.
fn slept(wall: SystemTime, steady: Instant) -> Duration {
    let wall = wall.elapsed().unwrap_or_default();
    wall.saturating_sub(steady.elapsed())
}

/// Whether the service still answers through its forward.
fn answers(local: u16, within: Duration) -> bool {
    use std::io::{Read, Write};
    let Ok(mut stream) = std::net::TcpStream::connect(("127.0.0.1", local)) else {
        return false;
    };
    let _ = stream.set_read_timeout(Some(within));
    let asked = stream.write_all(b"GET /api/health HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n");
    asked.is_ok() && matches!(stream.read(&mut [0; 16]), Ok(n) if n > 0)
}

/// A sleep of this Mac after which its connections are looked at.
const ASLEEP: Duration = Duration::from_secs(10);

/// Keep the forward to a host open. When the connection drops, open it again
/// on the same local port, so the window stays as it is; only the machine's
/// name says that it is reconnecting (`Ready`, with an `error`).
fn watch_tunnel(app: AppHandle, key: String, alias: String, generation: u64, remote: u16) {
    loop {
        let clocks = (SystemTime::now(), Instant::now());
        thread::sleep(Duration::from_secs(1));
        if slept(clocks.0, clocks.1) > ASLEEP {
            // A connection seldom outlives a sleep, and `ssh` takes 45 s to
            // see that it is gone: ask, and drop it when nothing comes back.
            let port = with_backend(&app, &key, generation, |b| b.api_port);
            if port.is_some_and(|port| !answers(port, Duration::from_secs(4))) {
                with_backend(&app, &key, generation, |b| {
                    b.tunnel.as_mut().map(|tunnel| tunnel.kill())
                });
                exec().hang_up(&alias);
            }
        }
        // None: stopped, or started anew by someone else.
        let Some(ended) = with_backend(&app, &key, generation, |backend| {
            let tunnel = backend.tunnel.as_mut()?;
            Some(match tunnel.try_wait() {
                Ok(Some(_)) => {
                    let mut why = String::new();
                    if let Some(mut err) = tunnel.stderr.take() {
                        use std::io::Read;
                        let _ = err.read_to_string(&mut why);
                    }
                    backend.tunnel = None;
                    backend.error = format!("Reconnecting to {alias}");
                    Some((why, backend.api_port))
                }
                _ => None,
            })
        })
        .flatten() else {
            return;
        };
        let Some((first, local)) = ended else {
            continue;
        };
        announce(&app, &key);
        let since = Instant::now();
        let mut tries = 0;
        loop {
            thread::sleep(next_try(tries));
            tries += 1;
            if with_backend(&app, &key, generation, |_| ()).is_none() {
                return;
            }
            let why = match open_tunnel(&exec(), &alias, local, remote) {
                Ok(child) => {
                    let mut child = Some(child);
                    with_backend(&app, &key, generation, |backend| {
                        backend.tunnel = child.take();
                        backend.error.clear();
                    });
                    if let Some(mut child) = child {
                        let _ = child.kill();
                        let _ = child.wait();
                        return;
                    }
                    announce(&app, &key);
                    break;
                }
                Err(error) if error.trim().is_empty() => first.clone(),
                Err(error) => error,
            };
            if since.elapsed() > RECONNECT_FOR {
                let why = why.lines().find(|l| !l.trim().is_empty()).unwrap_or("");
                let why = if why.is_empty() {
                    String::new()
                } else {
                    format!(" ({})", why.trim())
                };
                with_backend(&app, &key, generation, |backend| {
                    backend.status = Status::Failed;
                    backend.error = format!("The connection to {alias} dropped{why}. CodeNib keeps running there; reconnect to carry on.");
                });
                announce(&app, &key);
                return;
            }
        }
    }
}

/// Forward `local` to the service on a host; an error when the host cannot be
/// reached. Up means the local port answers while `ssh` still runs.
pub(crate) fn open_tunnel(
    exec: &Exec,
    alias: &str,
    local: u16,
    remote: u16,
) -> Result<Child, String> {
    let mut child = exec
        .tunnel(alias, local, remote)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|e| e.to_string())?;
    let until = Instant::now() + Duration::from_secs(20);
    while Instant::now() < until {
        if let Ok(Some(_)) = child.try_wait() {
            let mut why = String::new();
            if let Some(mut err) = child.stderr.take() {
                use std::io::Read;
                let _ = err.read_to_string(&mut why);
            }
            return Err(why);
        }
        if std::net::TcpStream::connect(("127.0.0.1", local)).is_ok() {
            return Ok(child);
        }
        thread::sleep(Duration::from_millis(150));
    }
    let _ = child.kill();
    let _ = child.wait();
    Err("it did not answer in time".to_owned())
}

/// Stop the Wiki service on its host (it otherwise keeps running there).
pub fn stop_remote_service(key: &str) {
    let Some(at) = workbench::parse_key(key) else {
        return;
    };
    let Host::Ssh(alias) = at.host else { return };
    let _ = workbench::finish(
        exec().remote_script(&alias, &workbench::stop_script(&at.path)),
        Duration::from_secs(30),
    );
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_what_a_host_has() {
        let out = "#cn:hello\n#cn:git\n/usr/bin/git\n#cn:herdr\n/home/me/.local/bin/herdr\n#cn:codenib\ncodenib 0.2.7\n#cn:claude\n{\"loggedIn\": true, \"authMethod\": \"claude.ai\", \"subscriptionType\": \"max\"}\n#cn:codex\nNot logged in\n#cn:agy\nSigned in as me@example.com (Google OAuth).\n#cn:agy-ok\n#cn:end\n";
        let view = read_probe("box", None, true, out, "");
        assert!(view.reachable && view.git && view.probed && view.herdr);
        assert_eq!(view.version.as_deref(), Some("codenib 0.2.7"));
        assert_eq!(view.agents[0].id, "claude-code");
        assert!(view.agents[0].installed);
        assert_eq!(view.agents[1].id, "codex");
        assert!(view.agents[1].installed);
        assert!(!view.agents[1].signed_in);
        assert_eq!(view.agents[2].id, "antigravity");
        assert!(view.agents[2].installed && view.agents[2].signed_in);
        assert_eq!(view.agents[2].detail.as_deref(), Some("Google OAuth"));
    }

    #[test]
    fn says_when_codenib_on_a_host_is_older_than_the_app() {
        let probe = |api: &str| {
            let out =
                format!("#cn:hello\n#cn:codenib\ncodenib 0.2.7\n#cn:codenib-api\n{api}#cn:end\n");
            read_probe("box", None, true, &out, "")
        };
        // Before `--api-level` existed it prints nothing (argparse refuses).
        let old = probe("");
        assert_eq!(old.version.as_deref(), Some("codenib 0.2.7"));
        assert_eq!(old.api, None);
        assert!(old.outdated);
        let current = probe(&format!("{CODENIB_API}\n"));
        assert_eq!(current.api, Some(CODENIB_API));
        assert!(!current.outdated);
        let newer = probe(&format!("{}\n", CODENIB_API + 1));
        assert!(!newer.outdated);
        // Not installed is not "outdated": the window offers an install.
        let none = read_probe("box", None, true, "#cn:hello\n#cn:end\n", "");
        assert!(none.version.is_none() && !none.outdated);
    }

    #[test]
    fn the_scripts_that_send_and_install_codenib_parse() {
        let at = source_on_host("codenib-0.2.7.tar.gz", b"bytes");
        assert!(at.starts_with(".codenib/install/") && at.ends_with("/codenib-0.2.7.tar.gz"));
        assert_ne!(at, source_on_host("codenib-0.2.7.tar.gz", b"other bytes"));
        for script in [
            receive_script(&at),
            install_source_script(&at, "codenib"),
            install_source_script(&at, "~/venv/bin/codenib"),
            probe_script("codenib"),
        ] {
            let checked = std::process::Command::new("sh")
                .args(["-n", "-c", &script])
                .output()
                .unwrap();
            assert!(
                checked.status.success(),
                "{script}: {}",
                String::from_utf8_lossy(&checked.stderr)
            );
        }
        assert!(install_source_script(&at, "codenib").contains("codenib[graph] @ file://$f"));
        // A command the person set is updated in its own environment, and
        // is the one asked for its API level afterwards.
        let own = install_source_script(&at, "~/venv/bin/codenib");
        assert!(own.contains("dirname") && !own.contains("uv tool install"));
        assert!(own.ends_with("~/venv/bin/codenib --api-level"));
        let ran = |out: &str| workbench::Ran {
            ok: true,
            out: out.to_owned(),
            err: String::new(),
        };
        assert!(installed(&ran(&format!(
            "#cn:installed\ncodenib 0.2.7\n#cn:codenib-api\n{CODENIB_API}\n"
        ))));
        // It ran, but the command still answers as the old CodeNib.
        assert!(!installed(&ran(
            "#cn:installed\ncodenib 0.2.7\n#cn:codenib-api\n"
        )));
    }

    #[test]
    fn receives_a_file_whole() {
        let home = std::env::temp_dir().join(format!("cn-receive-{}", std::process::id()));
        std::fs::create_dir_all(&home).unwrap();
        let at = source_on_host("codenib-0.2.7.tar.gz", b"package");
        let mut sh = std::process::Command::new("sh");
        sh.args(["-c", &receive_script(&at)]).env("HOME", &home);
        let ran = workbench::finish_with_input(
            sh,
            Duration::from_secs(10),
            Stdio::from(std::fs::File::open(file!()).unwrap()),
        )
        .unwrap();
        assert!(ran.ok && ran.out.contains("#cn:received"), "{}", ran.err);
        assert_eq!(
            std::fs::read(home.join(&at)).unwrap(),
            std::fs::read(file!()).unwrap()
        );
        assert!(!home.join(format!("{at}.part")).exists());
        let _ = std::fs::remove_dir_all(&home);
    }

    /// Send a source package to a real host, install it, and see the probe
    /// call that host current: `CODENIB_LIVE_HOST=<alias>
    /// CODENIB_LIVE_SOURCE=<codenib-*.tar.gz> cargo test --lib -- --ignored
    /// updates_codenib_on_a_real_host --nocapture`.
    #[test]
    #[ignore]
    fn updates_codenib_on_a_real_host() {
        let (Ok(alias), Ok(source)) = (
            std::env::var("CODENIB_LIVE_HOST"),
            std::env::var("CODENIB_LIVE_SOURCE"),
        ) else {
            return;
        };
        let exec = exec();
        let probe = |label: &str| {
            let ran = workbench::finish(
                exec.remote_script(&alias, &probe_script("codenib")),
                Duration::from_secs(40),
            )
            .unwrap();
            let view = read_probe(&alias, None, ran.ok, &ran.out, &ran.err);
            println!(
                "{label}: {:?} api {:?} outdated {}",
                view.version, view.api, view.outdated
            );
            view
        };
        probe("before");
        let done = install_codenib(
            &exec,
            &alias,
            "codenib",
            Some(std::path::Path::new(&source)),
        )
        .unwrap();
        println!("{}", done.log);
        assert!(done.ok && done.from_app);
        let after = probe("after");
        assert_eq!(after.api, Some(CODENIB_API));
        assert!(!after.outdated);
    }

    /// Receive and install a source package as a host does, in a scratch
    /// home on this machine (needs uv and the network):
    /// `CODENIB_LIVE_SOURCE=<codenib-*.tar.gz> cargo test --lib -- --ignored
    /// installs_a_source_package_in_a_scratch_home --nocapture`.
    #[test]
    #[ignore]
    fn installs_a_source_package_in_a_scratch_home() {
        let Ok(source) = std::env::var("CODENIB_LIVE_SOURCE") else {
            return;
        };
        let home = std::env::temp_dir().join(format!("cn-install-{}", std::process::id()));
        std::fs::create_dir_all(&home).unwrap();
        let bytes = std::fs::read(&source).unwrap();
        let name = std::path::Path::new(&source)
            .file_name()
            .unwrap()
            .to_str()
            .unwrap();
        let at = source_on_host(name, &bytes);
        let path = format!(
            "{}/.local/bin:{}",
            home.display(),
            std::env::var("PATH").unwrap_or_default()
        );
        let run = |script: String, input: Stdio| {
            let mut sh = std::process::Command::new("sh");
            sh.args(["-c", &script])
                .env("HOME", &home)
                .env("PATH", &path)
                .env_remove("XDG_BIN_HOME")
                .env_remove("UV_TOOL_DIR")
                .env_remove("UV_TOOL_BIN_DIR");
            workbench::finish_with_input(sh, Duration::from_secs(900), input).unwrap()
        };
        let sent = run(
            receive_script(&at),
            Stdio::from(std::fs::File::open(&source).unwrap()),
        );
        assert!(sent.ok, "{}", sent.err);
        let ran = run(install_source_script(&at, "codenib"), Stdio::null());
        println!("{}", last_lines(&ran));
        assert!(installed(&ran), "{}", ran.err);
        // A command the person set, in a virtual environment of their own
        // that runs an older CodeNib (here a stand-in that knows no flags).
        let venv = run(
            "uv venv --seed --python '>=3.11' \"$HOME/venv\" && printf '#!/bin/sh\\nexit 2\\n' > \"$HOME/venv/bin/codenib\" && chmod +x \"$HOME/venv/bin/codenib\"".to_owned(),
            Stdio::null(),
        );
        assert!(venv.ok, "{}", venv.err);
        let ran = run(
            install_source_script(&at, "~/venv/bin/codenib"),
            Stdio::null(),
        );
        println!("{}", last_lines(&ran));
        assert!(installed(&ran), "{}", ran.err);
        let _ = std::fs::remove_dir_all(&home);
    }

    #[test]
    fn tells_a_sleep_from_a_wait() {
        let (wall, steady) = (SystemTime::now(), Instant::now());
        assert!(slept(wall, steady) < Duration::from_secs(1));
        // An hour on the wall, of which the Mac was awake for a moment.
        let hour = Duration::from_secs(3600);
        assert!(slept(wall - hour, steady) > hour - Duration::from_secs(1));
        // The clock on the wall was set back.
        assert_eq!(slept(wall + hour, steady), Duration::ZERO);
    }

    #[test]
    fn a_forward_without_its_host_does_not_answer() {
        use std::io::{Read, Write};
        let soon = Duration::from_millis(300);
        let listener = std::net::TcpListener::bind(("127.0.0.1", 0)).unwrap();
        let port = listener.local_addr().unwrap().port();
        // As `ssh` does once its host is out of reach: it takes the
        // connection, and nothing comes back.
        assert!(!answers(port, soon));
        let served = thread::spawn(move || {
            for stream in listener.incoming().take(2) {
                let mut stream = stream.unwrap();
                let _ = stream.read(&mut [0; 64]);
                let _ = stream.write_all(b"HTTP/1.0 200 OK\r\n\r\n");
            }
        });
        assert!(answers(port, Duration::from_secs(5)));
        served.join().unwrap();
        assert!(!answers(port, soon));
    }

    #[test]
    fn says_an_ssh_failure_in_plain_words() {
        let said = plain_ssh(
            "build-box",
            "CodeNib did not start on build-box: Connection closed by UNKNOWN port 65535",
        );
        assert!(
            said.starts_with("build-box is unreachable: the connection was closed"),
            "{said}"
        );
        assert!(said.contains("ssh build-box"));
        assert_eq!(
            plain_ssh("box", "CodeNib stopped on box: done"),
            "CodeNib stopped on box: done"
        );
    }

    #[test]
    fn says_why_a_host_did_not_answer() {
        let view = read_probe(
            "box",
            None,
            false,
            "",
            "ssh: Could not resolve hostname box\n",
        );
        assert!(!view.reachable);
        assert_eq!(
            view.error.as_deref(),
            Some("box is unreachable: its host name could not be found (offline, or off the VPN?). Check that `ssh box` works in Terminal.")
        );
        assert!(view.agents.is_empty());
    }

    #[test]
    fn says_an_old_claude_code_cannot_report_its_sign_in() {
        // lab-a: Claude Code 2.0.76 has no `auth status --json`.
        let out = "#cn:hello\n#cn:claude\nerror: unknown option '--json'\n#cn:claude-version\n2.0.76 (Claude Code)\n#cn:end\n";
        let view = read_probe("lab-a", None, true, out, "");
        let claude = &view.agents[0];
        assert!(claude.installed && !claude.signed_in);
        assert_eq!(claude.version.as_deref(), Some("2.0.76 (Claude Code)"));
        assert_eq!(
            claude.problem.as_deref(),
            Some("2.0.76 (Claude Code) is too old to report its sign-in; update it")
        );
        // lab-b: signed in, and nothing to say.
        let out = "#cn:hello\n#cn:claude\n{\"loggedIn\": true, \"authMethod\": \"claude.ai\"}\n#cn:claude-version\n2.1.337 (Claude Code)\n#cn:end\n";
        let view = read_probe("lab-b", None, true, out, "");
        assert!(view.agents[0].signed_in && view.agents[0].problem.is_none());
    }

    #[test]
    fn lists_a_hosts_folders_marking_checkouts() {
        let folder = read_folders("motd\n#cn:dir /home/me\ng code-nib\nd data\nx junk\n").unwrap();
        assert_eq!(folder.dir, "/home/me");
        assert_eq!(
            folder.entries,
            vec![("code-nib".to_owned(), true), ("data".to_owned(), false)]
        );
        assert!(read_folders("cd failed").is_none());
        assert!(list_folders_script("").contains("cd -- \"$HOME\""));
        assert!(list_folders_script("~/a b").contains("cd -- \"$HOME\"'/a b'"));
        assert!(list_folders_script("/x'y").contains(r"cd -- '/x'\''y'"));
    }

    /// The probe against a real host, as the app runs it:
    /// `CODENIB_LIVE_HOST=box cargo test --lib -- --ignored probes_a_real_host --nocapture`
    #[test]
    #[ignore]
    fn probes_a_real_host() {
        let alias = std::env::var("CODENIB_LIVE_HOST").expect("set CODENIB_LIVE_HOST");
        let ran = workbench::finish(
            exec().remote_script(&alias, &probe_script("codenib")),
            Duration::from_secs(40),
        )
        .unwrap();
        let view = read_probe(&alias, None, ran.ok, &ran.out, &ran.err);
        for agent in &view.agents {
            println!(
                "{alias}: {} installed={} signed_in={} detail={:?} problem={:?} version={:?}",
                agent.id,
                agent.installed,
                agent.signed_in,
                agent.detail,
                agent.problem,
                agent.version
            );
        }
        println!("{alias}: codenib={:?} git={}", view.version, view.git);
        let folders = workbench::finish(
            exec().remote_script(&alias, &list_folders_script("~")),
            Duration::from_secs(20),
        )
        .unwrap();
        let listed = read_folders(&folders.out).unwrap();
        println!(
            "{alias}: {} has {} folders, {} checkouts",
            listed.dir,
            listed.entries.len(),
            listed.entries.iter().filter(|e| e.1).count()
        );
        assert!(view.reachable);
    }

    #[test]
    fn probes_with_the_configured_program() {
        let script = probe_script("/opt/codenib/bin/codenib");
        assert!(script.contains("command -v /opt/codenib/bin/codenib"));
        assert!(script.contains("#cn:end"));
    }

    /// The steps `start_remote` takes, against a real host: start the Wiki
    /// there, read its address and session key from the log, forward a port
    /// and call the API. `CODENIB_LIVE_HOST=box CODENIB_LIVE_PATH=/home/me/x
    /// cargo test --lib -- --ignored opens_a_wiki_on_a_real_host --nocapture`
    #[test]
    #[ignore]
    fn opens_a_wiki_on_a_real_host() {
        let (Ok(alias), Ok(path)) = (
            std::env::var("CODENIB_LIVE_HOST"),
            std::env::var("CODENIB_LIVE_PATH"),
        ) else {
            panic!("set CODENIB_LIVE_HOST and CODENIB_LIVE_PATH");
        };
        let exec = exec();
        let extra = ["--preset", "graph", "--writer", "codex"].map(str::to_owned);
        let started = workbench::finish(
            exec.remote_script(&alias, &workbench::start_script("codenib", &path, &extra)),
            Duration::from_secs(60),
        )
        .unwrap();
        println!(
            "start: ok={} out={:?} err={:?}",
            started.ok, started.out, started.err
        );
        assert!(started.ok);
        let deadline = Instant::now() + Duration::from_secs(20 * 60);
        let (ready, api_port) = loop {
            assert!(Instant::now() < deadline, "the Wiki took too long");
            let ran = workbench::finish(
                exec.remote_script(&alias, &workbench::status_script(&path)),
                Duration::from_secs(30),
            )
            .unwrap();
            let service = workbench::parse_status(&ran.out, crate::READY);
            if let (Some(ready), Some(port), true) =
                (service.ready.clone(), service.api_port, service.running)
            {
                break (ready, port);
            }
            assert!(service.running, "stopped: {:?}", service.tail);
            thread::sleep(Duration::from_secs(2));
        };
        let session = session_key(&ready).expect("a session key").to_owned();
        let local = free_port().unwrap();
        let mut tunnel = exec
            .tunnel(&alias, local, api_port)
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .spawn()
            .unwrap();
        let up = Instant::now() + Duration::from_secs(20);
        while Instant::now() < up && std::net::TcpStream::connect(("127.0.0.1", local)).is_err() {
            thread::sleep(Duration::from_millis(150));
        }
        let answer = ureq::get(&format!("http://127.0.0.1:{local}/api/repos"))
            .set("X-CodeNib-Session", &session)
            .call()
            .map(|r| r.into_string().unwrap_or_default());
        let _ = tunnel.kill();
        let _ = tunnel.wait();
        let answer = answer.unwrap();
        println!("api/repos: {}", &answer[..answer.len().min(300)]);
        assert!(answer.contains("\"id\""));
    }
}
